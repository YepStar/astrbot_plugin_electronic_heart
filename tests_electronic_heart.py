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

from .candidates import propose
from .continuity import conversation_hint, keep_scene, keep_turn, life_summary, note_user_intent
from .expression import LABELS, disabled, project
from .activity import active_activity, close_day, observe_activity
from .cycle import phase_at, with_cycle
from .delivery import render, segments
from .emotion import BEIJING, Emotion
from .history import native_timestamps
from .knowledge import knowledge_context
from .profiles import Profiles, defaults
from .life import choose_activity, validate_plan
from .media import read_media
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
        hint = conversation_hint(profile, now.timestamp(), "还有一件事", [])
        self.assertIn("我补一句", hint)
        self.assertIn("我刚听完这首歌。", hint)
        note_user_intent(profile, "我们约好下次一起聊那本书。", now.timestamp())
        note_user_intent(profile, "我们约好再看一本书？", now.timestamp())
        self.assertEqual(len(profile["open_loops"]), 1)

    def test_proactive_uses_share_seed_and_detects_due_reminder(self):
        now = datetime(2026, 12, 7, 12, tzinfo=BEIJING)
        profile = {
            "scene_timeline": {"current": {"key": ["2026-12-07", "planned", "clean"], "title": "整理房间"}},
            "legacy_archive": {
                "bot_diaries": [{"date": "2026-12-07", "body": "仅私密正文", "share_seed": "今天听到一首好歌"}],
                "memo_notes": [{"id": "m", "title": "归还书籍", "remind_enabled": True, "due_at": now.timestamp()}],
            },
        }
        candidates = propose(profile, now, {})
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
                    (2, "其他资料", json.dumps({"kb_doc_id": "two"})),
                ])
            self.assertEqual(knowledge_context(root, "doc:demo:one", "冷月"), "冷月资料")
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
                      generate_json=generate, read_recent=recent, render_for_origin=render, selected_persona=selected,
                      lock=asyncio.Lock(), origin="test:FriendMessage:42", persona="冷月", generation=0,
                      blocking_reason=lambda: "", store=NS(save=lambda: None),
                      send_proactive=send, archive_proactive=archive,
                      context=NS(conversation_manager=NS(get_curr_conversation_id=getcid)))
            runtime = Runtime(host)
            await runtime.proactive(profile, now, {"mood": "平常"})
            await runtime.proactive(profile, now, {"mood": "平常"})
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
            self.assertEqual(requests, [(WEATHER_URL, {"adcode": "320200", "hourly": "true", "lang": "zh"})])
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
