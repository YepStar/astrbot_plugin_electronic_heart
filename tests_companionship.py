"""Regression coverage for behavior imported from the previous companion."""
from __future__ import annotations

import asyncio
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace as NS

from .candidates import propose
from .companionship import Companionship, advance_meals, foreign_dialogue, life_hint, normalize
from .dialogue import resolve, risks, approve
from .debounce import TextDebounce
from .delivery import render, replace_reply_text
from .emotion import BEIJING
from .memo import change, notes, reminder_delivered
from .runtime import eligible_source, parse_object


class CompanionshipTests(unittest.IsolatedAsyncioTestCase):
    async def test_debounce_flush_scope_limit_and_order(self):
        buffer = TextDebounce()
        first = asyncio.create_task(buffer.add("owner", "第一段", .04, .15, 3))
        await asyncio.sleep(.005)
        second = asyncio.create_task(buffer.add("owner", "第二段", .04, .15, 3))
        await asyncio.sleep(.005)
        other = asyncio.create_task(buffer.add("other", "另一个人", .04, .15, 3))
        await asyncio.sleep(.005)
        self.assertEqual(await buffer.add("owner", "第三段", .04, .15, 3), "第一段\n第二段\n第三段")
        self.assertIsNone(await first)
        self.assertIsNone(await second)
        buffer.flush("other")
        self.assertEqual(await other, "另一个人")
        self.assertEqual(buffer.batches, {})

    async def test_review_only_changes_risky_reply_and_keeps_numbers(self):
        async def generate(system, payload, **kwargs):
            self.assertIn("dialogue", payload)
            return {"reject": True} if "draft" in payload else {"text": "那就按你说的 15 分钟来。"}
        host = NS(generate_json=generate, config={"continuity":{"semantic_review":True}})
        rows = [{"role":"assistant", "content":"周末走着瞧，我会等你回来再慢慢聊。"}]
        draft = "周末走着瞧，我会等你回来再慢慢聊，间隔 15 分钟。"
        changed, record = await approve(host, resolve("间隔改成 15 分钟", rows, {}), draft, {}, 0)
        self.assertIn("15", changed)
        self.assertEqual(record["status"], "已改写")
        self.assertEqual(await approve(host, resolve("重复一遍", rows, {}), draft, {}, 0), (draft, None))

    async def test_reviewer_checks_rephrased_old_clause_when_new_plan_was_ignored(self):
        prior = "要是真下雪，你路上一定要注意保暖，羽绒服拉链拉好呀。"
        draft = "我赶紧又去查了下实时天气。要是真遇上暴雪，你路上可得把羽绒服拉链拉好，到了酒店记得跟我说一声呀。"
        inbound = "不啦，还在赶火车，打算看看小说"
        turn = resolve(inbound, [{"role":"assistant", "content":prior}], {})
        self.assertIn("疑似复述", risks(turn, draft, {}, 0))

    async def test_voice_translation_only_follows_successful_audio(self):
        async def voice(text):
            return "audio.wav" if "wait" in text else ""
        async def translate(text):
            self.assertIn("wait", text)
            return "我会等你。"
        at = datetime(2026, 12, 7, 10, tzinfo=BEIJING)
        self.assertTrue(foreign_dialogue("I will wait for you."))
        self.assertTrue(foreign_dialogue("Good night."))
        self.assertTrue(foreign_dialogue("Hola"))
        self.assertTrue(foreign_dialogue("おやすみ"))
        self.assertFalse(foreign_dialogue("AI 聊天测试"))
        delivered = await render("I will wait for you.\n另一个段落", at, lambda text: ("plain", text),
                                 lambda path, text: ("voice", text), voice, translate)
        self.assertEqual(delivered, [("voice", "I will wait for you."), ("plain", "我会等你。"), ("plain", "另一个段落")])

    async def test_confirmed_offer_cannot_repeat_on_failure(self):
        async def unavailable(*args, **kwargs):
            raise TimeoutError
        draft = "要不要给你煮碗热汤面？"
        turn = resolve("好呀", [{"role":"assistant","content":draft}], {})
        result, record = await approve(NS(generate_json=unavailable), turn, draft, {}, 0)
        self.assertEqual(result, "")
        self.assertEqual(record["status"], "未发送")

    def test_rewrite_replaces_prebuilt_text_without_dropping_media(self):
        class Plain:
            def __init__(self, text):
                self.text = text

        image = object()
        draft = "旧动作\n旧台词"
        revised = "承接确认后的新台词"
        chain = [Plain("旧动作"), Plain("旧台词"), image]
        updated = replace_reply_text(chain, Plain, draft, revised)
        self.assertEqual(updated[0].text, revised)
        self.assertIs(updated[1], image)
        self.assertEqual(len(updated), 2)
        self.assertIsNone(replace_reply_text(updated, Plain, draft, revised))
        self.assertIsNone(replace_reply_text([Plain("其他回复"), image], Plain, draft, revised))
        self.assertIsNone(replace_reply_text([chain[0], image, chain[1]], Plain, draft, revised))

    async def test_daily_runtime_uses_dated_evidence_and_scoped_story_candidate(self):
        now = datetime(2026, 12, 7, 10, tzinfo=BEIJING)
        prior = (now - timedelta(days=1)).timestamp()
        history = [{"role": "user", "text": "昨天聊了读书", "at": prior},
                   {"role": "assistant", "text": "可以聊聊最近读到的书", "at": prior}]
        profile = {"turn_context": history}
        outputs = iter([
            {"summary": "昨天聊了读书", "residues": ["读书"]},
            {"dream": "梦见了书架", "afterglow": "安静", "fragments": ["书架"]},
            {"outline": "打算找书看", "share_seed": "待会想挑一本书"},
            {"headline": "日常观察", "findings": ["可承接读书话题"],
             "cases": [{"evidence_index": 0, "observation": "用户提过读书"}, {"evidence_index": 12, "observation": "错误"}],
             "suggestions": ["保留未完书单"]},
        ])
        async def generate(system, payload, **kwargs):
            return next(outputs)
        async def planning(query):
            return "书桌"
        settings = {"yesterday": True, "dreams": True, "story": True, "diagnostic_review": True}
        host = NS(config={"continuity": settings}, generation=0, generate_json=generate, planning_context=planning,
                  blocking_reason=lambda: "", log_runtime_failure=lambda failure: self.fail(failure),
                  store=NS(save=lambda: None), lock=asyncio.Lock())
        runtime = Companionship(host)
        for _ in range(4):
            await runtime.run(profile, now, {"mood": "平静"}, [{"id": "read", "title": "读书"}])
        self.assertIn("昨天聊了读书", life_hint(profile, now.date().isoformat(), now, settings))
        self.assertEqual(profile["dream_history"]["2026-12-07"]["dream"], "梦见了书架")
        self.assertFalse(propose(profile, now, {}))
        self.assertEqual(propose(profile, now, {"story_candidate": True})[0]["source"], "story")
        self.assertEqual(len(profile["diagnostic_reviews"]["2026-12-06"]["cases"]), 1)
        self.assertEqual(normalize("expression_learning", {"rules": [{"scene": "收尾", "preference": "简短"}, {"scene": [], "preference": "无效"}]}, [])["rules"],
                         [{"scene": "收尾", "preference": "简短"}])

    async def test_due_note_does_not_wait_for_chat_and_monthly_reminder_advances(self):
        at = datetime(2026, 1, 31, 10, tzinfo=BEIJING)
        profile = {"legacy_archive": {"memo_notes": [{"id": "kept", "title": "旧记录", "status": "active"}]}}
        result = change(profile, {"action": "save", "title": "月底查看", "due_at": at.timestamp(),
                                  "remind_enabled": True, "repeat": "monthly"}, at.timestamp() - 600)
        item = next(row for row in result if row["id"] != "kept")
        settings = {"enabled": True, "start_hour": 8, "end_hour": 22, "daily_limit": 50, "minimum_gap": 15}
        source = eligible_source(profile, at, settings, reminder_only=True)
        self.assertEqual(source["note_id"], item["id"])
        self.assertIsNone(eligible_source(profile, at, settings))
        reminder_delivered(profile, source, at)
        feb = next(row for row in notes(profile) if row["id"] == item["id"])
        self.assertEqual(datetime.fromtimestamp(feb["due_at"], BEIJING).day, 28)
        completed = change(profile, {"action": "complete", "id": item["id"]}, at.timestamp() + 10)
        self.assertEqual(next(row for row in completed if row["id"] == item["id"])["due_at"], feb["due_at"])
        march = change(profile, {"action": "complete", "id": item["id"]}, feb["due_at"])
        self.assertEqual(datetime.fromtimestamp(next(row for row in march if row["id"] == item["id"])["due_at"], BEIJING).day, 31)
        change(profile, {"action": "delete", "id": item["id"]}, at.timestamp())
        self.assertEqual([row["id"] for row in notes(profile)], ["kept"])

    def test_virtual_meal_keeps_provenance_and_deduplicates(self):
        now = datetime(2026, 12, 7, 12, tzinfo=BEIJING)
        profile = {}
        slot = {"id": "meal-1", "title": "吃午饭"}
        self.assertTrue(advance_meals(profile, now, slot))
        self.assertFalse(advance_meals(profile, now, slot))
        self.assertFalse(advance_meals(profile, now, {"id": "meal-2", "title": "吃午饭"}))
        self.assertIn("虚构", life_hint(profile, "2026-12-07", now, {"meals": True}))

    def test_structured_reply_extracts_one_object_without_accepting_multiple(self):
        self.assertEqual(parse_object('<think>先想一下</think>以下是输出：\n```json\n{"outline":"读书"}\n```'), {"outline": "读书"})
        self.assertEqual(parse_object('结果如下：{"translation":"晚安"}'), {"translation": "晚安"})
        for invalid in ('没有正文', '[{"one":1}]', '```json\n{"one":1}\n```\n```json\n{"two":2}\n```'):
            with self.assertRaises(ValueError):
                parse_object(invalid)

    async def test_expression_learning_refreshes_from_delivered_samples(self):
        at = datetime(2026, 12, 7, 20, tzinfo=BEIJING)
        profile = {"expression_sample_count": 8,
                   "expression_samples": [{"user": "可以简短一点", "assistant": "好。"}] * 8}
        async def generate(system, payload, **kwargs):
            self.assertEqual(len(payload["samples"]), 8)
            return {"rules": [{"scene": "句长", "preference": "简短"}]}
        options = {"expression_learning": True}
        host = NS(config={"continuity": options}, generation=0, generate_json=generate,
                  blocking_reason=lambda: "", log_runtime_failure=lambda failure: self.fail(failure),
                  lock=asyncio.Lock(), store=NS(save=lambda: None))
        runtime = Companionship(host)
        await runtime.run(profile, at, {}, [])
        self.assertEqual(profile["companionship"]["expression_learning"]["sample_count"], 8)
        draft = profile["expression_review"]["drafts"]["句长"]
        self.assertEqual((draft["preference"], draft["status"]), ("简短", "pending"))
        self.assertNotIn("简短", life_hint(profile, at.date().isoformat(), at, options))
