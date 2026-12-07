from datetime import datetime, timedelta
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase
import asyncio

from .activity import close_day
from .candidates import propose
from .delivery import render
from .emotion import BEIJING
from .life_records import conversation_receipts, diary_derivatives, diary_hint
from .runtime import Runtime


class LifeRecordsTests(IsolatedAsyncioTestCase):
    def test_closed_conversation_becomes_private_activity_without_copying_text(self):
        start = datetime(2026, 12, 7, 23, 32, tzinfo=BEIJING)
        turns = [{"at": (start + timedelta(minutes=i)).timestamp(), "role": role, "text": text}
                 for i, (role, text) in enumerate([("user", "甲"), ("assistant", "这句不公开"),
                                                   ("user", "乙"), ("user", "丙")])]
        profile = {"turn_context": turns}
        self.assertFalse(conversation_receipts(profile, start + timedelta(minutes=10)))
        next_day = start + timedelta(minutes=30)
        self.assertTrue(conversation_receipts(profile, next_day))
        self.assertFalse(conversation_receipts(profile, next_day))
        activity = profile["activities"][0]
        self.assertFalse(activity["shareable"])
        self.assertNotIn("这句不公开", str(activity))
        self.assertTrue(close_day(profile, start.date(), {"activity_preference": "quiet", "mood": "舒缓"}))
        self.assertIn("23:32–23:35", profile["day_records"]["2026-12-07"]["diary"])
        self.assertFalse(propose(profile, start, {}))

    async def test_diary_derivatives_are_grounded_and_only_extracted_once(self):
        now = datetime(2026, 12, 7, 13, tzinfo=BEIJING)
        body = "窗边放着一只温水杯。书单还没整理。"
        record = {"diary": body, "generated_by": "model"}
        profile = {"day_records": {"2026-12-07": record}}
        calls = []
        async def generate(system, data, *, task):
            calls.append(task)
            return {"imagery": ["温水杯", "并不存在的海"], "threads": ["窗边"], "open_items": ["书单还没整理"]}
        host = NS(generate_json=generate, generation=0, lock=asyncio.Lock(),
                  blocking_reason=lambda: "", store=NS(save=lambda: None))
        runtime = Runtime(host)
        await runtime.extract_diary_derivatives(profile, now)
        await runtime.extract_diary_derivatives(profile, now)
        self.assertEqual(calls, ["diary_derivatives"])
        self.assertEqual(record["derivatives"]["imagery"], ["温水杯"])
        self.assertIn("书单还没整理", diary_hint(profile, now.date()))
        self.assertFalse(propose(profile, now, {}))

    async def test_action_address_uses_original_offsets_preserves_third_person_and_speech(self):
        at = datetime(2026, 12, 7, 16, tzinfo=BEIJING)
        action = "「听到这句忍不住弯起眼睛笑了一下，顺手帮他把外套接过来挂好」"
        other = "「把小林的围巾递给他，顺手收好其他衣服」"
        dialogue = "你刚才提到他了。"
        async def identify(payload):
            self.assertEqual(len(payload), 2)
            self.assertEqual([row["action"] for row in payload], [action, other])
            self.assertEqual(len(payload[1]["occurrences"]), 1)
            return {"user_refs": [[0], []], "other_refs": [{}, {"0": "小林"}]}
        result = await render(f"{action}\n{other}\n{dialogue}", at, lambda text: text,
                              lambda path, text: path, None, identify=identify)
        self.assertEqual(result, [action.replace("帮他", "帮你"), other, dialogue])

    async def test_inline_action_addresses_user_in_text_mode(self):
        now = datetime(2026, 12, 7, 20, tzinfo=BEIJING)
        action = "「拉着他在沙发上坐下，顺手把温水杯递进他手里」"
        dialogue = "今天气温确实跌得厉害。快喝口热水暖一暖，一会儿就不觉得冷了。"
        async def identify(payload):
            self.assertEqual(payload[0]["action"], action)
            self.assertEqual(len(payload[0]["occurrences"]), 2)
            return {"user_refs": [[0, 1]]}
        parts = await render(action + " " + dialogue, now, lambda text: text,
                             lambda path, text: path, None, identify=identify)
        self.assertEqual(parts, [action.replace("他", "你"), dialogue])

    async def test_text_mode_model_splits_middle_action_and_preserves_spoken_quote(self):
        now = datetime(2026, 12, 7, 20, tzinfo=BEIJING)
        first = "你刚才说「好冷」。"
        action = "把热水递了过去。"
        last = "先喝一点。"
        async def classify(blocks):
            self.assertEqual(blocks, [first + action + last])
            return {"blocks": [[{"kind": "speech", "text": first},
                                {"kind": "action", "text": action},
                                {"kind": "speech", "text": last}]]}
        parts = await render(first + action + last, now, lambda text: text,
                             lambda path, text: path, None, classify=classify)
        self.assertEqual(parts, [first, f"「{action}」", last])
