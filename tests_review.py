from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch

from .activity import close_day
from .agenda import advance_simulation, current_occurrence, reconcile, snapshot_day
from .agreements import agreement_hint, agreements, change_agreement
from .candidates import propose
from .continuity import keep_scene, life_summary
from .emotion import BEIJING
from .runtime import Runtime
from .style_review import change_style, review_view, stage_learned, style_hint


class ReviewTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 8, 12, tzinfo=BEIJING)
        self.emotion = {"mood": "平静", "mode": "calm", "activity_preference": "routine"}
        self.day = self.now.date().isoformat()
        self.slot = {"id": "generated-1", "title": "整理阅读笔记", "kind": "routine", "fixed": False,
                     "date": self.day, "start": "10:00", "end": "11:00"}

    def host(self, profile):
        return NS(generation=0, persona="冷月", origin="test:FriendMessage:1", plan=[], lock=asyncio.Lock(),
                  store=NS(profile=lambda *args, **kwargs: profile, save=Mock()), _snapshot=lambda _: self.emotion,
                  config={"life": {"generate_schedule": True, "write_private_records": True},
                          "proactive": {"enabled": True}},
                  selected_persona=AsyncMock(return_value=True), blocking_reason=lambda: "",
                  planning_context=AsyncMock(return_value=""), refresh_creative_shares=AsyncMock(),
                  generate_json=AsyncMock(side_effect=TimeoutError), log_runtime_failure=Mock())

    async def test_slow_failed_diary_cannot_block_schedule_or_reminders(self):
        profile = {"day_records": {self.day: {"generated_by": "template"}}}
        host = self.host(profile)
        runtime = Runtime(host)
        release, entered, contact, planned = (asyncio.Event() for _ in range(4))

        async def write(_):
            entered.set()
            await release.wait()
            raise TimeoutError

        async def reminder(profile, now, emotion, *, reminder_only=False):
            if reminder_only:
                contact.set()
                return True

        async def generate(*args):
            planned.set()

        runtime.write_records = AsyncMock(side_effect=write)
        runtime.proactive = AsyncMock(side_effect=reminder)
        runtime.generate_plan = AsyncMock(side_effect=generate)
        try:
            await runtime.tick(self.now)
            for event in (entered, contact, planned):
                await asyncio.wait_for(event.wait(), 1)
            active = runtime.jobs["records"]
            await runtime.tick(self.now + timedelta(minutes=1))
            self.assertIs(runtime.jobs["records"], active)
            release.set()
            await asyncio.gather(*runtime.jobs.values())
            host.log_runtime_failure.assert_called_once_with("diary: TimeoutError")
        finally:
            await runtime.stop()

    async def test_timeout_uses_local_schedule_and_retains_already_started_occurrence(self):
        profile = {"generated_plan": {"date": self.day, "slots": [self.slot]}}
        before = self.now.replace(hour=10, minute=25)
        advance_simulation(profile, self.slot, before)
        advance_simulation(profile, None, self.now)
        runtime = Runtime(self.host(profile))
        with patch("astrbot_plugin_electronic_heart.runtime.datetime") as clock:
            clock.now.return_value = self.now
            self.assertTrue(await runtime.generate_plan(profile, self.now, self.emotion, manual=True))
            slots = profile["generated_plan"]["slots"]
            self.assertEqual(slots[0], self.slot)
            self.assertTrue(slots[1:])
            self.assertTrue(all(row["start"] > "12:00" for row in slots[1:]))
            self.assertEqual(len({row["id"] for row in slots}), len(slots))
            self.assertTrue(await runtime.generate_plan(profile, self.now, self.emotion, manual=True))
            self.assertEqual(profile["generated_plan"]["slots"], slots)
        tomorrow = self.now + timedelta(days=1)
        dated = profile["agenda_days"][self.day]
        rows, _ = reconcile(dated, [], tomorrow, days=0, target_day=self.now.date(),
                            simulation=profile["agenda_simulation"])
        self.assertEqual(rows[0]["status"], "simulated")

    def test_finished_virtual_schedule_reaches_context_but_not_proactive_or_factual_diary(self):
        profile = {"generated_plan": {"date": self.day, "slots": [self.slot]}}
        before = self.now.replace(hour=10, minute=25)
        occurrence = current_occurrence(self.slot, before)
        keep_scene(profile, self.slot, None, None, before)
        snapshot_day(profile, [self.slot], self.now.date())
        advance_simulation(profile, self.slot, before)
        at_boundary = before.replace(hour=11, minute=0)
        advance_simulation(profile, None, at_boundary)
        self.assertEqual(propose(profile, before, {}, occurrence=occurrence)[0]["id"], occurrence["ref"])
        self.assertFalse(propose(profile, at_boundary, {}, occurrence=occurrence))
        summary = life_summary(profile, at_boundary)
        self.assertIn("角色虚拟日程已完成", summary)
        self.assertNotIn("日程候选）：整理阅读笔记", summary)
        self.assertFalse(close_day(profile, self.now.date(), self.emotion))

    def test_imported_agreement_edit_and_closed_status_reach_both_consumers(self):
        profile = {"user_archive": {"owner": {"open_loops": [
            {"id": "legacy-1", "summary": "下次聊那本书", "status": "pending", "created_at": self.now.timestamp()}
        ]}}}
        view = agreements(profile)[0]
        token = {"id": view["id"], "revision": 0}
        rows, index, edited = change_agreement(profile, {**token, "action": "edit", "topic": "下次聊心理学那本书"},
                                               self.now.timestamp())
        rows[index] = edited
        self.assertEqual(propose(profile, self.now, {})[0]["title"], "下次聊心理学那本书")
        with self.assertRaises(ValueError):
            change_agreement(profile, {**token, "action": "complete"}, self.now.timestamp())
        for revision, action, status in ((1, "complete", "completed"), (2, "reopen", "open"), (3, "cancel", "cancelled")):
            rows, index, changed = change_agreement(profile, {**token, "revision": revision, "action": action},
                                                     self.now.timestamp())
            rows[index] = changed
            self.assertEqual(agreements(profile)[0]["status"], status)
        self.assertFalse(propose(profile, self.now, {}))
        self.assertIn("下次聊心理学那本书（已取消）", agreement_hint(profile, self.now.timestamp()))

    def test_learned_and_legacy_styles_require_approval_and_explicit_application(self):
        profile = {"companionship": {"expression_learning": {"rules": [{"scene": "句长", "preference": "简短"}]}}}
        now = self.now.timestamp()

        def change(action, **fields):
            payload = {"scene": "句长", "revision": review_view(profile)["revision"], "action": action, **fields}
            profile["expression_review"] = change_style(profile, payload, now)

        self.assertEqual(review_view(profile)["drafts"]["句长"]["status"], "pending")
        self.assertFalse(style_hint(profile))
        with self.assertRaises(ValueError):
            change("apply")
        change("approve")
        self.assertFalse(style_hint(profile))
        change("apply")
        self.assertIn("简短", style_hint(profile))
        change("edit", preference="控制在两句话内")
        stage_learned(profile, [{"scene": "句长", "preference": "写长文"}], now)
        self.assertEqual(review_view(profile)["drafts"]["句长"]["preference"], "控制在两句话内")
        self.assertIn("简短", style_hint(profile))
        change("reject")
        stage_learned(profile, [{"scene": "句长", "preference": "控制在两句话内"}], now)
        self.assertEqual(review_view(profile)["drafts"]["句长"]["status"], "rejected")
        change("withdraw")
        self.assertFalse(style_hint(profile))
