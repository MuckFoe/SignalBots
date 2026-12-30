"""Spec 013 task 7: FR12 (golden of the overview), FR13 (one trip), FR14 (grouped list)."""

from __future__ import annotations

import os
import tempfile
import unittest
from datetime import date

import requirement_store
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


class RequirementSummary(RenderBase):
    """Spec 014 FR14: one summary line under each house of a trip with requirements."""

    def setUp(self) -> None:
        super().setUp()
        self.ids = self.fixture()
        self.trips(self.ids)
        with self.storage._connect() as conn:
            requirement_store.ensure_schema(conn)
            self.ski = trip_store.resolve_trip(conn, SCOPE, "skiing")
            self.summer = trip_store.resolve_trip(conn, SCOPE, "summer")

    def add_reqs(self, trip, results_by_listing: dict) -> None:
        from requirement_parse import Condition
        conds = [("bedrooms", Condition(kind="number", subject="bedrooms", op=">=", number=3.0)),
                 ("wifi", Condition(kind="yes_no", subject="amenity:wifi", wanted=True)),
                 ("price", Condition(kind="number", subject="price_per_night", op="<=", number=400.0)),
                 ("sauna", Condition(kind="yes_no", subject="amenity:sauna", wanted=True))]
        with self.storage._connect() as conn:
            reqs = [requirement_store.put(conn, SCOPE, trip.id, n, c)[0] for n, c in conds]
            for lid, statuses in results_by_listing.items():
                requirement_store.save_results(
                    conn, SCOPE, trip.id, lid,
                    {f"req:{r.id}": (st, None) for r, st in zip(reqs, statuses)}, "2026-12-29 10:00:00")

    def test_one_trip_shows_summary(self) -> None:
        self.add_reqs(self.ski, {self.ids["a1"]: ["met", "met", "met", "not_met"]})
        out = render_list(self.storage, SCOPE, "en", trip=self.ski)
        self.assertIn("3 met, 1 not met: sauna", out)
        # under house 1, before house 3
        self.assertLess(out.index("1. a1"), out.index("3 met, 1 not met: sauna"))
        self.assertLess(out.index("3 met, 1 not met: sauna"), out.index("3. c3"))
        de = render_list(self.storage, SCOPE, "de", trip=self.ski)
        self.assertIn("3 erfüllt, 1 nicht erfüllt: sauna", de)

    def test_full_list_shows_summary_only_in_that_trip(self) -> None:  # spec 013 FR14
        self.add_reqs(self.ski, {self.ids["a1"]: ["met", "met", "met", "not_met"],
                                 self.ids["c3"]: ["met", "unknown", "met", "met"]})
        out = render_list(self.storage, SCOPE, "en")
        self.assertEqual(out.count("3 met, 1 not met: sauna"), 1)
        self.assertEqual(out.count("3 met, 1 unknown"), 1)  # c3 under Skiing, not under Summer
        self.assertLess(out.index("3 met, 1 unknown"), out.index("Summer"))

    def test_guest_count_alone_counts_as_requirement(self) -> None:
        with self.storage._connect() as conn:
            conn.execute("UPDATE trips SET guests = 4 WHERE id = ?", (self.ski.id,))
            conn.commit()
            requirement_store.save_results(conn, SCOPE, self.ski.id, self.ids["a1"],
                                           {"guests": ("met", "6")}, "2026-12-29 10:00:00")
        out = render_list(self.storage, SCOPE, "en", trip=self.ski)
        self.assertIn("1 met", out)

    def test_house_without_stored_results_gets_no_line(self) -> None:
        self.add_reqs(self.ski, {})
        with self.storage._connect() as conn:
            ski = trip_store.resolve_trip(conn, SCOPE, "skiing")
        out = render_list(self.storage, SCOPE, "en", trip=ski)
        self.assertNotIn(" met", out)

    def test_trips_without_requirements_list_unchanged(self) -> None:
        before = {lang: render_list(self.storage, SCOPE, lang) for lang in ("en", "de")}
        with self.storage._connect() as conn:  # stale results of a removed requirement are ignored
            requirement_store.save_results(conn, SCOPE, self.ski.id, self.ids["a1"],
                                           {"req:999": ("met", None)}, "2026-12-29 10:00:00")
        for lang in ("en", "de"):
            self.assertEqual(render_list(self.storage, SCOPE, lang), before[lang])

    def test_golden_unchanged_with_requirement_tables(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.storage = Storage(os.path.join(tmp.name, "fresh.db"))
        with self.storage._connect() as conn:
            trip_store.ensure_schema(conn)
            requirement_store.ensure_schema(conn)
        self.fixture()
        for lang in ("en", "de"):
            self.assertEqual(render_list(self.storage, SCOPE, lang), _golden(lang))

if __name__ == "__main__":
    unittest.main()
