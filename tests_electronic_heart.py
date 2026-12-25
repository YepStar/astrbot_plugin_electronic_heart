"""Smoke and regression tests for the state and delivery boundaries."""
from __future__ import annotations

import asyncio
import json
import sqlite3
import tempfile
import time
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace as NS

from .agenda import current_occurrence
from .candidates import propose
from .dialogue import resolve, risks, LIFE, STYLE
from .continuity import stale_status_reply, keep_scene, keep_turn, life_summary, note_user_intent
from .expression import LABELS, disabled, project
from .activity import active_activity, close_day, observe_activity
from .cycle import phase_at, with_cycle
from .delivery import render, segments
from .emotion import BEIJING, Emotion
from .history import align_delivered_replies, delivered_reply_key, native_timestamps
from .knowledge import knowledge_context
from .profiles import Profiles, defaults
from .life import choose_activity, validate_plan
from .media import read_media
from .memo import reminder_message
from .migrate import prepare
from .runtime import Runtime, day_plan, eligible_source, fallback_plan, flexible_plan, free_windows
from .temporal import routine_exception
from .state import State
from .weather import WEATHER_URL, Weather, alerts, decode


class ElectronicHeartTests(unittest.TestCase):
    def test_upstream_emotion_dedup_and_anger_repair(self):
        now = time.time()
        anger = {"blame_pressure": 56}
        engine = Emotion(anger, now)
        self.assertTrue(engine.observe("抱抱", "test-1"))
        self.assertEqual(engine.snapshot()["mode"], "angry")
        baseline = dict(anger["drives"])
        self.assertFalse(engine.observe("抱抱", "test-1"))
        self.assertEqual(anger["drives"], baseline)
        self.assertTrue(engine.observe("对不起，刚才我说话太重了。", "test-2"))
        self.assertLess(anger["blame_pressure"], 55)
        self.assertNotIn("stage", anger)

    def test_every_configured_mood_can_be_hidden_from_projection(self):
        for label in LABELS:
            blocked = disabled({label: False})
            state = {"mood": label, "mode_label": label, "mode": "angry", "activity_preference": "reflective"}
            visible = project(state, blocked)
            self.assertNotIn(label, (visible["mood"], visible["mode_label"]))
        settings = {"敷衍": False}
        state = {"blame_pressure": 30, "last_tick": time.time()}
        source = Emotion(state, time.time(), disabled(settings))
        source._analyze_user_text = lambda text, mode: ["fake_comfort"]
        source.observe("测试本轮分类", "1")
        self.assertEqual(state["blame_pressure"], 30)
        self.assertEqual(state["last_event"], "user_msg")
        self.assertNotIn("doubt", state)

    def test_cold_moon_continuity_keeps_plan_and_observation_distinct(self):
        now = datetime(2026, 12, 7, 11, tzinfo=BEIJING)
        profile = {}
        self.assertTrue(keep_scene(profile, {"id": "plan", "title": "整理桌面"}, None, {"location": "家"}, now))
        self.assertTrue(keep_scene(profile, None, {"id": "event", "title": "听音乐"}, None, now))
        self.assertIn("日程候选", life_summary(profile))
        self.assertIn("活动回执", life_summary(profile))
        keep_turn(profile, "user", "我补一句", now.timestamp()-10)
        keep_turn(profile, "assistant", "我刚听完这首歌。", now.timestamp()-5)
        self.assertEqual([t["text"] for t in profile["turn_context"]], ["我补一句","我刚听完这首歌。"])
        note_user_intent(profile, "我们约好下次一起聊那本书。", now.timestamp())
        note_user_intent(profile, "我们约好再看一本书？", now.timestamp())
        self.assertEqual(len(profile["open_loops"]), 1)

    def test_conversation_hint_uses_latest_native_share_over_local_reply(self):
        now = datetime(2026, 12, 14, 0, 10, tzinfo=BEIJING).timestamp()
        profile = {}
        old_reply = "DOTA2 迷乱奇境是挺难的，要不要我帮你看出装？"
        keep_turn(profile, "assistant", old_reply, now - 36000)
        share = "这篇支线攻略写得挺清楚。\n《影之刃零》三面混沌攻略\nhttps://www.xiaoheihe.cn/app/bbs/link/199276828"
        recent = [
            {"role": "assistant", "content": old_reply},
            {"role": "assistant", "content": share},
            {"role": "user", "content": "嘿嘿，我早就全成就啦"},
        ]
        self.assertEqual(resolve(recent[-1]["content"], recent[:-1], {}).focus, share)
        recent.append({"role": "assistant", "content": "要不要喝杯水？"})
        self.assertEqual(resolve("好呀", recent, {}).focus, "要不要喝杯水？")

    def test_exact_recent_duplicate_requires_regeneration(self):
        profile = {}
        draft = "「听到你的回答放下心来，顺手把桌上的书签夹好」\n那就好。下午工作要是觉得累，记得抽空站起来活动一下颈椎呀。"
        new_input = "吃的韭菜鸡蛋粉丝馅饺子，还有糖醋排骨"
        keep_turn(profile, "user", "吃了", 100)
        keep_turn(profile, "assistant", draft, 117)
        keep_turn(profile, "user", new_input, 119)
        rows = [{"role": "assistant", "content": draft}]
        self.assertIn("原文重放", risks(resolve(new_input, rows, {}), draft.replace("\n", ""), profile, 136))
        self.assertFalse(risks(resolve("请再说一遍", rows, {}), draft, profile, 136))

    def test_scene_background_requires_activity_question(self):
        self.assertNotRegex("鸡翅煲味道一般", LIFE)
        self.assertRegex("你本来在看什么书？", LIFE)
        self.assertIn("省略", STYLE)

    def test_new_food_details_block_previous_reply(self):
        draft = "太可惜啦。换个别的热汤吧，点个蹄花汤或者牛肉锅也一样暖和呀。"
        profile = {}
        keep_turn(profile, "user", "排骨藕汤卖完了", 100)
        keep_turn(profile, "assistant", draft, 120)
        dishes = "点的酸菜豆腐烧鮰鱼，干煸藕丝，蒜薹炒腊肉"
        turn = resolve(dishes, [{"role":"assistant","content":draft}], {})
        self.assertIn("原文重放", risks(turn, draft, profile, 210))
        self.assertFalse(risks(turn, "干煸藕丝尝起来怎么样？", profile, 210))

    def test_replayed_advice_cannot_displace_new_plan_hours_later(self):
        prior = ("「拿着手机又重新帮你核对了一下天气」\n"
                 "真的假的？那我可得再确认一下……要是真下雪，你路上一定要注意保暖，羽绒服拉链拉好呀。")
        draft = ("本来正打算坐在桌前看会儿书的，看你这么说，我赶紧又去查了下实时天气。\n"
                 "「看着你发来的消息忍不住笑出声，拿着手机又仔细看了一眼天气软件」\n"
                 "要是真遇上暴雪，你路上可得把羽绒服拉链拉好，到了酒店记得跟我说一声呀。")
        inbound = "不啦，还在赶火车，打算看看小说"
        profile = {}
        keep_turn(profile, "user", "怎么我看是暴雪", 100)
        keep_turn(profile, "assistant", prior, 110)
        turn = resolve(inbound, [{"role":"assistant","content":prior}], {})
        self.assertIn("疑似复述", risks(turn, draft, profile, 16670))
        self.assertFalse(risks(turn, "那就看一会儿小说吧。", profile, 16670))

    def test_current_user_status_supersedes_old_scene_without_literal_replay(self):
        profile = {}
        keep_turn(profile, "user", "不啦，还在赶火车，打算看看小说", 100)
        keep_turn(profile, "assistant", "要是真遇上暴雪，路上要注意保暖。", 120)
        keep_turn(profile, "assistant", "晚上准备吃什么呀？", 24_100)
        incoming = "不清楚，还在上班呢。今天出差没法准点下班"
        draft = "既然你在火车上消磨时间，那我也陪你聊会儿天吧。\n在看什么类型的小说呀？"
        self.assertTrue(stale_status_reply(profile, incoming, draft, 24400))
        self.assertTrue(stale_status_reply(profile, incoming, "知道你还在上班。既然你在火车上，先眯一会儿。", 24400))
        valid = "还在上班呀，出差遇上加班真辛苦。早上赶火车也够折腾的。"
        self.assertFalse(stale_status_reply(profile, incoming, valid, 24400))

    def test_current_status_guard_uses_user_evidence_across_topics(self):
        profile = {}
        keep_turn(profile, "user", "我现在在医院陪妈妈", 100)
        keep_turn(profile, "assistant", "今天辛苦你了。", 200)
        now = 2_000
        incoming = "我已经回家啦。"
        self.assertTrue(stale_status_reply(profile, incoming, "既然你在医院，到了医院记得排队。", now))
        self.assertFalse(stale_status_reply(profile, incoming, "到家啦，先坐会儿吧。", now))

    def test_confirmed_rewrite_replaces_only_its_archived_draft_in_context(self):
        draft = "路上要记得把羽绒服拉链拉好。"
        sent = "嗯，听到了，你打算看看小说。"
        user = "不啦，还在赶火车，打算看看小说"
        draft_entry = {"role": "assistant", "content": [{"type": "think", "think": "草稿推理"}, {"type": "text", "text": draft}]}
        older = [{"role": "user", "content": "今天会下雪吗？"}, draft_entry]
        turn = [{"role": "user", "content": [{"type": "text", "text": user}]}, draft_entry]
        share = {"role": "assistant", "content": "《影之刃零》攻略\nhttps://www.xiaoheihe.cn/app/bbs/link/199276828"}
        receipts = [{"cid": "one", "user": delivered_reply_key(user), "draft": delivered_reply_key(draft), "sent": sent}]
        history = [*older, *turn, share]
        patched = align_delivered_replies(history, receipts, "one")
        self.assertEqual(patched, [*older, turn[0], {"role": "assistant", "content": sent}, share])
        self.assertIs(history[-2], draft_entry)
        self.assertEqual(align_delivered_replies(history, receipts, "other"), history)
        self.assertEqual(align_delivered_replies(turn * 2, receipts, "one"), turn * 2)

    def test_proactive_uses_share_seed_and_detects_due_reminder(self):
        now = datetime(2026, 12, 7, 12, tzinfo=BEIJING)
        profile = {
            "scene_timeline": {"current": {"key": ["2026-12-07", "planned", "clean"], "title": "整理房间"}},
            "legacy_archive": {
                "bot_diaries": [{"date": "2026-12-07", "body": "仅私密正文", "share_seed": "今天听到一首好歌"}],
                "memo_notes": [{"id": "m", "title": "归还书籍", "remind_enabled": True, "due_at": now.timestamp()}],
            },
        }
        slot = {"id": "clean", "title": "整理房间", "kind": "routine", "fixed": False,
                "date": "", "start": "12:00", "end": "13:00"}
        candidates = propose(profile, now, {}, occurrence=current_occurrence(slot, now))
        self.assertEqual([row["candidate_kind"] for row in candidates], ["reminder", "diary", "schedule"])
        self.assertNotIn("仅私密正文", str(candidates))
        self.assertIn("只是计划", candidates[-1]["status"])

    def test_storage_scopes_and_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            store = State(path)
            record = store.profile("冷月", "one", create=True)
            record["emotion"] = {"blame_pressure": 55}
            self.assertIsNone(store.profile("冷月", "two"))
            self.assertIsNone(store.profile("其他人格", "one"))
            store.save()
            self.assertEqual(State(path).profile("冷月", "one"), record)

    def test_cycle_does_not_accumulate_and_fixed_activity_takes_priority(self):
        now = datetime(2026, 12, 7, 8, tzinfo=BEIJING)
        settings = {"enabled": True, "anchor": "2026-12-07"}
        cycle = phase_at(settings, now.date())
        self.assertEqual(cycle["phase"], "月经期")
        self.assertEqual(phase_at(settings, date(2027, 1, 4))["phase"], "月经期")
        snapshot = {"drives": {"fatigue": 55}, "activity_preference": "explore", "mode": "calm", "mood": "好奇"}
        derived = with_cycle(snapshot, cycle)
        self.assertEqual(derived["activity_preference"], "quiet")
        self.assertEqual(derived["mood"], "累了")
        self.assertEqual(snapshot["drives"]["fatigue"], 55)
        slots = validate_plan([
            {"id": "browse", "title": "看资讯", "start": "07:00", "end": "10:00", "kind": "browse"},
            {"id": "rest", "title": "休息", "start": "07:00", "end": "10:00", "kind": "rest"},
            {"id": "prior", "title": "昨天的事", "start": "07:00", "end": "10:00",
             "date": "2026-12-06", "fixed": True},
        ])
        self.assertEqual(choose_activity(slots, now, "quiet")["id"], "rest")
        self.assertEqual(choose_activity(slots, now, "explore")["id"], "browse")

    def test_dated_slot_crosses_midnight_once(self):
        plan = validate_plan([{"id": "night", "title": "收尾", "start": "23:00", "end": "02:00", "date": "2026-12-06"}])
        self.assertIsNotNone(choose_activity(plan, datetime(2026, 12, 7, 1, tzinfo=BEIJING), "routine"))
        self.assertIsNone(choose_activity(plan, datetime(2026, 12, 8, 1, tzinfo=BEIJING), "routine"))

    def test_delivery_preserves_order_and_falls_back_per_segment(self):
        now = datetime(2026, 12, 7, 15, tzinfo=BEIJING)
        async def synthesize(text):
            if "你好" in text:
                raise RuntimeError("test failure")
            return "/tmp/test.wav"
        output = asyncio.run(render(
            "「挥手」\n早上好。\n「停了一下」\n我在。",
            now, lambda text: ("text", text), lambda file, text: ("voice", text), synthesize,
        ))
        self.assertEqual(output, [("text", "「挥手」"), ("text", "你好。"), ("text", "「停了一下」"), ("voice", "我在。")])
        self.assertEqual(segments("他说「我在」。", now), [(False, "他说「我在」。")])

    def test_knowledge_reads_only_explicit_documents(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "demo").mkdir()
            with sqlite3.connect(root / "demo" / "doc.db") as db:
                db.execute("CREATE TABLE documents (id INTEGER, text TEXT, metadata TEXT)")
                db.executemany("INSERT INTO documents VALUES (?, ?, ?)", [
                    (1, "冷月资料", json.dumps({"kb_doc_id": "one"})),
                    (2, "进化心理学资料，感觉味道与基因。", json.dumps({"kb_doc_id": "two"})),
                ])
            self.assertEqual(knowledge_context(root, "doc:demo:one", "冷月"), "冷月资料")
            self.assertIn("进化心理学", knowledge_context(root, "kb:demo", "想聊聊进化心理学"))
            self.assertEqual(knowledge_context(root, "kb:demo", "胖哥俩的鸡翅煲"), "")
            self.assertEqual(knowledge_context(root, "kb:../demo", "冷月"), "")

    def test_activity_records_and_private_review_are_idempotent(self):
        now = datetime(2026, 12, 7, 8, tzinfo=BEIJING)
        profile = {}
        activity = dict(source="platform", activity_id="1", kind="browse", title="读资讯", now=now)
        self.assertTrue(observe_activity(profile, stage="started", **activity))
        self.assertFalse(observe_activity(profile, stage="started", **activity))
        self.assertEqual(active_activity(profile, now)["title"], "读资讯")
        self.assertFalse(close_day(profile, now.date(), {"mood": "平常", "activity_preference": "routine"}))
        self.assertTrue(observe_activity(profile, stage="ended", **activity))
        self.assertIsNone(active_activity(profile, now))
        emotion = {"mood": "好奇", "activity_preference": "explore"}
        self.assertTrue(close_day(profile, now.date(), emotion))
        self.assertFalse(close_day(profile, now.date(), emotion))
        self.assertIn("读资讯", profile["day_records"]["2026-12-07"]["diary"])

    def test_automatic_plan_cannot_author_fixed_commitments(self):
        raw = [{"id": "one", "title": "休息", "start": "08:00", "end": "09:00",
                "fixed": True, "date": "2026-12-06"}]
        plan = day_plan(raw, "2026-12-07")
        self.assertEqual(plan[0]["date"], "2026-12-07")
        self.assertFalse(plan[0]["fixed"])

    def test_generated_schedule_preserves_daily_rules_and_cross_midnight_rules(self):
        now = datetime(2026, 12, 7, 12, tzinfo=BEIJING)
        configured = [
            {"start": "07:40", "end": "09:50", "date": ""},
            {"start": "22:50", "end": "23:50", "date": ""},
            {"start": "23:00", "end": "07:00", "date": "2026-12-06"},
        ]
        windows = free_windows(configured, now.date())
        self.assertEqual(windows, [(420, 460), (590, 1370), (1430, 1439)])
        raw = [{"title": "占用起床时间", "start": "09:00", "end": "10:30"},
               {"title": "下午阅读", "start": "15:00", "end": "15:30"},
               {"title": "重复占用", "start": "15:15", "end": "15:45"}, {}]
        self.assertEqual([row["title"] for row in flexible_plan(raw, "2026-12-07", windows)], ["下午阅读"])
        fallback = fallback_plan("2026-12-07", windows, "quiet")
        self.assertTrue(fallback)
        self.assertEqual(fallback[0]["start"], "09:50")
        self.assertEqual(fallback[0]["kind"], "rest")

    def test_proactive_reservation_prevents_duplicate_after_ambiguous_send(self):
        now = datetime.now(BEIJING).replace(hour=10, minute=5, second=0)
        source = {"source": "bili", "id": "1", "title": "读资讯", "shareable": True,
                  "ended_at": (now - timedelta(minutes=2)).isoformat()}
        profile = {"activities": [source], "emotion": {"last_inbound": now.timestamp()-7200}}
        settings = {"enabled": True}
        self.assertEqual(eligible_source(profile, now, settings)["id"], source["id"])
        profile["proactive_delivery"] = {"day": now.date().isoformat(), "status": "reserved"}
        self.assertIsNone(eligible_source(profile, now, settings))

    def test_reviewed_delivery_reserves_before_send_and_archives_once(self):
        async def run():
            now = datetime.now(BEIJING)
            day = now.date().isoformat()
            source = {"source": "bili", "id": "1", "title": "读资讯", "shareable": True,
                      "ended_at": now.isoformat()}
            profile = {"activities": [source], "emotion": {"last_inbound": now.timestamp()-7200}}
            actions = []
            async def generate(system, payload, **kwargs): return {"text": "刚才读了资讯。", "allow": True}
            async def send(parts):
                self.assertEqual(profile["proactive_delivery"]["status"], "reserved")
                actions.append("send")
                return True
            async def archive(cid, identifier, text):
                self.assertEqual(cid, "cid")
                actions.append("archive")
            async def recent(): return "cid", []
            async def render(text, origin, *, voice=None):
                self.assertIs(voice, False)
                return [text]
            async def selected(*args): return True
            async def getcid(origin): return "cid"
            host = NS(config={"proactive": {"enabled": True, "start_hour": 0, "end_hour": 24},
                              "delivery": {"proactive_tts": False}},
                      plan=[],
                      generate_json=generate, read_recent=recent, render_for_origin=render, selected_persona=selected,
                      lock=asyncio.Lock(), origin="test:FriendMessage:42", persona="冷月", generation=0,
                      blocking_reason=lambda: "", store=NS(save=lambda: None),
                      send_proactive=send, archive_proactive=archive,
                      context=NS(conversation_manager=NS(get_curr_conversation_id=getcid)))
            runtime = Runtime(host)
            emotion = {"mood": "平常", "activity_preference": "routine"}
            await runtime.proactive(profile, now, emotion)
            await runtime.proactive(profile, now, emotion)
            self.assertEqual(actions, ["send", "archive"])
            self.assertEqual(profile["proactive_delivery"]["day"], day)
            self.assertEqual(profile["proactive_delivery"]["status"], "archived")
        asyncio.run(run())

    def test_quoted_and_forwarded_media_preserves_speakers_and_rejects_untrusted_url(self):
        async def call(action, **args):
            self.assertEqual((action, args["id"], args["self_id"]), ("get_forward_msg", "known", "12345"))
            return {"data": {"messages": [{
                "sender": {"nickname": "他人"},
                "content": [{"type": "text", "data": {"text": "转发原文"}},
                            {"type": "image", "data": {"url": "https://gchat.qpic.cn/a.png"}},
                            {"type": "image", "data": {"url": "https://qpic.cn.example/a.png"}}],
            }]}}
        message = NS(self_id="12345", message=[
            {"type": "reply", "data": {"sender_nickname": "原作者", "chain": [
                {"type": "text", "data": {"text": "引用原文"}},
            ]}},
            {"type": "forward", "data": {"id": "known"}},
        ])
        event = NS(message_obj=message, bot=NS(api=NS(call_action=call)))
        images, quotes = asyncio.run(read_media(event, {"include_forwarded": True, "understand_images": True}))
        self.assertEqual(images, ["https://gchat.qpic.cn/a.png"])
        self.assertEqual(quotes, ["引用中的 原作者：引用原文", "转发中的 他人：转发原文"])

    def test_friday_exception_reaches_saturday_early_morning(self):
        item = {"activity": "睡觉", "exclude_friday_night": True}
        self.assertIn("周五", routine_exception(item, datetime(2026, 12, 5, 1, tzinfo=BEIJING)))
        self.assertEqual(routine_exception(item, datetime(2026, 12, 5, 12, tzinfo=BEIJING)), "")

    def test_persona_settings_and_records_are_independent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = Profiles(root / "personas.json")
            a = defaults()
            a["weather"].update(city="甲市", enabled=True)
            a["relationship"]["stage"] = "伙伴"
            store.save("甲", a)
            store.select("乙")
            b = store.get("乙")
            self.assertFalse(b["weather"]["enabled"])
            self.assertEqual(b["relationship"]["stage"], "")
            b["weather"]["city"] = "乙市"
            store.save("乙", b)
            reloaded = Profiles(root / "personas.json")
            self.assertEqual(reloaded.active, "乙")
            self.assertEqual(reloaded.get("甲")["weather"]["city"], "甲市")
            self.assertEqual(reloaded.get("乙")["weather"]["city"], "乙市")

    def test_uapi_weather_alerts_use_hourly_chinese_response(self):
        now = datetime(2026, 12, 7, 10, 10, tzinfo=BEIJING)
        payload = {
            "province": "江苏省", "city": "无锡市", "adcode": "320200",
            "report_time": "2026-12-07 10:05:00", "weather": "雾", "temperature": 16,
            "hourly_forecast": [
                {"time": "2026-12-07 10:00:00", "temperature": 17, "weather": "小雨"},
                {"time": "2026-12-07 11:00:00", "temperature": 16, "precip": 0, "pop": 0},
                {"time": "2026-12-07 12:00:00", "temperature": 16, "precip": 0.5, "pop": 80},
                {"time": "2026-12-07 20:00:00", "temperature": 12, "precip": 0, "pop": 0},
                {"time": "2026-12-08 03:00:00", "temperature": 10, "pop": 100, "precip": 1},
            ],
        }
        settings = {"adcode": "320200", "region": "江苏", "cold_drop": 4}
        snapshot = decode(payload, settings, now)
        self.assertEqual((snapshot["place"], snapshot["temperature"], snapshot["source"]), ("江苏省无锡市", 16, "UAPI"))
        rows = alerts(snapshot, now, settings)
        self.assertEqual([row[0] for row in rows], ["2026-12-07:rain", "2026-12-07:cold"])
        self.assertIn("80%", rows[0][1])
        self.assertIn("12℃", rows[1][1])
        self.assertEqual(alerts(snapshot, now, {"remind_rain": False, "cold_drop": 6}), [])
        for invalid in ({"region": "浙江"}, {"adcode": "123456"}, {"city": "南京"}):
            with self.assertRaises(ValueError):
                decode(payload, invalid, now)
        with self.assertRaises(ValueError):
            decode(payload, settings, now + timedelta(hours=3))

    def test_weather_extremes_and_air_quality(self):
        now = datetime(2026, 12, 7, 10, tzinfo=BEIJING)
        base = {"city": "无锡", "report_time": now.isoformat(), "weather": "晴", "temperature": 20}

        def keys(**changes):
            snapshot = decode({**base, **changes}, {"city": "无锡"}, now)
            return [key.split(":")[-1] for key, _ in alerts(snapshot, now, {})]

        for value in (38, -5):
            self.assertEqual(keys(temperature=value), [])
        self.assertEqual(keys(temperature=38.1), ["heat"])
        self.assertEqual(keys(temperature=-5.1), ["freeze"])
        self.assertEqual(keys(aqi=100), [])
        self.assertEqual(keys(aqi=101), ["air"])
        self.assertEqual(keys(aqi_level=3), ["air"])
        self.assertEqual(keys(weather="雾霾", aqi=151), ["haze"])
        self.assertEqual(keys(weather="雾"), [])
        self.assertEqual(keys(weather="雨夹雪", precipitation=1), ["snow"])
        self.assertEqual(keys(weather="冰雹", precipitation=1), ["hail"])
        for weather, expected in (("小雪", "snow"), ("冰雹", "hail"), ("霾", "haze")):
            hourly = [{"time": now.replace(hour=12).isoformat(), "weather": weather, "pop": 90, "precip": 0 if weather == "霾" else 1}]
            self.assertEqual(keys(hourly_forecast=hourly), [expected])
        for value, expected in ((39, "heat"), (-6, "freeze")):
            hourly = [{"time": now.replace(hour=18).isoformat(), "temperature": value}]
            self.assertEqual(keys(hourly_forecast=hourly), [expected])

    def test_reminder_wording_defaults_and_independent_switches(self):
        with tempfile.TemporaryDirectory() as directory:
            profiles = Profiles(Path(directory) / "profiles.json")
            self.assertTrue(profiles.get("旧人格")["weather"]["cohabiting_reminders"])
            self.assertTrue(profiles.get("旧人格")["weather"]["spoken_time"])
            settings = profiles.get("旧人格")
            settings["weather"].update(cohabiting_reminders=False, spoken_time=False)
            profiles.save("旧人格", settings)
            self.assertEqual(Profiles(profiles.path).get("旧人格")["weather"], settings["weather"])
        title = "你那边下午14:05开会，明天07:30取件"
        self.assertEqual(reminder_message(title, {}), "提醒你一下，下午两点零五分开会，明天早上七点半取件。")
        self.assertEqual(reminder_message(title, {"cohabiting_reminders": False}),
                         "提醒你一下，你那边下午两点零五分开会，明天早上七点半取件。")
        self.assertEqual(reminder_message(title, {"spoken_time": False}), "提醒你一下，下午14:05开会，明天07:30取件。")
        self.assertEqual(reminder_message("起床啦", {}, wakeup=True), "到点啦，起床咯。")

    def test_weather_reminder_clock_handles_imminent_relative_and_tomorrow(self):
        now = datetime(2026, 12, 7, 10, 0, tzinfo=BEIJING)
        snapshot = {"time": now.isoformat(), "temperature": 20, "wet_now": False, "future": []}

        def rain(at, settings=None):
            snapshot["future"] = [(at, 20, 80, 0.5)]
            return alerts(snapshot, now, settings or {})[0][1]

        self.assertIn("下午两点前后可能会下雨", rain(now.replace(hour=14)))
        self.assertIn("下午两点二十分", rain(now.replace(hour=14, minute=20)))
        self.assertIn("两小时后可能会下雨", rain(now.replace(hour=12)))
        self.assertIn("外面可能马上就要下雨", rain(now.replace(minute=20)))
        self.assertIn("12:00前后", rain(now.replace(hour=12), {"spoken_time": False}))
        snapshot["wet_now"] = True
        self.assertIn("外面正在下雨", alerts(snapshot, now, {})[0][1])
        self.assertIn("那边正在下雨", alerts(snapshot, now, {"cohabiting_reminders": False})[0][1])
        now = now.replace(hour=22)
        snapshot["future"] = [(now + timedelta(hours=9), 11, 0, 0)]
        self.assertIn("明天早上七点前后可能降到11℃", alerts(snapshot, now, {})[1][1])

    def test_weather_cache_and_city_scope(self):
        requests = []
        def fetch(url, params):
            requests.append((url, params))
            return {
                "province": "江苏省", "city": "无锡市", "adcode": "320200",
                "report_time": datetime.now(BEIJING).isoformat(), "temperature": 16, "weather": "晴",
            }
        async def run():
            source = Weather(fetch)
            settings = {"city": "无锡", "region": "江苏", "adcode": "320200", "enabled": True}
            self.assertEqual((await source.get("人格甲", settings))["temperature"], 16)
            self.assertEqual((await source.get("人格甲", settings))["condition"], "晴")
            self.assertEqual(requests, [(WEATHER_URL, {"adcode": "320200", "hourly": "true", "extended": "true", "lang": "zh"})])
            self.assertIsNone(await source.get("人格乙", {"enabled": False}))
            self.assertIsNone(await source.get("人格乙", {**settings, "region": "浙江"}))
            self.assertEqual(len(requests), 2)
            self.assertIsNone(await source.get("人格丙", {"enabled": True}))
            self.assertEqual(len(requests), 2)
        asyncio.run(run())

    def test_native_timestamps_use_existing_db_and_exact_owner(self):
        with tempfile.TemporaryDirectory() as tmp:
            conv = Path(tmp) / "conv.db"
            target = {"role": "user", "content": "记得"}
            other = {"role": "assistant", "content": "收到"}
            with sqlite3.connect(conv) as db:
                db.execute("CREATE TABLE conversations_v3 (id INT, conversation_id TEXT, umo TEXT)")
                db.execute("CREATE TABLE conversation_events (conversation_ref INT, payload TEXT, created_at TEXT, type TEXT)")
                db.executemany("INSERT INTO conversations_v3 VALUES (?, ?, ?)", [(1, "allowed", "owner"), (2, "separate", "visitor")])
                db.executemany("INSERT INTO conversation_events VALUES (?, ?, ?, ?)", [
                    (i, json.dumps({"message": value}), "2026-12-06T04:00:00", "message.appended")
                    for i in range(1, 3) for value in (target, other)
                ])
            self.assertEqual(set(native_timestamps(conv, "allowed", "owner", [target, other])), {0, 1})
            self.assertEqual(native_timestamps(conv, "separate", "owner", [target]), {})
            self.assertEqual(native_timestamps(conv, "allowed", "owner", [target, target]), {})

    def test_migration_preserves_exclusive_relationship_and_world_settings(self):
        origin = "test:FriendMessage:42"
        old_settings = {"life_schedule_config": {
            "schedule_worldview_prompt": "世界背景", "roleplay_knowledge_source_ids": ["doc:demo:one"],
        }}
        old_store = {"users": {"42": {
            "umo": origin, "relationship_role": "owner", "relationship_mode": "owner_exclusive",
            "relationship_phase_key": "acquaintance",
        }}, "bot_diaries": [{"body": "私密内容"}]}
        bundle = prepare(old_settings, old_store, "冷月", origin)
        self.assertEqual(bundle["config"]["relationship"]["stage"], "专属联结")
        self.assertFalse(bundle["config"]["scope"]["enabled"])
        self.assertEqual(bundle["config"]["worldbook"]["sources"], "doc:demo:one")
        self.assertNotIn("私密内容", json.dumps(bundle["config"], ensure_ascii=False))
        self.assertEqual(bundle["archive"]["bot_diaries"], old_store["bot_diaries"])


if __name__ == "__main__":
    unittest.main()
