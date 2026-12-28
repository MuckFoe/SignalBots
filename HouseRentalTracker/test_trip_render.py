"""Spec 013 task 7: FR12 (golden of the overview), FR13 (one trip), FR14 (grouped list)."""

from __future__ import annotations

import os
import tempfile
import unittest
from datetime import date

import trip_store
from commands import _format_overview
from scrape_types import ScrapeResult
from storage import Storage
from trip_render import render_list

SCOPE = "group:g1"
HERE = os.path.dirname(os.path.abspath(__file__))


def _golden(language: str) -> str:
    with open(os.path.join(HERE, "testdata", f"overview_golden_{language}.txt"), encoding="utf-8") as fh:
        return fh.read()


class RenderBase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.storage = Storage(os.path.join(self.tmp.name, "r.db"))
        with self.storage._connect() as conn:
            trip_store.ensure_schema(conn)
            conn.commit()

    def add(self, label: str, full: bool = False) -> int:
        result = ScrapeResult(available=True, price_per_night=100.0, total_price=700.0,
                              location_name="Alps", bedrooms=3, bathrooms=1.5, rating=4.5,
                              review_count=12, cleaning_fee=50.0) if full else ScrapeResult(available=True, total_price=1200.0)
        self.storage.add_listing(SCOPE, label, f"https://example.com/{label}", "json_ld",
                                 date(2027, 7, 1), date(2027, 7, 8), 4, result, 95 if full else None,
                                 120.5 if full else None)
        with self.storage._connect() as conn:
            conn.execute("UPDATE listings SET last_checked_at='2026-12-01 10:00:00', "
                         "last_changed_at='2026-11-30 09:00:00' WHERE label=? AND scope_id=?", (label, SCOPE))
            conn.commit()
            return conn.execute("SELECT id FROM listings WHERE label=? AND scope_id=?", (label, SCOPE)).fetchone()["id"]

    def fixture(self) -> dict:
        ids = {n: self.add(n, full=(n == "a1")) for n in ("a1", "b2", "c3", "d4")}
        return ids

    def trips(self, ids: dict) -> None:
        with self.storage._connect() as conn:
            ski = trip_store.create_trip(conn, SCOPE, "Skiing", date(2027, 2, 14), date(2027, 2, 21))
            summer = trip_store.create_trip(conn, SCOPE, "Summer")
            trip_store.add_to_trips(conn, SCOPE, ids["a1"], [ski.id])
            trip_store.add_to_trips(conn, SCOPE, ids["c3"], [ski.id, summer.id])
            trip_store.add_to_trips(conn, SCOPE, ids["b2"], [summer.id])
            conn.commit()


class NoTripsGolden(RenderBase):
    def test_overview_matches_golden(self) -> None:  # FR12
        self.fixture()
        for lang in ("en", "de"):
            self.assertEqual(_format_overview(self.storage, SCOPE, lang), _golden(lang))

    def test_render_list_without_trips_is_the_overview(self) -> None:  # FR12
        self.fixture()
        for lang in ("en", "de"):
            self.assertEqual(render_list(self.storage, SCOPE, lang), _golden(lang))

    def test_empty_chat(self) -> None:
        self.assertEqual(render_list(self.storage, SCOPE, "en"), _format_overview(self.storage, SCOPE, "en"))


class WithTrips(RenderBase):
    def setUp(self) -> None:
        super().setUp()
        self.ids = self.fixture()
        self.trips(self.ids)

    def test_one_trip(self) -> None:  # FR13
        with self.storage._connect() as conn:
            ski = trip_store.resolve_trip(conn, SCOPE, "skiing")
        out = render_list(self.storage, SCOPE, "en", trip=ski)
        self.assertIn("Skiing", out)
        self.assertIn("2027-02-14", out)
        self.assertIn("2027-02-21", out)
        self.assertIn("1. a1", out)
        self.assertIn("3. c3", out)  # numbers of the full list
        self.assertNotIn("b2", out)
        self.assertNotIn("d4", out)

    def test_grouped_list(self) -> None:  # FR14
        out = render_list(self.storage, SCOPE, "en")
        self.assertEqual(out.count("3. c3"), 2)
        self.assertEqual(out.count("1. a1"), 1)
        self.assertEqual(out.count("2. b2"), 1)
        self.assertEqual(out.count("4. d4"), 1)
        self.assertLess(out.index("Skiing"), out.index("Summer"))
        self.assertLess(out.index("Summer"), out.index("4. d4"))
        self.assertLess(out.index("1. a1"), out.index("Summer"))
        self.assertIn("No trip", out)

    def test_german(self) -> None:
        out = render_list(self.storage, SCOPE, "de")
        self.assertIn("Kein Trip", out)

    def test_empty_trip(self) -> None:
        with self.storage._connect() as conn:
            t = trip_store.create_trip(conn, SCOPE, "Empty")
            conn.commit()
        out = render_list(self.storage, SCOPE, "en", trip=t)
        self.assertIn("Empty", out)


if __name__ == "__main__":
    unittest.main()
