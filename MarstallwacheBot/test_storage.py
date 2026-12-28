"""Tests for storage.py (task 16): Reliability NFR, FR3, FR9-FR14, FR18, FR26, FR33."""
from __future__ import annotations

import os
import sqlite3
import tempfile
import threading
import unittest
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from plan_parse import Shift
from storage import Storage

TZ = ZoneInfo("Europe/Berlin")
NOW = datetime(2027, 7, 1, 12, 0, tzinfo=TZ)


def shift(sid, chore, day, start_h, end_h, names, tab="Plan", position=0):
    start = datetime(2027, 7, day, start_h, 0, tzinfo=TZ)
    end = datetime(2027, 7, day, end_h, 0, tzinfo=TZ)
    return Shift(sid, chore, start, end, tab, position,
                 tuple((n, f"'{tab}'!E{position + 2}") for n in names))


SHIFTS = [
    shift("s1", "Tor", 10, 14, 16, ["Anna Müller", "Ben"], position=0),
    shift("s2", "Bar", 10, 16, 18, ["Ben"], position=1),
    shift("s3", "Tor", 11, 10, 12, ["Opa"], position=2),
]


class StorageTestBase(unittest.TestCase):
    def setUp(self):
        self.db = Storage(":memory:")

    def tearDown(self):
        self.db.close()


class SchemaTest(StorageTestBase):
    def test_tables_indexes_and_foreign_keys(self):
        names = {r[0] for r in self.db._conn.execute(
            "SELECT name FROM sqlite_master WHERE type IN ('table','index')")}
        for t in ("meta", "shifts", "shift_assignments", "chats", "follows", "dialogue",
                  "swaps", "reminders_sent", "outbox", "shifts_start", "assignments_name"):
            self.assertIn(t, names)
        self.assertEqual(self.db._conn.execute("PRAGMA foreign_keys").fetchone()[0], 1)


class MetaTest(StorageTestBase):
    def test_get_set(self):
        self.assertIsNone(self.db.get_meta("layout_fingerprint"))
        self.assertEqual(self.db.get_meta("x", "d"), "d")
        self.db.set_meta("layout_fingerprint", "abc")
        self.db.set_meta("layout_fingerprint", "def")
        self.assertEqual(self.db.get_meta("layout_fingerprint"), "def")
        self.db.delete_meta("layout_fingerprint")
        self.assertIsNone(self.db.get_meta("layout_fingerprint"))


class ShiftsTest(StorageTestBase):
    def test_replace_and_read_back(self):
        self.db.replace_shifts(SHIFTS)
        self.assertEqual(self.db.all_shifts(), SHIFTS)
        self.assertEqual(self.db.shift_by_id("s2"), SHIFTS[1])
        self.assertIsNone(self.db.shift_by_id("nope"))
        self.assertEqual(self.db.shifts_for_name("Ben"), SHIFTS[:2])
        self.assertEqual(self.db.shifts_on(date(2027, 7, 11)), [SHIFTS[2]])
        self.assertEqual(self.db.festival_days(), [date(2027, 7, 10), date(2027, 7, 11)])
        self.assertEqual(self.db.festival_end(), SHIFTS[2].end)
        self.assertEqual(self.db.plan_names(), ["Anna Müller", "Ben", "Opa"])
        self.assertTrue(self.db.all_shifts()[0].start.utcoffset() is not None)

    def test_replace_drops_old(self):
        self.db.replace_shifts(SHIFTS)
        self.db.replace_shifts(SHIFTS[2:])
        self.assertEqual(self.db.all_shifts(), SHIFTS[2:])
        self.assertEqual(self.db.shifts_for_name("Ben"), [])

    def test_empty(self):
        self.assertEqual(self.db.festival_days(), [])
        self.assertIsNone(self.db.festival_end())

    def test_failed_replace_keeps_old_shifts(self):
        self.db.replace_shifts(SHIFTS)
        broken = [SHIFTS[0], SHIFTS[0]]          # duplicate id -> IntegrityError mid-way
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.replace_shifts(broken)
        self.assertEqual(self.db.all_shifts(), SHIFTS)

    def test_update_assignment_name(self):
        self.db.replace_shifts(SHIFTS)
        self.assertTrue(self.db.update_assignment_name("s2", "Ben", "Anna Müller"))
        self.assertEqual(self.db.shift_by_id("s2").names[0][0], "Anna Müller")
        self.assertFalse(self.db.update_assignment_name("s2", "Ben", "X"))


class ChatsTest(StorageTestBase):
    def test_create_accept_language_schedule_paused(self):
        self.assertTrue(self.db.create_chat("dm:+491", "+491", NOW))
        self.assertFalse(self.db.create_chat("dm:+491", "+491", NOW))
        chat = self.db.get_chat("dm:+491")
        self.assertEqual((chat["target"], chat["accepted"], chat["language"], chat["schedule"],
                          chat["paused"], chat["plan_name"]),
                         ("+491", False, "de", None, False, None))
        self.db.accept_chat("dm:+491")
        self.db.set_language("dm:+491", "en")
        self.db.set_schedule("dm:+491", [{"kind": "before", "minutes": 30}])
        self.db.set_paused("dm:+491", True)
        chat = self.db.get_chat("dm:+491")
        self.assertTrue(chat["accepted"])
        self.assertEqual(chat["language"], "en")
        self.assertEqual(chat["schedule"], [{"kind": "before", "minutes": 30}])
        self.assertTrue(chat["paused"])
        self.db.set_schedule("dm:+491", None)
        self.assertIsNone(self.db.get_chat("dm:+491")["schedule"])
        self.db.unaccept_chat("dm:+491")
        self.assertFalse(self.db.get_chat("dm:+491")["accepted"])
        self.assertIsNone(self.db.get_chat("dm:nobody"))
        self.assertEqual([c["chat_id"] for c in self.db.list_chats()], ["dm:+491"])

    def test_fr10_claimed_name_stays_with_first_chat(self):
        self.db.create_chat("dm:A", "A", NOW)
        self.db.create_chat("dm:B", "B", NOW)
        self.assertTrue(self.db.claim_name("dm:A", "Ben"))
        self.assertFalse(self.db.claim_name("dm:B", "Ben"))
        self.assertEqual(self.db.get_chat("dm:A")["plan_name"], "Ben")
        self.assertIsNone(self.db.get_chat("dm:B")["plan_name"])
        self.assertEqual(self.db.claimant("Ben"), "dm:A")
        self.assertIsNone(self.db.claimant("Opa"))

    def test_claim_follows_own_name_release_drops_it(self):
        self.db.create_chat("dm:A", "A", NOW)
        self.db.claim_name("dm:A", "Ben")
        self.assertEqual(self.db.follows("dm:A"), ["Ben"])
        self.db.release_name("dm:A")
        self.assertIsNone(self.db.get_chat("dm:A")["plan_name"])
        self.assertEqual(self.db.follows("dm:A"), [])
        self.db.create_chat("dm:B", "B", NOW)
        self.assertTrue(self.db.claim_name("dm:B", "Ben"))

    def test_delete_chat_cascades(self):
        self.db.create_chat("dm:A", "A", NOW)
        self.db.claim_name("dm:A", "Ben")
        self.db.add_follow("dm:A", "Opa")
        self.db.set_dialogue("dm:A", "confirm_leave", {}, NOW)
        self.db.delete_chat("dm:A")
        self.assertIsNone(self.db.get_chat("dm:A"))
        self.assertEqual(self.db.followers("Opa"), [])
        self.assertIsNone(self.db.get_dialogue("dm:A"))


class FollowsTest(StorageTestBase):
    def test_add_remove_list(self):
        self.db.create_chat("dm:A", "A", NOW)
        self.db.create_chat("dm:B", "B", NOW)
        self.assertTrue(self.db.add_follow("dm:A", "Opa"))
        self.assertFalse(self.db.add_follow("dm:A", "Opa"))
        self.db.add_follow("dm:A", "Ben")
        self.db.add_follow("dm:B", "Opa")
        self.assertEqual(self.db.follows("dm:A"), ["Ben", "Opa"])
        self.assertEqual(self.db.followers("Opa"), ["dm:A", "dm:B"])
        self.assertTrue(self.db.remove_follow("dm:A", "Opa"))
        self.assertFalse(self.db.remove_follow("dm:A", "Opa"))
        self.assertEqual(self.db.followers("Opa"), ["dm:B"])

    def test_follow_needs_chat(self):
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.add_follow("dm:ghost", "Opa")


class DialogueTest(StorageTestBase):
    def test_get_set_clear(self):
        self.db.create_chat("dm:A", "A", NOW)
        self.assertIsNone(self.db.get_dialogue("dm:A"))
        self.db.set_dialogue("dm:A", "confirm_name", {"name": "Ben"}, NOW)
        self.db.set_dialogue("dm:A", "choose_name", {"names": ["Ben", "Bea"]}, NOW)
        d = self.db.get_dialogue("dm:A")
        self.assertEqual((d["kind"], d["payload"], d["created_at"]),
                         ("choose_name", {"names": ["Ben", "Bea"]}, NOW))
        self.db.clear_dialogue("dm:A")
        self.assertIsNone(self.db.get_dialogue("dm:A"))


class SwapsTest(StorageTestBase):
    def _swap(self, deadline=NOW + timedelta(hours=1)):
        return self.db.insert_swap("dm:A", "Anna Müller", "s1", "Ben", None,
                                   {"from": {"chore": "Tor"}}, deadline, NOW)

    def test_insert_get_pending(self):
        sid = self._swap()
        s = self.db.get_swap(sid)
        self.assertEqual((s["status"], s["to_shift"], s["snapshot"], s["deadline"]),
                         ("pending", None, {"from": {"chore": "Tor"}}, NOW + timedelta(hours=1)))
        self.assertEqual([x["id"] for x in self.db.pending_swaps_for("Ben")], [sid])
        self.assertEqual(self.db.pending_swaps_for("Anna Müller"), [])
        self.assertEqual([x["id"] for x in self.db.pending_swaps_by("dm:A")], [sid])

    def test_only_one_set_status_wins(self):
        sid = self._swap()
        self.assertTrue(self.db.set_swap_status(sid, "accepted", answered_by="dm:B"))
        self.assertFalse(self.db.set_swap_status(sid, "declined", answered_by="dm:C"))
        s = self.db.get_swap(sid)
        self.assertEqual((s["status"], s["answered_by"]), ("accepted", "dm:B"))
        self.assertEqual(self.db.pending_swaps_for("Ben"), [])

    def test_only_one_set_status_wins_across_threads(self):
        sid = self._swap()
        results = []
        barrier = threading.Barrier(8)

        def go(i):
            barrier.wait()
            results.append(self.db.set_swap_status(sid, "accepted", answered_by=f"dm:{i}"))

        threads = [threading.Thread(target=go, args=(i,)) for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(results.count(True), 1)

    def test_expire_past_deadline(self):
        old = self._swap(deadline=NOW - timedelta(minutes=1))
        fresh = self._swap(deadline=NOW + timedelta(minutes=1))
        expired = self.db.expire_swaps(NOW)
        self.assertEqual([s["id"] for s in expired], [old])
        self.assertEqual(self.db.get_swap(old)["status"], "expired")
        self.assertEqual(self.db.get_swap(fresh)["status"], "pending")
        self.assertEqual(self.db.expire_swaps(NOW), [])


class RemindersSentTest(StorageTestBase):
    def test_mark_once(self):
        rule = {"kind": "before", "minutes": 30}
        self.assertTrue(self.db.mark_reminder_sent("dm:A", "Ben", "Tor|a|b", rule, NOW))
        self.assertFalse(self.db.mark_reminder_sent("dm:A", "Ben", "Tor|a|b",
                                                    {"minutes": 30, "kind": "before"}, NOW))
        self.assertTrue(self.db.mark_reminder_sent("dm:A", "Ben", "Tor|a|c", rule, NOW))


class OutboxTest(StorageTestBase):
    def test_enqueue_next_sent_failed(self):
        self.assertIsNone(self.db.next_outbox())
        a = self.db.enqueue("+491", "hallo", NOW)
        b = self.db.enqueue("+492", "hi", NOW)
        self.assertEqual(self.db.next_outbox()["id"], a)
        self.db.mark_outbox_sent(a)
        nxt = self.db.next_outbox()
        self.assertEqual((nxt["id"], nxt["target"], nxt["text"], nxt["attempts"]), (b, "+492", "hi", 0))
        self.assertEqual(self.db.mark_outbox_failed(b), 1)
        self.assertEqual(self.db.next_outbox()["attempts"], 1)       # still pending
        self.assertEqual(self.db.mark_outbox_failed(b, final=True), 2)
        self.assertIsNone(self.db.next_outbox())
        self.assertEqual(self.db.outbox_row(b)["status"], "failed")
        self.assertEqual(self.db.outbox_row(a)["status"], "sent")


class PurgeTest(StorageTestBase):
    def test_purge_all_keeps_only_named_meta(self):
        self.db.replace_shifts(SHIFTS)
        self.db.create_chat("dm:A", "A", NOW)
        self.db.claim_name("dm:A", "Ben")
        self.db.set_dialogue("dm:A", "confirm_leave", {}, NOW)
        self.db.insert_swap("dm:A", "Ben", "s1", "Opa", None, {}, NOW, NOW)
        self.db.mark_reminder_sent("dm:A", "Ben", "k", {"kind": "before", "minutes": 1}, NOW)
        self.db.enqueue("A", "x", NOW)
        self.db.set_meta("purged_for", "2027")
        self.db.set_meta("layout_fingerprint", "f")
        self.db.purge_all(keep_meta=("purged_for",))
        for t in ("shifts", "shift_assignments", "chats", "follows", "dialogue",
                  "swaps", "reminders_sent", "outbox"):
            self.assertEqual(self.db._conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0], 0, t)
        self.assertEqual(self.db.get_meta("purged_for"), "2027")
        self.assertIsNone(self.db.get_meta("layout_fingerprint"))


    def test_b2_purged_data_is_not_left_in_the_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "m.db")
            db = Storage(path)
            db.replace_shifts(SHIFTS)
            for i in range(200):
                db.create_chat(f"dm:+49170555{i:04d}", f"+49170555{i:04d}", NOW)
                db.enqueue(f"+49170555{i:04d}", "Geheimtext Zuckerwatte " * 5, NOW)
            db.claim_name("dm:+491705550000", "Ben")
            db.purge_all()
            db.close()
            with open(path, "rb") as f:
                raw = f.read()
            for leaked in (b"+49170555", b"Zuckerwatte", b"Anna M"):
                self.assertFalse(leaked in raw, leaked)
            for extra in ("-journal", "-wal"):
                self.assertFalse(os.path.exists(path + extra), extra)


class RestartTest(unittest.TestCase):
    def test_reliability_nfr_file_db_survives_reopen(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "sub", "marstallwache.db")
            db = Storage(path)
            db.create_chat("dm:A", "A", NOW)
            db.accept_chat("dm:A")
            db.claim_name("dm:A", "Anna Müller")
            db.add_follow("dm:A", "Opa")
            db.set_schedule("dm:A", [{"kind": "clock", "day": "before", "time": "20:00"}])
            sid = db.insert_swap("dm:A", "Anna Müller", "s1", "Ben", None, {}, NOW, NOW)
            rule = {"kind": "before", "minutes": 60}
            self.assertTrue(db.mark_reminder_sent("dm:A", "Anna Müller", "k", rule, NOW))
            db.close()

            db = Storage(path)
            chat = db.get_chat("dm:A")
            self.assertTrue(chat["accepted"])
            self.assertEqual(chat["plan_name"], "Anna Müller")
            self.assertEqual(chat["schedule"], [{"kind": "clock", "day": "before", "time": "20:00"}])
            self.assertEqual(db.follows("dm:A"), ["Anna Müller", "Opa"])
            self.assertEqual(db.get_swap(sid)["status"], "pending")
            self.assertFalse(db.mark_reminder_sent("dm:A", "Anna Müller", "k", rule, NOW))
            db.close()


if __name__ == "__main__":
    unittest.main()
