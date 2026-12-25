"""Regression checks for unanswered contacts and operational metrics."""
import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, Mock, patch

from .continuity import keep_turn
from .emotion import BEIJING
from .operation_stats import audit, count_usage, last_contact_at, statistics, unanswered
from .proactive_gate import contact_wait
from .runtime import Runtime, selection


class OperationTests(TestCase):
    def test_unanswered_grows_then_pauses_until_new_message(self):
        now = datetime(2026, 12, 7, 16, tzinfo=BEIJING)
        day = now.date().isoformat()
        profile = {"emotion": {"last_inbound": now.timestamp() - 10800},
                   "activities": [{"ended_at": now.isoformat(), "source": "music", "id": "fresh",
                                   "title": "听了一首新歌", "shareable": True}]}
        settings = {"enabled": True, "minimum_gap": 15, "daily_limit": 50, "unanswered_pause_after": 2}
        proactive = {"day": day, "source_key": ["story", "x"], "status": "delivered",
                     "started_at": now.timestamp() - 18 * 60, "title": "写信"}
        profile["proactive_receipts"] = [proactive]
        profile["proactive_delivery"] = {**proactive, "status": "archived"}
        self.assertEqual(unanswered(profile, settings), (1, 1.35, False))
        self.assertEqual(selection(profile, now, settings), (None, "未回应降速中"))
        self.assertEqual(selection(profile, now + timedelta(minutes=3), settings)[0]["id"], "fresh")
        profile["proactive_receipts"].append({**proactive, "source_key": ["weather", "rain"]})
        self.assertEqual(unanswered(profile, settings)[0], 1)
        profile["proactive_receipts"].append({**proactive, "source_key": ["story", "y"]})
        self.assertTrue(unanswered(profile, settings)[2])
        self.assertIn("连续 2 次", selection(profile, now, settings)[1])
        profile["emotion"]["last_inbound"] = now.timestamp()
        self.assertEqual(unanswered(profile, settings), (0, 1, False))

    def test_stats_do_not_estimate_unknown_tokens_and_coalesce_gate_checks(self):
        at = datetime(2026, 12, 7, 16, tzinfo=BEIJING)
        profile = {}
        count_usage(profile, at, "voice_narration", "provider A",
                    SimpleNamespace(input=90, output=11, input_cached=20))
        count_usage(profile, at, "voice_narration", "provider A", None)
        self.assertTrue(audit(profile, at, "blocked", "时段未到"))
        self.assertFalse(audit(profile, at + timedelta(minutes=1), "blocked", "时段未到"))
        audit(profile, at, "delivered", "平台确认")
        report = statistics(profile, {}, at)
        self.assertEqual(report["usage"][0]["calls"], 2)
        self.assertEqual(report["usage"][0]["reported"], 1)
        self.assertEqual(report["usage"][0]["input"], 90)
        self.assertEqual(report["usage"][0]["cached"], 20)
        self.assertEqual(report["contacts"][-1]["blocked"], 1)
        self.assertEqual(len(report["days"]), 7)

    def test_expired_policy_noise_is_hidden_but_actual_attempts_still_count(self):
        at = datetime(2026, 12, 8, 0, tzinfo=BEIJING)
        profile = {}
        audit(profile, at, "blocked", "当前不在允许触达的时段", {"source": "weather"})
        audit(profile, at + timedelta(minutes=16), "blocked", "私聊空闲期未到")
        audit(profile, at + timedelta(minutes=17), "deferred", "近期已经聊过")
        audit(profile, at + timedelta(minutes=18), "blocked", "未通过发送前复核")
        report = statistics(profile, {}, at)
        self.assertEqual(report["contacts"][-1]["blocked"], 2)
        self.assertEqual(len(report["audit"]), 2)
        self.assertEqual(len(profile["proactive_audit"]), 4)

    def test_waits_are_aligned_to_the_next_open_window_and_day_budget(self):
        at = datetime(2026, 12, 7, 22, 20, tzinfo=BEIJING)
        opening = datetime(2026, 12, 8, 9, tzinfo=BEIJING)
        settings = {"enabled": True, "start_hour": 9, "end_hour": 23, "idle_minutes": 90, "daily_limit": 1}
        profile = {"emotion": {"last_inbound": at.timestamp()}}
        wait = contact_wait(profile, at, settings, "ordinary")
        self.assertEqual(wait.reason, "私聊空闲期未到")
        self.assertEqual(wait.retry_at, opening.timestamp())
        self.assertIsNone(contact_wait(profile, opening, settings, "ordinary"))
        profile["proactive_receipts"] = [{"day": "2026-12-07", "started_at": at.timestamp(),
                                          "source_key": ["weather", "rain"], "status": "archived"}]
        self.assertEqual(contact_wait(profile, at, settings, "reminder").retry_at, opening.timestamp())

    def test_normal_reply_does_not_reset_the_minimum_proactive_gap(self):
        sent = datetime(2026, 12, 8, 9, tzinfo=BEIJING)
        at = sent + timedelta(hours=1)
        profile = {"emotion": {"last_inbound": (sent - timedelta(minutes=20)).timestamp()},
                   "proactive_delivery": {"started_at": sent.timestamp(), "status": "archived"}}
        settings = {"enabled": True, "start_hour": 9, "end_hour": 23, "minimum_gap": 180,
                    "idle_minutes": 30, "daily_limit": 50, "unanswered_start": 3}
        expected = sent + timedelta(hours=3)
        self.assertEqual(contact_wait(profile, at, settings, "ordinary").retry_at, expected.timestamp())
        profile["emotion"]["last_inbound"] = at.timestamp()
        keep_turn(profile, "assistant", "普通回复", (at + timedelta(minutes=1)).timestamp())
        self.assertEqual(last_contact_at(profile), sent.timestamp())
        self.assertEqual(contact_wait(profile, at, settings, "ordinary").retry_at, expected.timestamp())
        self.assertIsNone(contact_wait(profile, expected, settings, "ordinary"))
        profile["emotion"]["last_inbound"] = (expected - timedelta(minutes=2)).timestamp()
        self.assertEqual(contact_wait(profile, expected, settings, "ordinary").reason, "私聊空闲期未到")
        self.assertIsNone(contact_wait(profile, expected, settings, "reminder"))


class ContactRetryTests(IsolatedAsyncioTestCase):
    async def test_closed_window_does_not_fetch_weather_or_rewrite_waits(self):
        now = datetime(2026, 12, 8, 2, tzinfo=BEIJING)
        opening = now.replace(hour=9)
        profile = {"emotion": {"last_inbound": (now - timedelta(hours=4)).timestamp()}}
        host = SimpleNamespace(config={"proactive": {"enabled": True}, "weather": {"enabled": True, "reminders": True}},
                               lock=asyncio.Lock(), store=SimpleNamespace(save=Mock()), persona="test",
                               weather=SimpleNamespace(get=AsyncMock(return_value=None)))
        runtime = Runtime(host)
        runtime.proactive = AsyncMock(return_value=False)
        emotion = {"mode": "calm", "activity_preference": "routine"}
        for minutes in (0, 1, 16, 32):
            await runtime.contact(profile, now + timedelta(minutes=minutes), emotion)
        runtime.proactive.assert_not_awaited()
        host.weather.get.assert_not_awaited()
        self.assertEqual(host.store.save.call_count, 1)
        self.assertNotIn("proactive_audit", profile)
        self.assertEqual({x["retry_at"] for x in profile["proactive_waits"].values()}, {opening.timestamp()})
        await runtime.contact(profile, opening, emotion)
        self.assertEqual(runtime.proactive.await_count, 2)
        host.weather.get.assert_awaited_once()
        self.assertEqual(profile["proactive_waits"], {})

    async def test_failed_draft_gets_one_audit_and_retries_after_cooldown(self):
        at = datetime(2026, 12, 8, 12, tzinfo=BEIJING)
        profile = {"emotion": {"last_inbound": (at - timedelta(hours=4)).timestamp()},
                   "activities": [{"ended_at": at.isoformat(), "source": "music", "id": "a",
                                   "title": "听了一首新歌", "shareable": True}]}
        host = SimpleNamespace(config={"proactive": {"enabled": True}}, lock=asyncio.Lock(), plan=[],
                               generation=1, store=SimpleNamespace(save=Mock()), read_recent=AsyncMock(return_value=("cid", [])),
                               generate_json=AsyncMock(side_effect=TimeoutError))
        runtime = Runtime(host)
        emotion = {"mood": "平常", "activity_preference": "routine"}
        with patch("astrbot_plugin_electronic_heart.runtime.datetime") as clock:
            for minutes in (0, 1, 16, 29):
                clock.now.return_value = at + timedelta(minutes=minutes)
                await runtime.proactive(profile, clock.now.return_value, emotion)
            self.assertEqual(host.generate_json.await_count, 1)
            self.assertEqual([row["status"] for row in profile["proactive_audit"]], ["candidate", "blocked"])
            clock.now.return_value = at + timedelta(minutes=30)
            await runtime.proactive(profile, clock.now.return_value, emotion)
        self.assertEqual(host.generate_json.await_count, 2)
