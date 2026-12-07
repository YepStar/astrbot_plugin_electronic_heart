from datetime import datetime, timedelta
from unittest import IsolatedAsyncioTestCase

from .agenda import coordination, occurrences, reconcile, snapshot_day
from .delivery import render
from .emotion import BEIJING


class AgendaTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 7, 20, tzinfo=BEIJING)
        self.slot = {"id": "browse", "title": "在 B 站浏览内容", "kind": "browse", "fixed": False,
                     "date": "", "start": "18:00", "end": "18:30"}

    def proof(self, *, ref=None, outcome="completed", count=2):
        return {"source": "bilibili", "title": self.slot["title"], "kind": "browse",
                "agenda_ref": ref, "outcome": outcome, "observed_count": count,
                "started_at": self.now.replace(hour=18).isoformat(),
                "ended_at": self.now.replace(hour=18, minute=7).isoformat()}

    def test_evidence_matches_one_slot_and_does_not_reuse_recurring_date(self):
        days = list(occurrences([self.slot], self.now.date() - timedelta(days=1), self.now.date()))
        self.assertNotEqual(days[0]["ref"], days[1]["ref"])
        proof = self.proof(ref=days[1]["ref"])
        agenda, unmatched = reconcile([self.slot], [proof], self.now)
        self.assertFalse(unmatched)
        self.assertEqual([row["status"] for row in agenda], ["unconfirmed", "completed"])
        revised = {**self.slot, "title": "去浏览收藏"}
        agenda, unmatched = reconcile([revised], [proof], self.now)
        self.assertEqual(agenda[-1]["status"], "unconfirmed")
        self.assertEqual(unmatched, [proof])

    def test_empty_and_ambiguous_are_not_completion_evidence(self):
        empty = self.proof(outcome="empty", count=0)
        agenda, unmatched = reconcile([self.slot], [empty], self.now)
        self.assertEqual(agenda[-1]["status"], "unconfirmed")
        self.assertEqual(unmatched, [empty])
        duplicate = {**self.slot, "id": "also-browse"}
        agenda, unmatched = reconcile([self.slot, duplicate], [self.proof()], self.now)
        self.assertEqual(agenda[-1]["status"], "unconfirmed")
        self.assertEqual(len(unmatched), 1)

    def test_overnight_rest_is_exported_without_titles_and_can_archive(self):
        day = self.now.date()
        rest = {**self.slot, "id": "sleep", "kind": "rest", "fixed": True, "start": "22:00", "end": "07:00"}
        midnight = self.now.replace(hour=0)
        data = coordination([rest, self.slot], midnight.timestamp(), (midnight + timedelta(days=1)).timestamp())
        self.assertEqual(len(data["rest"]), 2)
        self.assertEqual(set(data["windows"][0]), {"start", "end", "ref"})
        profile = {}
        self.assertTrue(snapshot_day(profile, [rest], day))
        self.assertFalse(snapshot_day(profile, [rest], day))

    async def test_unresolved_recipient_cannot_leave_as_old_action(self):
        async def unavailable(_):
            raise TimeoutError()
        output = await render("「拉他坐下，把外套递给他」喝点水吧。", self.now,
                              lambda text: text, None, None, identify=unavailable)
        self.assertEqual(output, ["喝点水吧。"])

    async def test_malformed_recipient_response_cannot_leave_as_old_action(self):
        async def incomplete(_):
            return {"user_refs": [[0]]}
        output = await render("「拉他坐下，把外套递给他」喝点水吧。", self.now,
                              lambda text: text, None, None, identify=incomplete)
        self.assertEqual(output, ["喝点水吧。"])
