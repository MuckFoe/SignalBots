import os
import shutil
import sqlite3
import tempfile
import unittest
from datetime import date

import trip_handlers as th
import trip_store as ts
from storage import Storage
from trip_parse import (Clarify, TripAnswer, TripAssign, TripCreate, TripDelete, TripMove,
                        TripUnassign, TripUpdate, TripsList)


class HandlersTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "t.db")
        self.storage = Storage(self.path)
        self.conn = sqlite3.connect(self.path)
        self.conn.row_factory = sqlite3.Row
        ts.ensure_schema(self.conn)
        self.S = "chatA"
        self.geo_calls = []

    def tearDown(self):
        self.conn.close()
        shutil.rmtree(self.dir, ignore_errors=True)

    def geocode(self, name):
        self.geo_calls.append(name)
        return None if "nowhere" in name.lower() else (48.1, 11.5)

    def h(self, intent, lang="en", scope=None):
        return th.handle_trip_intent(self.storage, scope or self.S, "u1", intent, lang,
                                     geocode=self.geocode)

    def listing(self, label, scope=None):
        cur = self.conn.execute(
            "INSERT INTO listings (scope_id, label, url, adapter_id, check_in, check_out) "
            "VALUES (?, ?, 'http://x', 'a', '2027-01-01', '2027-01-08')", (scope or self.S, label))
        self.conn.commit()
        return cur.lastrowid

    def trip(self, name, **kw):
        return ts.create_trip(self.conn, self.S, name, **kw)

    def test_create_confirms(self):
        r = self.h(TripCreate("Skiing", date(2027, 2, 14), date(2027, 2, 21), 4, None))
        self.assertIn("Skiing", r)
        t = ts.resolve_trip(self.conn, self.S, "skiing")
        self.assertEqual((t.guests, t.start_date), (4, date(2027, 2, 14)))

    def test_create_geocodes_address(self):
        self.h(TripCreate("Skiing", address="Munich"))
        t = ts.resolve_trip(self.conn, self.S, "Skiing")
        self.assertEqual(t.start_address, "Munich")
        self.assertEqual(t.start_geo, "48.1,11.5")

    def test_create_geocode_fail_keeps_address(self):
        r = self.h(TripCreate("Skiing", address="Nowhere"))
        t = ts.resolve_trip(self.conn, self.S, "Skiing")
        self.assertEqual(t.start_address, "Nowhere")
        self.assertIsNone(t.start_geo)
        self.assertIn("Nowhere", r)
        self.assertIn("not found", r)

    def test_create_name_taken(self):
        self.trip("Skiing")
        r = self.h(TripCreate("skiing"), lang="de")
        self.assertIn("vergeben", r)
        self.assertEqual(len(ts.list_trips(self.conn, self.S)), 1)

    def test_update_address(self):
        self.trip("Skiing")
        r = self.h(TripUpdate("Skiing", address="Munich"))
        t = ts.resolve_trip(self.conn, self.S, "Skiing")
        self.assertEqual((t.start_address, t.start_geo), ("Munich", "48.1,11.5"))
        self.assertIn("Munich", r)

    def test_update_rename_dates_guests(self):
        self.trip("Skiing")
        self.h(TripUpdate("Skiing", name="Winter", start=date(2027, 2, 1), end=date(2027, 2, 8), guests=6))
        t = ts.resolve_trip(self.conn, self.S, "Winter")
        self.assertEqual((t.guests, t.end_date), (6, date(2027, 2, 8)))

    def test_update_rename_taken(self):
        self.trip("Skiing")
        self.trip("Summer")
        r = self.h(TripUpdate("Skiing", name="summer"))
        self.assertIn("taken", r)
        self.assertIsInstance(ts.resolve_trip(self.conn, self.S, "Skiing"), ts.Trip)

    def test_update_unknown(self):
        r = self.h(TripUpdate("Nope", guests=2))
        self.assertIn("Nope", r)

    def test_delete_needs_yes(self):
        t = self.trip("Skiing")
        l1 = self.listing("House A")
        ts.add_to_trips(self.conn, self.S, l1, [t.id])
        r = self.h(TripDelete("Skiing"))
        self.assertIn("Skiing", r)
        self.assertEqual(len(ts.list_trips(self.conn, self.S)), 1)
        self.assertIsNotNone(ts.get_pending_delete(self.conn, self.S))
        r = th.handle_pending_trip_delete(self.storage, self.S, "ja", "de")
        self.assertIn("House A", r)
        self.assertEqual(ts.list_trips(self.conn, self.S), [])
        self.assertIsNone(ts.get_pending_delete(self.conn, self.S))

    def test_delete_no_keeps(self):
        self.trip("Skiing")
        self.h(TripDelete("Skiing"))
        r = th.handle_pending_trip_delete(self.storage, self.S, "nein", "en")
        self.assertTrue(r)
        self.assertEqual(len(ts.list_trips(self.conn, self.S)), 1)
        self.assertIsNone(ts.get_pending_delete(self.conn, self.S))

    def test_delete_other_message_cancels_and_passes_through(self):
        self.trip("Skiing")
        self.h(TripDelete("Skiing"))
        r = th.handle_pending_trip_delete(self.storage, self.S, "list", "en")
        self.assertIsNone(r)
        self.assertEqual(len(ts.list_trips(self.conn, self.S)), 1)
        self.assertIsNone(ts.get_pending_delete(self.conn, self.S))

    def test_no_pending_returns_none(self):
        self.assertIsNone(th.handle_pending_trip_delete(self.storage, self.S, "ja", "en"))

    def test_trips_list(self):
        a = self.trip("Skiing", start=date(2027, 2, 14), end=date(2027, 2, 21), guests=4, address="Munich")
        self.trip("Summer")
        for n in ("A", "B", "C"):
            ts.add_to_trips(self.conn, self.S, self.listing(n), [a.id])
        r = self.h(TripsList())
        self.assertIn("Skiing", r)
        self.assertIn("Munich", r)
        self.assertIn("2027-02-14", r)
        self.assertIn("3", r)
        self.assertIn("Summer", r)
        self.assertIn("no dates", r)
        self.assertIn("no dates", r)

    def test_trips_list_empty_de(self):
        self.assertIn("Keine", self.h(TripsList(), lang="de"))

    def test_assign_two_trips_by_position(self):
        a, b = self.trip("Skiing"), self.trip("Summer")
        for n in ("A", "B", "C"):
            self.listing(n)
        r = self.h(TripAssign("3", ["Skiing", "Summer"]))
        ids = {x.id for x in ts.trips_of(self.conn, self.S, self._lid("C"))}
        self.assertEqual(ids, {a.id, b.id})
        self.assertIn("C", r)

    def test_assign_by_label(self):
        a = self.trip("Skiing")
        self.listing("Chalet")
        self.h(TripAssign("chalet", ["Skiing"]))
        self.assertEqual(len(ts.trips_of(self.conn, self.S, self._lid("Chalet"))), 1)

    def test_assign_unknown_listing(self):
        self.trip("Skiing")
        self.listing("A")
        self.h(TripAssign("9", ["Skiing"]))
        self.assertEqual(ts.listings_of(self.conn, self.S, ts.resolve_trip(self.conn, self.S, "Skiing").id), [])

    def test_unassign_keeps_listing(self):
        a, b = self.trip("Skiing"), self.trip("Summer")
        lid = self.listing("A")
        ts.add_to_trips(self.conn, self.S, lid, [a.id, b.id])
        self.h(TripUnassign("1", "Summer"))
        self.assertEqual([t.id for t in ts.trips_of(self.conn, self.S, lid)], [a.id])
        self.assertEqual(len(self.storage.list_listings(self.S)), 1)

    def _names(self, lid):
        return sorted(t.name for t in ts.trips_of(self.conn, self.S, lid))

    def test_move_named_source(self):
        a, b = self.trip("Skiing"), self.trip("Summer")
        lid = self.listing("A")
        ts.add_to_trips(self.conn, self.S, lid, [a.id])
        r = self.h(TripMove("1", "Skiing", "Summer"))
        self.assertEqual(self._names(lid), ["Summer"])
        self.assertIn("Skiing", r)
        self.assertIn("Summer", r)
        self.assertEqual(len(self.storage.list_listings(self.S)), 1)

    def test_move_german_reply(self):
        a, b = self.trip("Skifahren"), self.trip("Sommer")
        lid = self.listing("A")
        ts.add_to_trips(self.conn, self.S, lid, [a.id])
        r = self.h(TripMove("1", "Skifahren", "Sommer"), lang="de")
        self.assertIn("verschoben", r)

    def test_move_infers_the_only_source(self):
        a, b = self.trip("Skiing"), self.trip("Summer")
        lid = self.listing("A")
        ts.add_to_trips(self.conn, self.S, lid, [a.id])
        self.h(TripMove("1", None, "Summer"))
        self.assertEqual(self._names(lid), ["Summer"])

    def test_move_without_source_in_several_trips_changes_nothing(self):
        a, b, c = self.trip("Skiing"), self.trip("Summer"), self.trip("Autumn")
        lid = self.listing("A")
        ts.add_to_trips(self.conn, self.S, lid, [a.id, c.id])
        r = self.h(TripMove("1", None, "Summer"))
        self.assertEqual(self._names(lid), ["Autumn", "Skiing"])
        self.assertIn("Skiing", r)
        self.assertIn("Autumn", r)

    def test_move_of_a_house_in_no_trip_just_adds(self):
        self.trip("Summer")
        lid = self.listing("A")
        self.h(TripMove("1", None, "Summer"))
        self.assertEqual(self._names(lid), ["Summer"])

    def test_move_from_a_trip_it_is_not_in_changes_nothing(self):
        a, b = self.trip("Skiing"), self.trip("Summer")
        lid = self.listing("A")
        r = self.h(TripMove("1", "Skiing", "Summer"))
        self.assertEqual(self._names(lid), [])
        self.assertIn("Skiing", r)

    def test_move_unknown_trip_or_listing_changes_nothing(self):
        a = self.trip("Skiing")
        lid = self.listing("A")
        ts.add_to_trips(self.conn, self.S, lid, [a.id])
        self.h(TripMove("1", "Skiing", "Nowhere"))
        self.h(TripMove("1", "Nowhere", "Skiing"))
        self.h(TripMove("9", "Skiing", "Skiing"))
        self.assertEqual(self._names(lid), ["Skiing"])

    def test_clarify_changes_nothing(self):
        self.trip("Skiing")
        r = self.h(Clarify("unknown", ["Skiing", "Summer"]), lang="de")
        self.assertIn("Skiing", r)
        self.assertIn("Summer", r)
        self.assertEqual(len(ts.list_trips(self.conn, self.S)), 1)

    def test_other_chat_isolated(self):
        self.trip("Skiing")
        r = self.h(TripUpdate("Skiing", guests=9), scope="chatB")
        self.assertIsNone(ts.resolve_trip(self.conn, self.S, "Skiing").guests)

    def _lid(self, label):
        return self.conn.execute("SELECT id FROM listings WHERE label = ?", (label,)).fetchone()[0]


if __name__ == "__main__":
    unittest.main()
