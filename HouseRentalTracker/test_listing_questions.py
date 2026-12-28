import os
import tempfile
import unittest
from datetime import date
from unittest import mock

import answer_planner
import listing_facts as lf
import listing_questions
import lookups
import trip_planner
from answer_planner import Compute, FromFile, Lookup, Unknown
from lookups import LookupUnavailable, PoiResult
from storage import Storage

S = "scope"
LISTING = {"id": 3, "label": "Haus 3", "location_name": None, "lat": None, "lon": None}
D1, D2 = date(2027, 1, 3), date(2027, 1, 10)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.storage = Storage(os.path.join(self.tmp.name, "r.db"))
        self.calls = []
        self.geo = {"Hauptstr 1": (47.0, 11.0), "Stuttgart": (48.7, 9.1), "Munich": (48.1, 11.5),
                    "Cologne": (50.9, 6.9), "Neue Str 2": (47.5, 11.2)}
        self.trips = []
        self.route = (3600, 52300)
        self.poi = PoiResult("Adlerlift", 1200)
        self.unavailable = False
        for name, fn in (("geocode", self._geocode), ("drive", self._drive),
                         ("nearest_poi", self._poi), ("place_summary", self._summary)):
            p = mock.patch.object(lookups, name, fn)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(trip_planner, "trip_start_addresses", lambda *a, **k: self.trips)
        p.start()
        self.addCleanup(p.stop)

    def _check(self, name, *a):
        self.calls.append(name)
        if self.unavailable:
            raise LookupUnavailable("down")

    def _geocode(self, q):
        self._check("geocode", q)
        return self.geo.get(q)

    def _drive(self, o, d):
        self._check("drive", o, d)
        return self.route

    def _poi(self, at, cat):
        self._check("poi", at, cat)
        return self.poi

    def _summary(self, name, lang):
        self._check("wiki", name)
        return "A town."

    def page(self, **kv):
        with self.storage._connect() as conn:
            lf.replace_page_facts(conn, S, 3, [lf.PageFact(k, v) for k, v in kv.items()], D1)

    def file(self):
        with self.storage._connect() as conn:
            return lf.get_file(conn, S, 3)

    def ask(self, plan, on=D1, lang="en", listing=LISTING):
        with mock.patch.object(answer_planner, "plan_answer", return_value=plan):
            return listing_questions.answer_question(self.storage, S, listing, "q", lang, on)

    def fid(self, key):
        return next(f.id for f in self.file() if f.fact_key == key)


class FromFileTests(Base):
    def test_page_fact(self):
        self.page(max_guests="6")
        r = self.ask(FromFile((self.fid("max_guests"),)))
        self.assertTrue(r.startswith("6"))
        self.assertIn("listing page", r)

    def test_note_beats_page_and_names_page(self):
        self.page(bedrooms="2")
        with self.storage._connect() as conn, conn:
            lf.upsert_note(conn, S, 3, "bedrooms", "3", "3 bedrooms", "anna", D1)
        r = self.ask(FromFile((self.fid("bedrooms"),)))
        self.assertTrue(r.startswith("3"))
        self.assertIn("the page says 2", r)

    def test_german(self):
        self.page(max_guests="6")
        self.assertIn("Inserat", self.ask(FromFile((self.fid("max_guests"),)), lang="de"))


class ComputeTests(Base):
    def test_compute_stored(self):
        self.page(price_total="1000", price_nights="5", max_guests="4")
        ids = (self.fid("price_total"), self.fid("price_nights"))
        plan = Compute("price_per_night", ids, {"price_total": 1000.0, "price_nights": 5.0})
        r = self.ask(plan)
        self.assertTrue(r.startswith("200"))
        d = [f for f in self.file() if f.mark == "computed"][0]
        self.assertEqual(d.fact_key, "calc|price_per_night")
        self.assertEqual(dict(d.basis), {"price_total": "1000", "price_nights": "5"})
        self.assertEqual(d.recorded_at, "2027-01-03")

    def test_division_by_zero_unknown(self):
        self.page(price_total="1000", price_nights="0")
        ids = (self.fid("price_total"), self.fid("price_nights"))
        r = self.ask(Compute("price_per_night", ids, {"price_total": 1000.0, "price_nights": 0.0}))
        self.assertIn("don't know", r)
        self.assertEqual([f for f in self.file() if f.mark == "computed"], [])


class LookupTests(Base):
    def test_poi_stored_with_source(self):
        self.page(address="Hauptstr 1")
        r = self.ask(Lookup("nearest_poi", category="ski_lift"))
        self.assertIn("Adlerlift, 1200 m", r)
        self.assertIn("looked up", r)
        self.assertIn("Overpass", r)
        f = [f for f in self.file() if f.fact_key == "nearest_poi|ski_lift"][0]
        self.assertEqual((f.mark, f.recorded_at), ("looked_up", "2027-01-03"))

    def test_unknown_no_yes_no(self):
        r = self.ask(Unknown())
        self.assertIn("don't know", r)
        self.assertIn("note", r)

    def test_drive_cached_no_http(self):
        self.page(address="Hauptstr 1")
        with self.storage._connect() as conn, conn:
            lf.put_derived(conn, S, 3, lf.drive_time_key("Stuttgart"), "50 min (60 km)",
                           "looked_up", "OSRM", [("address", "Hauptstr 1")], D1)
        r = self.ask(Lookup("drive_time"), on=D2)
        self.assertEqual(self.calls, [])
        self.assertIn("50 min", r)
        self.assertIn("2027-01-03", r)

    def test_drive_stores_once_per_start_key(self):
        self.page(address="Hauptstr 1")
        r = self.ask(Lookup("drive_time", start="Stuttgart"))
        self.assertIn("60 min", r)
        self.assertIn("drive_time|from=stuttgart", [f.fact_key for f in self.file()])
        n = len(self.calls)
        self.ask(Lookup("drive_time", start="Stuttgart"), on=D2)
        self.assertEqual(len(self.calls), n)

    def test_address_change_triggers_new_calls(self):
        self.page(address="Hauptstr 1")
        self.ask(Lookup("drive_time", start="Stuttgart"))
        self.page(address="Neue Str 2")
        self.calls.clear()
        self.ask(Lookup("drive_time", start="Stuttgart"), on=D2)
        self.assertIn("geocode", self.calls)
        self.assertIn("drive", self.calls)

    def test_unavailable_stores_nothing(self):
        self.page(address="Hauptstr 1")
        before = len(self.file())
        self.unavailable = True
        r = self.ask(Lookup("drive_time", start="Stuttgart"))
        self.assertIn("can't look that up", r)
        self.assertEqual(len(self.file()), before)

    def test_two_trips_two_times(self):
        self.page(address="Hauptstr 1")
        self.trips = [("Skiing", "Munich"), ("Summer", "Cologne")]
        r = self.ask(Lookup("drive_time"))
        self.assertIn("Skiing:", r)
        self.assertIn("Summer:", r)
        keys = [f.fact_key for f in self.file()]
        self.assertIn("drive_time|from=munich", keys)
        self.assertIn("drive_time|from=cologne", keys)

    def test_explicit_start_leaves_munich(self):
        self.page(address="Hauptstr 1")
        with self.storage._connect() as conn, conn:
            lf.put_derived(conn, S, 3, lf.drive_time_key("Munich"), "99 min (1 km)",
                           "looked_up", "OSRM", [("address", "Hauptstr 1")], D1)
        self.trips = [("Skiing", "Munich")]
        self.ask(Lookup("drive_time", start="Stuttgart"))
        d = {f.fact_key: f.value for f in self.file()}
        self.assertEqual(d["drive_time|from=munich"], "99 min (1 km)")
        self.assertIn("drive_time|from=stuttgart", d)

    def test_ask_for_start(self):
        self.page(address="Hauptstr 1")
        with mock.patch.object(self.storage, "get_drive_origin", return_value=None):
            r = self.ask(Lookup("drive_time"))
        self.assertIn("start point", r)

    def test_place_info(self):
        self.page(location="Oberstdorf")
        r = self.ask(Lookup("place_info"))
        self.assertIn("A town.", r)
        self.assertIn("Wikipedia", r)


if __name__ == "__main__":
    unittest.main()
