"""A house's capacity is what its page states, never the searched guest count (spec 007 FR4)."""
from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import unittest
from datetime import date
from unittest import mock

import listing_facts
import scrapers
from storage import Storage

D1, D2 = date(2027, 8, 7), date(2027, 8, 21)


def _page(extra: dict) -> str:
    item = {"@type": "VacationRental", "name": "Haus", "offers": {"price": 100}, **extra}
    return f'<script type="application/ld+json">{json.dumps(item)}</script>'


class ScraperCapacityTest(unittest.TestCase):
    def scrape(self, page):
        with mock.patch("scrapers._request_text", return_value=page):
            return scrapers.JsonLdAdapter().scrape("https://x.example/1", D1, D2, 8)

    def test_searched_guests_are_not_the_capacity(self):
        self.assertIsNone(self.scrape(_page({})).guests_max)
        self.assertIsNone(self.scrape("<html>no json-ld</html>").guests_max)

    def test_occupancy_on_the_page(self):
        self.assertEqual(self.scrape(_page({"occupancy": {"maxValue": 6}})).guests_max, 6)
        self.assertEqual(self.scrape(_page({"containsPlace": {"occupancy": {"value": 4}}})).guests_max, 4)

    def test_hometogo_has_no_capacity(self):
        with mock.patch("scrapers._request_text", return_value=""), \
                mock.patch("scrapers._request_json", return_value={}):
            result = scrapers.HomeToGoAdapter().scrape("https://www.casamundo.de/rental/abc123", D1, D2, 8)
        self.assertIsNone(result.guests_max)


class OldCapacityCleanupTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = os.path.join(tmp.name, "r.db")
        Storage(self.path)
        conn = sqlite3.connect(self.path)
        conn.execute("DELETE FROM bot_state")  # a database from before the fix
        for key, value in (("max_guests", "8"), ("bedrooms", "4")):
            conn.execute("INSERT INTO listing_fact (scope_id, listing_id, mark, fact_key, value, recorded_at) "
                         "VALUES ('dm:1', 1, 'page', ?, ?, '2026-12-01')", (key, value))
        conn.execute("INSERT INTO listing_fact (scope_id, listing_id, mark, fact_key, value, recorded_at) "
                     "VALUES ('dm:1', 1, 'note', 'max_guests', '10', '2026-12-01')")
        conn.commit()
        conn.close()

    def facts(self):
        conn = sqlite3.connect(self.path)
        rows = conn.execute("SELECT mark, fact_key FROM listing_fact ORDER BY mark, fact_key").fetchall()
        conn.close()
        return rows

    def test_page_capacity_dropped_once_notes_kept(self):
        Storage(self.path)
        self.assertEqual(self.facts(), [("note", "max_guests"), ("page", "bedrooms")])
        conn = sqlite3.connect(self.path)
        listing_facts.replace_page_facts(conn, "dm:1", 1, [listing_facts.PageFact("max_guests", "6")], date.today())
        conn.commit()
        conn.close()
        Storage(self.path)  # a restart must not drop a capacity read after the fix
        self.assertIn(("page", "max_guests"), self.facts())


class CapacityNoteTest(unittest.TestCase):
    def test_plain_words_become_max_guests(self):
        import listing_questions as lq
        for note in ("max. 8 Gäste", "Platz für 8 Personen", "sleeps 8", "up to 8 guests", "8 Gästen"):
            self.assertEqual(lq._capacity_answer(note), ("max_guests", "8"), note)

    def test_anything_else_stays_a_free_note(self):
        import listing_questions as lq
        for note in ("3 Schlafzimmer für 8 Personen", "Kamin ist kaputt", "Preis 800 €", "8 Schlafzimmer"):
            self.assertIsNone(lq._capacity_answer(note), note)
        self.assertEqual(lq._note_key("sleeps 8"), "max_guests")


class FewoRoutingTest(unittest.TestCase):
    FEWO = "https://www.fewo-direkt.de/ferienwohnung-ferienhaus/p1332801a"

    def test_vrbo_link_is_a_generic_page(self):
        registry = scrapers.ScraperRegistry()
        self.assertEqual(registry.detect(self.FEWO).adapter_id, "json_ld")
        self.assertEqual(registry.detect("https://www.casamundo.de/rental/950127ede8c77b30").adapter_id, "hometogo")

    def test_listing_saved_as_hometogo_is_read_as_a_page(self):
        with mock.patch("scrapers._request_text", return_value=_page({"occupancy": {"value": 10}})) as page:
            result = scrapers.ScraperRegistry().scrape(self.FEWO, D1, D2, 10, adapter_id="hometogo")
        page.assert_called()
        self.assertEqual(result.guests_max, 10)


if __name__ == "__main__":
    unittest.main()
