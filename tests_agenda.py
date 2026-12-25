from datetime import datetime, timedelta
from unittest import IsolatedAsyncioTestCase

from .agenda import advance_simulation, coordination, occurrences, reconcile, snapshot_day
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

    def test_generated_scene_settles_once_without_creating_actual_evidence(self):
        day = self.now.date().isoformat()
        slot = {**self.slot, "id": "generated-1", "date": day}
        profile = {"generated_plan": {"slots": [slot]}}
        start = self.now.replace(hour=18, minute=5)
        end = self.now.replace(hour=18, minute=30)
        self.assertTrue(advance_simulation(profile, slot, start))
        receipts = profile["agenda_simulation"]
        rows, _ = reconcile([slot], [], start, simulation=receipts)
        self.assertEqual(rows[0]["status"], "simulating")
        self.assertTrue(advance_simulation(profile, None, end + timedelta(minutes=3)))
        self.assertFalse(advance_simulation(profile, None, self.now))
        rows, _ = reconcile([slot], [], self.now, simulation=profile["agenda_simulation"])
        self.assertEqual(rows[0]["status"], "simulated")
        self.assertEqual(rows[0]["simulation"], {"day": day, "started_at": start.timestamp(), "ended_at": end.timestamp()})
        self.assertEqual(rows[0]["evidence"], [])
        self.assertNotIn("activities", profile)
        rows, _ = reconcile([slot], [self.proof(ref=rows[0]["ref"])], self.now,
                            simulation=profile["agenda_simulation"])
        self.assertEqual(rows[0]["status"], "completed")

    def test_missed_manual_and_replaced_scenes_do_not_get_simulated_completion(self):
        slot = {**self.slot, "id": "generated-1", "date": self.now.date().isoformat()}
        replacement = {**slot, "title": "另一项安排"}
        profile = {"generated_plan": {"slots": [slot]}}
        self.assertFalse(advance_simulation(profile, slot, self.now))
        start = self.now.replace(hour=18, minute=5)
        self.assertFalse(advance_simulation(profile, self.slot, start))
        self.assertTrue(advance_simulation(profile, slot, start))
        profile["generated_plan"]["slots"] = [replacement]
        self.assertTrue(advance_simulation(profile, None, self.now))
        rows, _ = reconcile([slot, replacement], [], self.now, simulation=profile["agenda_simulation"])
        self.assertEqual([row["status"] for row in rows], ["unconfirmed", "unconfirmed"])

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
