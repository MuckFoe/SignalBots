import os
import shutil
import sqlite3
import tempfile
import unittest
from datetime import date

import trip_store as ts
from storage import Storage


def _listing(conn, scope, label):
    cur = conn.execute(
        "INSERT INTO listings (scope_id, label, url, adapter_id, check_in, check_out) "
        "VALUES (?, ?, 'http://x', 'a', '2027-01-01', '2027-01-08')",
        (scope, label),
    )
    conn.commit()
    return cur.lastrowid


class TripStoreTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "t.db")
        Storage(self.path)
        self.conn = sqlite3.connect(self.path)
        self.conn.row_factory = sqlite3.Row
        ts.ensure_schema(self.conn)
        self.A, self.B = "chatA", "chatB"

    def tearDown(self):
        self.conn.close()
        shutil.rmtree(self.dir, ignore_errors=True)

    def count(self, table):
        return self.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]

    def test_fr1_create(self):
        t = ts.create_trip(self.conn, self.A, "Skifahren", date(2027, 2, 14), date(2027, 2, 21))
        self.assertIsInstance(t, ts.Trip)
        self.assertEqual((t.name, t.start_date, t.end_date), ("Skifahren", date(2027, 2, 14), date(2027, 2, 21)))
        self.assertIsNone(t.start_address)
        self.assertIsNone(t.guests)

    def test_dates_both_or_none(self):
        with self.assertRaises(ValueError):
            ts.create_trip(self.conn, self.A, "X", date(2027, 2, 14), None)
        self.assertEqual(self.count("trips"), 0)

    def test_fr2_name_taken(self):
        ts.create_trip(self.conn, self.A, "Skiing")
        self.assertIsInstance(ts.create_trip(self.conn, self.A, "skiing "), ts.NameTaken)
        self.assertIsInstance(ts.create_trip(self.conn, self.A, "Skiing"), ts.NameTaken)
        self.assertEqual(self.count("trips"), 1)
        # other chat may use the name
        self.assertIsInstance(ts.create_trip(self.conn, self.B, "Skiing"), ts.Trip)

    def test_fr3_update(self):
        t = ts.create_trip(self.conn, self.A, "Ski", date(2027, 2, 14), date(2027, 2, 21))
        self.conn.execute("UPDATE trips SET start_geo='1,2', ended_notified='2027-02-22' WHERE id=?", (t.id,))
        self.conn.commit()
        u = ts.update_trip(self.conn, self.A, t.id, address="Munich")
        self.assertEqual(u.start_address, "Munich")
        self.assertIsNone(u.start_geo)
        self.assertEqual(u.ended_notified, date(2027, 2, 22))
        u = ts.update_trip(self.conn, self.A, t.id, dates=(date(2027, 3, 1), date(2027, 3, 5)), guests=4)
        self.assertIsNone(u.ended_notified)
        self.assertEqual((u.start_date, u.guests), (date(2027, 3, 1), 4))
        ts.create_trip(self.conn, self.A, "Summer")
        self.assertIsInstance(ts.update_trip(self.conn, self.A, t.id, name="SUMMER"), ts.NameTaken)
        self.assertEqual(ts.update_trip(self.conn, self.A, t.id, name="Winter").name, "Winter")
        self.assertIsNone(ts.update_trip(self.conn, self.A, 9999, name="Z"))

    def test_fr4_delete_keeps_listings(self):
        summer = ts.create_trip(self.conn, self.A, "Summer")
        ski = ts.create_trip(self.conn, self.A, "Skiing")
        h2 = _listing(self.conn, self.A, "h2")
        h3 = _listing(self.conn, self.A, "h3")
        ts.add_to_trips(self.conn, self.A, h2, [summer.id])
        ts.add_to_trips(self.conn, self.A, h3, [ski.id, summer.id])
        self.assertEqual(ts.delete_trip(self.conn, self.A, summer.id), [h2])
        self.assertEqual(self.count("listings"), 2)
        self.assertEqual(ts.trips_of(self.conn, self.A, h2), [])
        self.assertEqual([t.name for t in ts.trips_of(self.conn, self.A, h3)], ["Skiing"])
        self.assertEqual(self.count("trip_listings"), 1)

    def test_fr7_fr8_assign(self):
        ski = ts.create_trip(self.conn, self.A, "Skiing")
        summer = ts.create_trip(self.conn, self.A, "Summer")
        h3 = _listing(self.conn, self.A, "h3")
        ts.add_to_trips(self.conn, self.A, h3, [ski.id, summer.id])
        ts.add_to_trips(self.conn, self.A, h3, [ski.id, summer.id])
        self.assertEqual(self.count("trip_listings"), 2)
        ts.remove_from_trip(self.conn, self.A, h3, summer.id)
        self.assertEqual([t.name for t in ts.trips_of(self.conn, self.A, h3)], ["Skiing"])
        self.assertEqual(ts.listings_of(self.conn, self.A, ski.id), [h3])

    def test_list_and_has_trips(self):
        self.assertFalse(ts.has_trips(self.conn, self.A))
        a = ts.create_trip(self.conn, self.A, "A")
        ts.create_trip(self.conn, self.A, "B")
        h = _listing(self.conn, self.A, "h")
        ts.add_to_trips(self.conn, self.A, h, [a.id])
        self.assertTrue(ts.has_trips(self.conn, self.A))
        self.assertFalse(ts.has_trips(self.conn, self.B))
        summ = ts.list_trips(self.conn, self.A)
        self.assertEqual([(s.trip.name, s.listing_count) for s in summ], [("A", 1), ("B", 0)])

    def test_resolve(self):
        t = ts.create_trip(self.conn, self.A, "Ski Trip")
        self.assertEqual(ts.resolve_trip(self.conn, self.A, " ski TRIP ").id, t.id)
        self.assertIsInstance(ts.resolve_trip(self.conn, self.A, "nope"), ts.Unknown)

    def test_fr11_migration_untouched(self):
        for i in range(4):
            _listing(self.conn, self.A, f"h{i}")
        before = [tuple(r) for r in self.conn.execute("SELECT * FROM listings ORDER BY id")]
        ts.ensure_schema(self.conn)
        ts.ensure_schema(self.conn)
        after = [tuple(r) for r in self.conn.execute("SELECT * FROM listings ORDER BY id")]
        self.assertEqual(before, after)
        for tb in ("trips", "trip_listings", "pending_trip_question", "pending_trip_delete"):
            self.assertEqual(self.count(tb), 0)

    def test_per_chat(self):
        t = ts.create_trip(self.conn, self.A, "Ski")
        h = _listing(self.conn, self.A, "h")
        ts.add_to_trips(self.conn, self.A, h, [t.id])
        self.assertIsInstance(ts.resolve_trip(self.conn, self.B, "Ski"), ts.Unknown)
        self.assertEqual(ts.list_trips(self.conn, self.B), [])
        self.assertIsNone(ts.update_trip(self.conn, self.B, t.id, name="Hack"))
        self.assertEqual(ts.delete_trip(self.conn, self.B, t.id), [])
        self.assertEqual(self.count("trips"), 1)
        self.assertEqual(ts.listings_of(self.conn, self.B, t.id), [])
        # chat B cannot link chat A's listing / trip
        ts.add_to_trips(self.conn, self.B, h, [t.id])
        self.assertEqual(self.count("trip_listings"), 1)
        ts.remove_from_trip(self.conn, self.B, h, t.id)
        self.assertEqual(self.count("trip_listings"), 1)
        self.assertEqual(ts.trips_of(self.conn, self.B, h), [])

    def test_pending_rows(self):
        self.assertIsNone(ts.get_pending_question(self.conn, self.A))
        ts.set_pending_question(self.conn, self.A, 5, "2027-01-01T10:00:00")
        ts.set_pending_question(self.conn, self.A, 6, "2027-01-01T11:00:00")
        self.assertEqual(ts.get_pending_question(self.conn, self.A), (6, "2027-01-01T11:00:00"))
        self.assertIsNone(ts.get_pending_question(self.conn, self.B))
        ts.clear_pending_question(self.conn, self.A)
        self.assertIsNone(ts.get_pending_question(self.conn, self.A))
        t = ts.create_trip(self.conn, self.A, "Ski")
        ts.set_pending_delete(self.conn, self.A, t.id, "2027-01-01T10:00:00")
        self.assertEqual(ts.get_pending_delete(self.conn, self.A), (t.id, "2027-01-01T10:00:00"))
        ts.clear_pending_delete(self.conn, self.A)
        self.assertIsNone(ts.get_pending_delete(self.conn, self.A))

    def test_move_between_leaves_other_trips_alone(self):
        a = ts.create_trip(self.conn, self.A, "Ski")
        b = ts.create_trip(self.conn, self.A, "Summer")
        c = ts.create_trip(self.conn, self.A, "Autumn")
        lid = _listing(self.conn, self.A, "H1")
        ts.add_to_trips(self.conn, self.A, lid, [a.id, c.id])
        self.assertTrue(ts.move_between(self.conn, self.A, lid, a.id, b.id))
        self.assertEqual(sorted(t.name for t in ts.trips_of(self.conn, self.A, lid)), ["Autumn", "Summer"])

    def test_move_between_needs_membership_and_same_chat(self):
        a = ts.create_trip(self.conn, self.A, "Ski")
        b = ts.create_trip(self.conn, self.A, "Summer")
        lid = _listing(self.conn, self.A, "H1")
        self.assertFalse(ts.move_between(self.conn, self.A, lid, a.id, b.id))   # not in the source
        self.assertEqual(ts.trips_of(self.conn, self.A, lid), [])
        ts.add_to_trips(self.conn, self.A, lid, [a.id])
        self.assertFalse(ts.move_between(self.conn, self.B, lid, a.id, b.id))   # other chat
        self.assertFalse(ts.move_between(self.conn, self.A, lid, a.id, 9999))   # unknown target
        self.assertEqual([t.id for t in ts.trips_of(self.conn, self.A, lid)], [a.id])

    def test_move_between_when_already_in_target(self):
        a = ts.create_trip(self.conn, self.A, "Ski")
        b = ts.create_trip(self.conn, self.A, "Summer")
        lid = _listing(self.conn, self.A, "H1")
        ts.add_to_trips(self.conn, self.A, lid, [a.id, b.id])
        self.assertTrue(ts.move_between(self.conn, self.A, lid, a.id, b.id))
        self.assertEqual([t.id for t in ts.trips_of(self.conn, self.A, lid)], [b.id])


if __name__ == "__main__":
    unittest.main()
