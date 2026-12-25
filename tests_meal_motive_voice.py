"""Regression tests for unmarked voice narration and scoped meal care."""
from __future__ import annotations

import asyncio
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace as NS

from .delivery import render, segments
from .emotion import BEIJING
from .meals import display_feedback, feedback_hint, meal_candidate, note_offer, observe_feedback, persona_food_hint
from .proactive_motive import judge, waiting
from .runtime import Runtime, eligible_source


SCREENSHOT_ACTION = "握着温水杯轻轻抿了一口，弯起眼睛笑。"
SCREENSHOT_DIALOGUE = "不冷呀，屋里开着暖气呢，穿着开衫正合适。倒是你，下班路上要是觉得冷，就把外套扣好点。"


class MealMotiveVoiceTests(unittest.IsolatedAsyncioTestCase):
    async def test_screenshot_action_stays_text_and_tts_receives_only_dialogue(self):
        heard = []
        async def synthesize(text):
            heard.append(text)
            return "audio.wav"
        at = datetime(2026, 12, 7, 16, tzinfo=BEIJING)
        wanted = f"「{SCREENSHOT_ACTION}」"
        async def classify(blocks):
            self.assertEqual(blocks, [SCREENSHOT_ACTION + SCREENSHOT_DIALOGUE])
            return {"blocks": [[{"kind": "action", "text": SCREENSHOT_ACTION},
                                {"kind": "speech", "text": SCREENSHOT_DIALOGUE}]]}
        sent = await render(SCREENSHOT_ACTION + SCREENSHOT_DIALOGUE, at,
                            lambda text: ("text", text), lambda path, text: ("audio", text), synthesize,
                            classify=classify)
        self.assertEqual(heard, [SCREENSHOT_DIALOGUE])
        self.assertEqual(sent, [("text", wanted), ("audio", SCREENSHOT_DIALOGUE)])

    async def test_narration_fallback_keeps_order_on_tts_failure(self):
        async def synthesize(text):
            raise OSError("TTS unavailable")
        at = datetime(2026, 12, 7, 16, tzinfo=BEIJING)
        lead, dialogue = "她放下杯子，轻声说：", "“等你回家。”"
        text = lead + dialogue
        async def classify(blocks):
            return {"blocks": [[{"kind": "action", "text": lead},
                                {"kind": "speech", "text": dialogue}]]}
        output = await render(text, at, lambda text: text, lambda path, text: path, synthesize, classify=classify)
        self.assertEqual(output, [f"「{lead}」", dialogue])
        self.assertEqual(segments(text, at), [(False, text)])

    async def test_bad_model_partition_preserves_text_without_reading_narration(self):
        async def classify(blocks):
            return {"blocks": [[{"kind": "speech", "text": "改过的字"}]]}
        async def synthesize(_):
            self.fail("Invalid model partition must fall back to plain text")
        at = datetime(2026, 12, 7, 16, tzinfo=BEIJING)
        text = SCREENSHOT_ACTION + SCREENSHOT_DIALOGUE
        output = await render(text, at, lambda value: value, lambda path, text: path,
                              synthesize, classify=classify)
        self.assertEqual(output, [text])

    def test_meal_care_low_frequency_and_user_feedback(self):
        noon = datetime(2026, 12, 7, 12, tzinfo=BEIJING)
        evening = noon.replace(hour=18)
        self.assertIsNone(meal_candidate({}, noon.replace(hour=10)))
        profile = {}
        candidate = meal_candidate(profile, noon)
        self.assertEqual(candidate["meal"], "午餐")
        note_offer(profile, candidate, noon)
        self.assertTrue(observe_feedback(profile, "吃了煎饺", noon + timedelta(minutes=10)))
        self.assertIn("煎饺", feedback_hint(profile, noon + timedelta(minutes=11)))
        self.assertIsNone(meal_candidate(profile, evening))
        self.assertFalse(observe_feedback(profile, "给你买了电脑", evening))
        self.assertTrue(observe_feedback(profile, "给你煮了小米粥", evening))
        self.assertIn("只可作为饮食计划候选", persona_food_hint(profile, evening))
        self.assertNotIn("已完成", str(display_feedback(profile)))

    def test_meal_feedback_suppresses_reasking_without_retaining_note_when_disabled(self):
        now = datetime(2026, 12, 7, 12, tzinfo=BEIJING)
        profile = {}
        self.assertFalse(observe_feedback(profile, "如果我吃了米饭", now))
        self.assertFalse(observe_feedback(profile, "我吃了药", now))
        self.assertTrue(observe_feedback(profile, "午饭还没吃", now, keep=False))
        self.assertNotIn("meal_feedback", profile)
        self.assertIsNone(meal_candidate(profile, now))
        self.assertIsNotNone(meal_candidate(profile, now.replace(hour=18)))
        self.assertTrue(observe_feedback(profile, "以后别再问我吃没吃饭", now))
        self.assertIsNone(meal_candidate(profile, now.replace(hour=18)))
        self.assertTrue(observe_feedback(profile, "以后请问我吃饭", now))
        self.assertIsNotNone(meal_candidate(profile, now.replace(hour=18)))

    async def test_proactive_waits_before_drafting_and_user_reminder_bypasses(self):
        now = datetime(2026, 12, 7, 12, tzinfo=BEIJING)
        inbound = now.timestamp() - 3 * 3600
        profile = {"emotion": {"last_inbound": inbound}, "memo_notes": [
            {"id": "n1", "title": "查看邮件", "status": "active", "remind_enabled": True, "due_at": now.timestamp()},
        ]}
        calls = []
        async def generate(system, payload, **kwargs):
            calls.append(system)
            return {"send": False, "reason": "poor_timing"}
        async def read_recent():
            return "cid", []
        host = NS(generation=1, config={"proactive": {"enabled": True, "persona_motive": True, "start_hour": 0,
                                                    "end_hour": 24},
                                         "continuity": {"meals": True, "meal_care": True}},
                  plan=[],
                  lock=asyncio.Lock(), blocking_reason=lambda: "", store=NS(save=lambda: None),
                  generate_json=generate, read_recent=read_recent)
        runtime = Runtime(host)
        self.assertIsNone(await runtime.proactive(profile, now, {"mood": "安静", "activity_preference": "quiet"}))
        self.assertEqual(len(calls), 1)
        self.assertEqual(profile["proactive_motive"]["reason"], "poor_timing")
        self.assertTrue(waiting(profile, now))
        self.assertIsNone(eligible_source(profile, now, runtime.proactive_settings()))
        self.assertEqual(eligible_source(profile, now, runtime.proactive_settings(), reminder_only=True)["source"], "reminder")
        weather = {"source": "weather", "id": "rain"}
        self.assertEqual(eligible_source(profile, now, runtime.proactive_settings(), weather), weather)
        profile["emotion"]["last_inbound"] = now.timestamp()
        self.assertFalse(waiting(profile, now))

    async def test_positive_motive_is_reused_only_for_same_candidate_and_inbound(self):
        now = datetime(2026, 12, 7, 12, tzinfo=BEIJING)
        source = meal_candidate({}, now)
        calls = []
        async def generate(system, payload, **kwargs):
            calls.append(payload)
            return {"send": True, "reason": "care"}
        host = NS(generate_json=generate, config={})
        first = await judge(host, {}, source, now, {"mood": "放松"}, [], 100)
        self.assertTrue(first["allow"])
        profile = {"proactive_motive": first}
        self.assertEqual(await judge(host, profile, source, now + timedelta(minutes=5), {}, [], 100), first)
        self.assertEqual(len(calls), 1)
        await judge(host, profile, source, now + timedelta(minutes=5), {}, [], 200)
        self.assertEqual(len(calls), 2)
