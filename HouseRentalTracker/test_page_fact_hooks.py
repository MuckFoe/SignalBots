"""Spec 012 task 8 (FR1, FR2): track and watcher hooks write page facts."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from datetime import date
from pathlib import Path

import listing_facts
import llm_extract
from poller import Poller
from scrape_types import TRACKED_FIELDS, ScrapeResult
from storage import Storage

FIXTURE = Path(__file__).parent / "testdata" / "listing_page.html"
SCOPE = "group:g"
TODAY = date(2026, 12, 28)


class FakeLlm:
    def __init__(self, reply):
        self.reply = reply

    def complete(self, messages):
        return self.reply


class FakeRegistry:
    def __init__(self, result):
        self.result = result

    def scrape(self, *args, **kwargs):
        return self.result


def page_result(html, **kw):
    r = ScrapeResult(available=True, price_per_night=100.0, **kw)
    r.page_html = html
    r.page_text = llm_extract.page_text(html)
    return r


class HookTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.storage = Storage(os.path.join(self.tmp.name, "r.db"))
        with self.storage._connect() as conn:
            listing_facts.ensure_schema(conn)
            conn.commit()
        self.html = FIXTURE.read_text(encoding="utf-8")
        self.addCleanup(llm_extract.set_client, None)
        llm_extract.set_client(FakeLlm(json.dumps(
            {"bedrooms": 3, "max_guests": 6, "amenity:sauna": True})))
        self.registry = FakeRegistry(page_result(self.html))
        self.poller = Poller(self.storage, self.registry, today=lambda: TODAY)

    def add(self):
        result, dm, dk = self.poller.initial_scrape(
            SCOPE, "https://x", "json_ld", date(2027, 1, 1), date(2027, 1, 8), 4)
        self.assertTrue(self.storage.add_listing(
            SCOPE, "house", "https://x", "json_ld", date(2027, 1, 1), date(2027, 1, 8), 4, result, dm, dk))
        self.poller.record_page_facts(SCOPE, "house", result)
        return self.storage.list_listings(SCOPE)[0]

    def file(self, row):
        with self.storage._connect() as conn:
            return listing_facts.get_file(conn, SCOPE, row["id"])

    def test_track_writes_three_page_rows_dated_today(self):
        facts = self.file(self.add())
        self.assertEqual({f.fact_key: f.value for f in facts},
                         {"bedrooms": "3", "max_guests": "6", "amenity:sauna": "yes"})
        self.assertTrue(all(f.mark == "page" and f.recorded_at == "2026-12-28" for f in facts))

    def test_poll_replaces_facts(self):
        row = self.add()
        html = "<html><body><p>4 Schlafzimmer</p></body></html>"
        llm_extract.set_client(FakeLlm(json.dumps({"bedrooms": 4})))
        self.registry.result = page_result(html)
        self.poller.poll_listing_row(row)
        d = {f.fact_key: f.value for f in self.file(row)}
        self.assertEqual(d["bedrooms"], "4")
        self.assertNotIn("amenity:sauna", d)

    def test_error_or_empty_leaves_file(self):
        row = self.add()
        before = [(f.fact_key, f.value) for f in self.file(row)]
        for res in (ScrapeResult(error="boom"),
                    ScrapeResult(fallback_failed=True, page_html=self.html, page_text="x"),
                    page_result("<p>hi</p>")):
            llm_extract.set_client(FakeLlm(None))
            self.registry.result = res
            self.poller.poll_listing_row(row)
            self.assertEqual([(f.fact_key, f.value) for f in self.file(row)], before)

    def test_extraction_error_never_breaks_poll(self):
        row = self.add()
        import page_facts
        orig = page_facts.extract_page_facts
        page_facts.extract_page_facts = lambda *a, **k: 1 / 0
        self.addCleanup(setattr, page_facts, "extract_page_facts", orig)
        self.poller.poll_listing_row(row)

    def test_page_fields_not_tracked(self):
        r = page_result(self.html)
        self.assertNotIn("page_html", r.tracked_values())
        self.assertNotIn("page_text", r.tracked_values())
        self.assertNotIn("nights", r.tracked_values())
        self.assertFalse({"page_html", "page_text", "nights"} & set(TRACKED_FIELDS))
        self.assertEqual(ScrapeResult(available=True), ScrapeResult(available=True, page_html="x"))


if __name__ == "__main__":
    unittest.main()
