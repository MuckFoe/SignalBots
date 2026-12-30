"""Spec 014 FR2-FR4, FR6, NFR Per chat/Durable: requirement store."""
import os
import shutil
import sqlite3
import tempfile
import unittest

import requirement_store as rs
import trip_store
from requirement_parse import Condition
from storage import Storage

A, B = "chatA", "chatB"

BEDROOMS_5 = Condition(kind="number", subject="bedrooms", op=">=", number=5.0)
BEDROOMS_4 = Condition(kind="number", subject="bedrooms", op=">=", number=4.0)
SAUNA = Condition(kind="yes_no", subject="amenity:sauna", wanted=True)
LAKE = Condition(kind="text", subject="text", text="lake view")
DRIVE = Condition(kind="number", subject="drive_time", op="<", number=360.0, unit="h")


def _listing(conn, scope, label="Haus 1"):
    cur = conn.execute(
        "INSERT INTO listings (scope_id, label, url, adapter_id, check_in, check_out) "
        "VALUES (?, ?, 'http://x', 'a', '2027-01-01', '2027-01-08')",
        (scope, label),
    )
    conn.commit()
    return cur.lastrowid


class RequirementStoreTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "t.db")
        Storage(self.path)
        self.conn = sqlite3.connect(self.path)
        self.conn.row_factory = sqlite3.Row
        trip_store.ensure_schema(self.conn)
        rs.ensure_schema(self.conn)
        rs.ensure_schema(self.conn)  # idempotent
        self.ski = trip_store.create_trip(self.conn, A, "Skiing")
        self.summer = trip_store.create_trip(self.conn, A, "Summer")

    def tearDown(self):
        self.conn.close()
        shutil.rmtree(self.dir, ignore_errors=True)

    def count(self, table):
        return self.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]

    # FR2: stored as written, read back with its condition
    def test_put_and_of_trip(self):
        new, replaced = rs.put(self.conn, A, self.ski.id, "Bedrooms", BEDROOMS_5)
        self.assertIsNone(replaced)
        self.assertIsInstance(new, rs.Requirement)
        self.assertEqual((new.trip_id, new.name, new.cond), (self.ski.id, "Bedrooms", BEDROOMS_5))
        rs.put(self.conn, A, self.ski.id, "Sauna", SAUNA)
        rs.put(self.conn, A, self.ski.id, "lake view", LAKE)
        rs.put(self.conn, A, self.ski.id, "drive", DRIVE)
        got = rs.of_trip(self.conn, A, self.ski.id)
        self.assertEqual([r.name for r in got], ["Bedrooms", "Sauna", "lake view", "drive"])
        self.assertEqual([r.cond for r in got], [BEDROOMS_5, SAUNA, LAKE, DRIVE])
        self.assertEqual(got[0].id, new.id)

    # FR3
    def test_same_name_replaces(self):
        old, _ = rs.put(self.conn, A, self.ski.id, "bedrooms", BEDROOMS_5)
        new, replaced = rs.put(self.conn, A, self.ski.id, "Bedrooms ", BEDROOMS_4)
        self.assertEqual(replaced, old)
        self.assertEqual(new.cond, BEDROOMS_4)
        got = rs.of_trip(self.conn, A, self.ski.id)
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0].cond, BEDROOMS_4)

    # FR4
    def test_remove(self):
        rs.put(self.conn, A, self.ski.id, "sauna", SAUNA)
        rs.put(self.conn, A, self.ski.id, "bedrooms", BEDROOMS_5)
        self.assertTrue(rs.remove(self.conn, A, self.ski.id, "Sauna"))
        self.assertEqual([r.name for r in rs.of_trip(self.conn, A, self.ski.id)], ["bedrooms"])
        before = rs.of_trip(self.conn, A, self.ski.id)
        self.assertFalse(rs.remove(self.conn, A, self.ski.id, "pool"))
        self.assertEqual(rs.of_trip(self.conn, A, self.ski.id), before)

    # FR4: a removal matches the name, or else the one requirement on that subject
    def test_remove_by_subject(self):
        lid = _listing(self.conn, A)
        stairs, _ = rs.put(self.conn, A, self.ski.id, "no stairs",
                           Condition(kind="yes_no", subject="amenity:stairs", wanted=False))
        rs.put(self.conn, A, self.ski.id, "sauna", SAUNA)
        rs.save_results(self.conn, A, self.ski.id, lid, {f"req:{stairs.id}": ("met", None)}, "t")
        self.assertTrue(rs.remove(self.conn, A, self.ski.id, "stairs"))
        self.assertEqual([r.name for r in rs.of_trip(self.conn, A, self.ski.id)], ["sauna"])
        self.assertEqual(rs.get_results(self.conn, A, self.ski.id, lid), {})

    def test_remove_by_subject_german(self):
        rs.put(self.conn, A, self.ski.id, "pets allowed", Condition(kind="yes_no", subject="rule:pets", wanted=True))
        self.assertTrue(rs.remove(self.conn, A, self.ski.id, "Haustiere", "de"))
        self.assertEqual(rs.of_trip(self.conn, A, self.ski.id), [])
        rs.put(self.conn, A, self.ski.id, "pets allowed", Condition(kind="yes_no", subject="rule:pets", wanted=True))
        self.assertTrue(rs.remove(self.conn, A, self.ski.id, "ohne Haustiere", "de"))
        self.assertEqual(rs.of_trip(self.conn, A, self.ski.id), [])

    def test_remove_by_numeric_subject(self):
        rs.put(self.conn, A, self.ski.id, "min bedrooms", BEDROOMS_5)
        self.assertTrue(rs.remove(self.conn, A, self.ski.id, "Schlafzimmer", "de"))
        self.assertEqual(rs.of_trip(self.conn, A, self.ski.id), [])

    def test_remove_unknown_subject(self):
        rs.put(self.conn, A, self.ski.id, "sauna", SAUNA)
        before = rs.of_trip(self.conn, A, self.ski.id)
        self.assertFalse(rs.remove(self.conn, A, self.ski.id, "pool"))
        self.assertEqual(rs.of_trip(self.conn, A, self.ski.id), before)

    def test_remove_subject_ambiguous(self):
        rs.put(self.conn, A, self.ski.id, "bedrooms", BEDROOMS_5)
        rs.put(self.conn, A, self.ski.id, "max bedrooms",
               Condition(kind="number", subject="bedrooms", op="<=", number=8.0))
        before = rs.of_trip(self.conn, A, self.ski.id)
        self.assertFalse(rs.remove(self.conn, A, self.ski.id, "Schlafzimmer"))
        self.assertEqual(rs.of_trip(self.conn, A, self.ski.id), before)
        rs.put(self.conn, A, self.ski.id, "no stairs", Condition(kind="yes_no", subject="amenity:stairs", wanted=False))
        rs.put(self.conn, A, self.ski.id, "steps ok", Condition(kind="yes_no", subject="amenity:stairs", wanted=True))
        before = rs.of_trip(self.conn, A, self.ski.id)
        self.assertFalse(rs.remove(self.conn, A, self.ski.id, "stairs"))
        self.assertEqual(rs.of_trip(self.conn, A, self.ski.id), before)

    def test_free_text_matches_only_by_name(self):
        rs.put(self.conn, A, self.ski.id, "lake view", LAKE)
        self.assertFalse(rs.remove(self.conn, A, self.ski.id, "quiet street"))
        self.assertEqual(len(rs.of_trip(self.conn, A, self.ski.id)), 1)
        self.assertTrue(rs.remove(self.conn, A, self.ski.id, "Lake View"))

    # FR6
    def test_effective_guests_first_and_follows_count(self):
        rs.put(self.conn, A, self.ski.id, "sauna", SAUNA)
        self.assertEqual([r.name for r in rs.effective(self.conn, A, self.ski)], ["sauna"])
        trip_store.update_trip(self.conn, A, self.ski.id, guests=10)
        eff = rs.effective(self.conn, A, self.ski)
        self.assertEqual(len(eff), 2)
        self.assertEqual(eff[0].cond, Condition(kind="number", subject="guests", op=">=", number=10.0))
        self.assertEqual(eff[1].name, "sauna")
        trip_store.update_trip(self.conn, A, self.ski.id, guests=8)
        self.assertEqual(rs.effective(self.conn, A, self.ski)[0].cond.number, 8.0)
        self.assertEqual(self.count("trip_requirement"), 1)  # never a row

    def test_guests_cannot_be_removed(self):
        trip_store.update_trip(self.conn, A, self.ski.id, guests=10)
        self.assertFalse(rs.remove(self.conn, A, self.ski.id, "guests"))
        self.assertEqual(rs.effective(self.conn, A, self.ski)[0].cond.subject, "guests")

    # NFR Per chat
    def test_per_trip_and_per_scope(self):
        rs.put(self.conn, A, self.ski.id, "sauna", SAUNA)
        self.assertEqual(rs.of_trip(self.conn, A, self.summer.id), [])
        self.assertEqual(rs.of_trip(self.conn, B, self.ski.id), [])
        self.assertFalse(rs.remove(self.conn, B, self.ski.id, "sauna"))
        self.assertEqual(len(rs.of_trip(self.conn, A, self.ski.id)), 1)
        other = trip_store.create_trip(self.conn, B, "Skiing")
        rs.put(self.conn, B, other.id, "sauna", Condition(kind="yes_no", subject="amenity:sauna", wanted=False))
        self.assertTrue(rs.of_trip(self.conn, A, self.ski.id)[0].cond.wanted)

    # Results
    def test_results_save_and_get(self):
        lid = _listing(self.conn, A)
        req, _ = rs.put(self.conn, A, self.ski.id, "sauna", SAUNA)
        self.assertEqual(rs.get_results(self.conn, A, self.ski.id, lid), {})
        res = {f"req:{req.id}": ("met", "yes"), "guests": ("not_met", "8")}
        rs.save_results(self.conn, A, self.ski.id, lid, res, "2026-12-29T03:00")
        self.assertEqual(rs.get_results(self.conn, A, self.ski.id, lid), res)
        rs.save_results(self.conn, A, self.ski.id, lid, {"guests": ("met", "10")}, "2026-12-30T03:00")
        got = rs.get_results(self.conn, A, self.ski.id, lid)
        self.assertEqual(got["guests"], ("met", "10"))
        self.assertEqual(rs.get_results(self.conn, B, self.ski.id, lid), {})
        self.assertEqual(rs.get_results(self.conn, A, self.summer.id, lid), {})

    # NFR Per chat: cascade
    def test_cascade_on_trip_and_listing_delete(self):
        lid = _listing(self.conn, A)
        req, _ = rs.put(self.conn, A, self.ski.id, "sauna", SAUNA)
        rs.save_results(self.conn, A, self.ski.id, lid, {f"req:{req.id}": ("met", None)}, "t")
        self.conn.execute("DELETE FROM listings WHERE id = ?", (lid,))
        self.conn.commit()
        self.assertEqual(self.count("trip_requirement_result"), 0)
        lid = _listing(self.conn, A)
        rs.save_results(self.conn, A, self.ski.id, lid, {f"req:{req.id}": ("met", None)}, "t")
        self.conn.execute("DELETE FROM trips WHERE id = ?", (self.ski.id,))
        self.conn.commit()
        self.assertEqual(self.count("trip_requirement"), 0)
        self.assertEqual(self.count("trip_requirement_result"), 0)


if __name__ == "__main__":
    unittest.main()
