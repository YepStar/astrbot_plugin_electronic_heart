"""Regression checks for unanswered contacts and operational metrics."""
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest import TestCase

from .emotion import BEIJING
from .operation_stats import audit, count_usage, statistics, unanswered
from .runtime import selection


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
