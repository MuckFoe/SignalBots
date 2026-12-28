"""Tests for reminders.py (task 21): FR13, FR17, FR18, FR20."""
from __future__ import annotations

import os
import tempfile
import unittest
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import reminders
from plan_parse import Shift
from storage import Storage

TZ = ZoneInfo("Europe/Berlin")
FRI = 9   # 2027-07-09 is a Friday
SAT = 10  # 2027-07-10 is a Saturday
SETUP = datetime(2027, 7, 1, 12, 0, tzinfo=TZ)
EVENING_AND_HALF_HOUR = [{"kind": "clock", "day": "before", "time": "20:00"},
                         {"kind": "before", "minutes": 30}]


def at(day, h, m=0):
    return datetime(2027, 7, day, h, m, tzinfo=TZ)


def tor(names=("Ben", "Clara")):
    return Shift("s1", "Tor", at(SAT, 14), at(SAT, 16), "Plan", 0,
                 tuple((n, f"'Plan'!E{i + 2}") for i, n in enumerate(names)))


def outbox(storage):
    rows = storage._all("SELECT target, text FROM outbox ORDER BY id")
    return [(r["target"], r["text"]) for r in rows]


def add_chat(storage, chat_id, name=None, language="de", schedule=None, accepted=True):
    target = chat_id[3:]
    storage.create_chat(chat_id, target, SETUP)
    if accepted:
        storage.accept_chat(chat_id)
    storage.set_language(chat_id, language)
    if name:
        storage.claim_name(chat_id, name)
    if schedule is not None:
        storage.set_schedule(chat_id, schedule)
    return target


class ReminderTest(unittest.TestCase):
    def setUp(self):
        self.db = Storage(":memory:")
        self.db.replace_shifts([tor()])

    def run_loop(self, start, end, step=timedelta(seconds=30), db=None):
        db = db or self.db
        total = 0
        t = start
        while t <= end:
            total += reminders.run_once(db, t)
            t += step
        return total

    # FR17
    def test_default_sixty_minutes_before(self):
        ben = add_chat(self.db, "dm:+49ben", "Ben")
        self.assertEqual(reminders.run_once(self.db, at(SAT, 12, 59)), 0)
        self.assertEqual(reminders.run_once(self.db, at(SAT, 13, 0)), 1)
        [(target, text)] = outbox(self.db)
        self.assertEqual(target, ben)
        self.assertIn("Tor", text)
        self.assertIn("14:00", text)
        self.assertIn("Clara", text)

    # FR18
    def test_schedule_two_reminders_naming_chore_time_partner(self):
        add_chat(self.db, "dm:+49ben", "Ben", schedule=EVENING_AND_HALF_HOUR)
        sent = self.run_loop(at(FRI, 19, 0), at(SAT, 15, 0))
        self.assertEqual(sent, 2)
        texts = [text for _, text in outbox(self.db)]
        self.assertEqual(len(texts), 2)
        for text in texts:
            self.assertIn("Tor", text)
            self.assertIn("14:00", text)
            self.assertIn("Clara", text)
            self.assertNotIn("Schicht von", text)
        # sent at the right moments
        rows = self.db._all("SELECT created_at FROM outbox ORDER BY id")
        self.assertEqual([datetime.fromisoformat(r[0]) for r in rows],
                         [at(FRI, 20), at(SAT, 13, 30)])

    def test_new_loop_on_same_database_does_not_repeat(self):
        path = os.path.join(tempfile.mkdtemp(), "m.db")
        db = Storage(path)
        db.replace_shifts([tor()])
        add_chat(db, "dm:+49ben", "Ben", schedule=EVENING_AND_HALF_HOUR)
        self.assertEqual(self.run_loop(at(FRI, 19), at(SAT, 13, 35), db=db), 2)
        db.close()
        db2 = Storage(path)
        self.assertEqual(self.run_loop(at(SAT, 13, 35), at(SAT, 13, 59), db=db2), 0)
        self.assertEqual(len(outbox(db2)), 2)
        db2.close()

    def test_loop_down_then_both_catch_up_once(self):
        add_chat(self.db, "dm:+49ben", "Ben", schedule=EVENING_AND_HALF_HOUR)
        self.assertEqual(reminders.run_once(self.db, at(FRI, 19)), 0)
        self.assertEqual(reminders.run_once(self.db, at(SAT, 13, 45)), 2)
        self.assertEqual(self.run_loop(at(SAT, 13, 45, ), at(SAT, 14, 30)), 0)
        self.assertEqual(len(outbox(self.db)), 2)

    def test_back_only_after_start_sends_nothing(self):
        add_chat(self.db, "dm:+49ben", "Ben", schedule=EVENING_AND_HALF_HOUR)
        self.assertEqual(reminders.run_once(self.db, at(FRI, 19)), 0)
        self.assertEqual(reminders.run_once(self.db, at(SAT, 14, 5)), 0)
        self.assertEqual(outbox(self.db), [])

    def test_moved_shift_gets_new_reminders(self):
        add_chat(self.db, "dm:+49ben", "Ben")
        self.assertEqual(reminders.run_once(self.db, at(SAT, 13, 10)), 1)
        moved = Shift("s1", "Tor", at(SAT, 15), at(SAT, 17), "Plan", 0, tor().names)
        self.db.replace_shifts([moved])
        self.assertEqual(reminders.run_once(self.db, at(SAT, 14, 0)), 1)

    # FR13
    def test_follower_gets_reminder_saying_whose_shift(self):
        ben = add_chat(self.db, "dm:+49ben", "Ben")
        anna = add_chat(self.db, "dm:+49anna", "Anna")
        self.db.add_follow("dm:+49anna", "Ben")
        self.assertEqual(reminders.run_once(self.db, at(SAT, 13, 0)), 2)
        by_target = dict(outbox(self.db))
        self.assertEqual(set(by_target), {ben, anna})
        self.assertNotIn("Ben", by_target[ben].replace("Erinnerung", ""))
        self.assertIn("Schicht von Ben", by_target[anna])
        self.assertIn("Clara", by_target[anna])

    def test_follower_uses_own_schedule_and_language(self):
        add_chat(self.db, "dm:+49ben", "Ben")
        anna = add_chat(self.db, "dm:+49anna", "Anna", language="en",
                        schedule=[{"kind": "before", "minutes": 30}])
        self.db.add_follow("dm:+49anna", "Ben")
        self.assertEqual(reminders.run_once(self.db, at(SAT, 13, 0)), 1)  # Ben only
        self.assertEqual(reminders.run_once(self.db, at(SAT, 13, 30)), 1)  # Anna
        target, text = outbox(self.db)[-1]
        self.assertEqual(target, anna)
        self.assertIn("Ben's shift", text)
        self.assertIn("Sat", text)

    def test_unclaimed_name_followed_by_a_chat(self):
        self.db.replace_shifts([tor(("Opa", "Clara"))])
        anna = add_chat(self.db, "dm:+49anna", "Anna")
        self.db.add_follow("dm:+49anna", "Opa")
        self.assertEqual(reminders.run_once(self.db, at(SAT, 13)), 1)
        [(target, text)] = outbox(self.db)
        self.assertEqual(target, anna)
        self.assertIn("Opa", text)

    def test_not_accepted_chat_gets_nothing(self):
        add_chat(self.db, "dm:+49ben", "Ben", accepted=False)
        self.assertEqual(reminders.run_once(self.db, at(SAT, 13)), 0)

    def test_alone_on_shift(self):
        self.db.replace_shifts([tor(("Ben",))])
        add_chat(self.db, "dm:+49ben", "Ben")
        reminders.run_once(self.db, at(SAT, 13))
        self.assertIn("allein", outbox(self.db)[0][1])

    # FR20
    def test_paused_gets_none_then_next_due_after_resume(self):
        add_chat(self.db, "dm:+49ben", "Ben", schedule=EVENING_AND_HALF_HOUR)
        self.db.set_paused("dm:+49ben", True)
        self.assertEqual(self.run_loop(at(FRI, 19, 55), at(FRI, 20, 5)), 0)
        self.assertEqual(reminders.run_once(self.db, at(SAT, 13, 30)), 0)
        self.assertEqual(outbox(self.db), [])
        self.db.set_paused("dm:+49ben", False)
        self.db.replace_shifts([tor(), Shift("s2", "Bar", at(SAT, 18), at(SAT, 20), "Plan", 1,
                                             (("Ben", "'Plan'!E9"),))])
        sent_after = self.run_loop(at(SAT, 17, 25), at(SAT, 17, 35))
        texts = [text for _, text in outbox(self.db)]
        self.assertTrue(any("Bar" in x and "18:00" in x for x in texts))
        self.assertGreaterEqual(sent_after, 1)


if __name__ == "__main__":
    unittest.main()
