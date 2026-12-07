from datetime import datetime, timedelta
from unittest import TestCase

from .candidates import propose
from .creative_link import refresh_creative
from .emotion import BEIJING
from .runtime import selection


class CreativeLinkTests(TestCase):
    def test_probability_is_once_per_fragment_and_offer_obeys_proactive(self):
        now = datetime(2026, 12, 7, 18, tzinfo=BEIJING)
        profile = {"emotion": {"last_inbound": (now - timedelta(hours=3)).timestamp()}}
        rows = [{"id": key, "title": "云", "excerpt": "原文片段", "at": now.timestamp()} for key in ("a", "b")]
        decisions = iter((.05, .55))
        self.assertTrue(refresh_creative(profile, now, .10, rows, draw=lambda: next(decisions)))
        self.assertFalse(refresh_creative(profile, now, .10, rows, draw=lambda: self.fail("rerolled")))
        self.assertEqual([item["id"] for item in propose(profile, now, {})], ["a"])
        self.assertIsNone(selection(profile, now, {"enabled": False})[0])
        self.assertEqual(selection(profile, now, {"enabled": True})[0]["excerpt"], "原文片段")
        self.assertTrue(refresh_creative(profile, now, 0, rows))
        self.assertFalse(propose(profile, now, {}))
