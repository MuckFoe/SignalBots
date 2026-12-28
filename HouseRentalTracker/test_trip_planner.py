import os
import shutil
import tempfile
import unittest
from datetime import date

import trip_store as ts
import trip_planner as tp
from storage import Storage

TODAY = date(2027, 1, 10)
S = "chatA"


def fake_geo(address):
    return {"Munich": (48.1, 11.5)}.get(address)


class PlannerTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.storage = Storage(os.path.join(self.dir, "t.db"))
        with self.storage._connect() as c:
            ts.ensure_schema(c)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def listing(self, label, ci="2027-03-01", co="2027-03-08", guests=4):
        with self.storage._connect() as c:
            cur = c.execute(
                "INSERT INTO listings (scope_id,label,url,adapter_id,check_in,check_out,guests) "
                "VALUES (?,?,'http://x','a',?,?,?)", (S, label, ci, co, guests))
            c.commit()
            lid = cur.lastrowid
            return c.execute("SELECT * FROM listings WHERE id=?", (lid,)).fetchone()

    def trip(self, name, start=None, end=None, guests=None, address=None, listing=None):
        with self.storage._connect() as c:
            t = ts.create_trip(c, S, name, start, end, guests, address)
            if listing is not None:
                ts.add_to_trips(c, S, listing["id"], [t.id])
            return t

    def targets(self, row):
        return tp.check_targets(self.storage, S, row, TODAY, geocode=fake_geo)

    def test_fr15_trip_dates_replace_own(self):
        l = self.listing("1")
        t = self.trip("Skiing", date(2027, 2, 14), date(2027, 2, 21), listing=l)
        r = self.targets(l)
        self.assertEqual(len(r), 1)
        self.assertEqual((r[0].trip_id, r[0].start, r[0].end), (t.id, date(2027, 2, 14), date(2027, 2, 21)))

    def test_fr16_two_targets(self):
        l = self.listing("3")
        self.trip("Skiing", date(2027, 2, 14), date(2027, 2, 21), listing=l)
        self.trip("Summer", date(2027, 8, 1), date(2027, 8, 15), listing=l)
        self.assertEqual(len(self.targets(l)), 2)

    def test_fr17_no_trip_and_undated(self):
        l = self.listing("4")
        r = self.targets(l)
        self.assertEqual(len(r), 1)
        self.assertIsNone(r[0].trip_id)
        self.assertEqual((r[0].start, r[0].end, r[0].guests), (date(2027, 3, 1), date(2027, 3, 8), 4))
        self.trip("Someday", listing=l)
        r = self.targets(l)
        self.assertEqual(len(r), 1)
        self.assertIsNone(r[0].trip_id)

    def test_fr21_guests(self):
        l = self.listing("1", guests=4)
        l2 = self.listing("2", guests=3)
        with self.storage._connect() as c:
            sk = ts.create_trip(c, S, "Skiing", date(2027, 2, 14), date(2027, 2, 21), 6)
            su = ts.create_trip(c, S, "Summer", date(2027, 8, 1), date(2027, 8, 15))
            ts.add_to_trips(c, S, l["id"], [sk.id])
            ts.add_to_trips(c, S, l2["id"], [su.id])
        self.assertEqual(self.targets(l)[0].guests, 6)
        self.assertEqual(self.targets(l2)[0].guests, 3)

    def test_fr6_ended(self):
        l = self.listing("1")
        t = self.trip("Skiing", date(2027, 2, 14), date(2027, 2, 21), listing=l)
        late = date(2027, 2, 22)
        r = tp.check_targets(self.storage, S, l, late, geocode=fake_geo)
        self.assertEqual([x.trip_id for x in r], [None])
        self.assertEqual([x.id for x in tp.ended_trips_to_announce(self.storage, late)], [t.id])
        self.assertEqual(tp.ended_trips_to_announce(self.storage, date(2027, 2, 21)), [])
        tp.mark_ended_notified(self.storage, S, t.id, late)
        self.assertEqual(tp.ended_trips_to_announce(self.storage, late), [])

    def test_fr19_origin(self):
        l = self.listing("1")
        other = self.listing("2")
        t = self.trip("Skiing", date(2027, 2, 14), date(2027, 2, 21), address="Munich", listing=l)
        r = self.targets(l)
        self.assertEqual(r[0].origin, ("Munich", 48.1, 11.5))
        self.assertEqual(tp.drive_origin(self.storage, S, l["id"], t.id, geocode=fake_geo),
                         ("Munich", 48.1, 11.5))
        # cached in start_geo
        with self.storage._connect() as c:
            self.assertIsNotNone(ts.resolve_trip(c, S, "Skiing").start_geo)
        stay = self.storage.get_drive_origin(S)
        self.assertEqual(tp.drive_origin(self.storage, S, other["id"], None, geocode=fake_geo), stay)
        self.assertEqual(self.targets(other)[0].origin, stay)

    def test_geocode_failure_falls_back(self):
        l = self.listing("1")
        t = self.trip("X", date(2027, 2, 14), date(2027, 2, 21), address="Nowhere", listing=l)
        self.assertEqual(tp.drive_origin(self.storage, S, l["id"], t.id, geocode=fake_geo),
                         self.storage.get_drive_origin(S))

    def test_trip_start_addresses(self):
        l = self.listing("1")
        self.trip("Skiing", date(2027, 2, 14), date(2027, 2, 21), address="Munich", listing=l)
        self.trip("Summer", listing=l)
        self.assertEqual(tp.trip_start_addresses(self.storage, S, l["id"]), [("Skiing", "Munich")])


if __name__ == "__main__":
    unittest.main()
