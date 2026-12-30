"""Bugs found by the user tests on 2026-12-30 (user_tests/BUGS.md), each pinned here."""
from __future__ import annotations

import os
import tempfile
import unittest
from datetime import date
from unittest import mock

import action_plan
import listing_facts as lf
import listing_resolver
import scrapers
from free_text import Intent
from poller import UNREADABLE_NOTICE_AFTER, Poller
from scrape_types import ScrapeResult
from storage import Storage
from utils import parse_date

SCOPE = "group:g"


class FlakyRegistry:
    """Answers like a site that can be switched off."""

    def __init__(self):
        self.down = False
        self.price = 100.0

    def scrape(self, url, check_in, check_out, guests, adapter_id=None, scope_id=None):
        if self.down:
            return ScrapeResult(error=scrapers.UNREADABLE, read_failed=True)
        return ScrapeResult(available=True, price_per_night=self.price, total_price=self.price * 7,
                            bathrooms=2, title="Haus mit Sauna", location_name="Titisee")


class SiteDownTest(unittest.TestCase):
    """Bug 1: an outage is no change, and only many failed reads in a row are told."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.storage = Storage(os.path.join(tmp.name, "r.db"))
        self.reg = FlakyRegistry()
        self.poller = Poller(self.storage, self.reg, today=lambda: date(2026, 12, 30))
        result = self.reg.scrape("u", None, None, 4)
        self.storage.add_listing(SCOPE, "Haus", "https://x.example/1", "json_ld", date(2027, 3, 1),
                                 date(2027, 3, 8), 4, result, None, None)
        self.lid = self.storage.list_listings(SCOPE)[0]["id"]

    def poll(self):
        return self.poller.poll_all()

    def row(self):
        return self.storage.list_listings(SCOPE)[0]

    def test_down_keeps_values_and_last_checked(self):
        before = self.row()
        history = len(self.storage.listing_history(SCOPE, "Haus"))
        self.reg.down = True
        out = self.poll()
        self.assertFalse(out[0].changed)
        after = self.row()
        for field in ("available", "price_per_night", "total_price", "last_checked_at", "last_changed_at"):
            self.assertEqual(after[field], before[field], field)
        self.assertEqual(len(self.storage.listing_history(SCOPE, "Haus")), history)

    def test_one_notice_after_three_failures_then_quiet(self):
        self.reg.down = True
        flags = [self.poll()[0].unreadable for _ in range(UNREADABLE_NOTICE_AFTER + 2)]
        self.assertEqual(flags, [0, 0, UNREADABLE_NOTICE_AFTER, 0, 0])

    def test_a_good_read_resets_the_count(self):
        self.reg.down = True
        self.poll()
        self.poll()
        self.reg.down = False
        self.assertFalse(self.poll()[0].unreadable)
        self.reg.down = True
        self.assertEqual([self.poll()[0].unreadable for _ in range(3)], [0, 0, UNREADABLE_NOTICE_AFTER])

    def test_back_up_with_a_new_price_is_one_change(self):
        self.reg.down = True
        self.poll()
        self.reg.down = False
        self.reg.price = 120.0
        self.assertTrue(self.poll()[0].changed)

    def test_hometogo_without_an_answer_is_a_failed_read(self):
        with mock.patch("scrapers._request_json", return_value=None), mock.patch("scrapers._request_text", return_value=None):
            result = scrapers.HomeToGoAdapter().scrape("https://www.casamundo.de/rental/abc123",
                                                       date(2027, 3, 1), date(2027, 3, 8), 4)
        self.assertTrue(result.read_failed)
        self.assertTrue(result.error)

    def test_page_that_does_not_load_is_a_failed_read(self):
        with mock.patch("scrapers._request_text", return_value=None):
            result = scrapers.JsonLdAdapter().scrape("https://x.example/1", date(2027, 3, 1), date(2027, 3, 8), 4)
        self.assertTrue(result.read_failed)


class FactsWithoutAPageTest(SiteDownTest):
    """Bug 8: what an API read brings goes into the listing file, title included as page text."""

    def test_api_read_fills_the_listing_file(self):
        self.poller.record_page_facts(SCOPE, self.lid, self.reg.scrape("u", None, None, 4))
        with self.storage._connect() as conn:
            facts = {f.fact_key: f.value for f in lf.get_file(conn, SCOPE, self.lid)}
        self.assertEqual(facts.get("bathrooms"), "2")
        self.assertEqual(facts.get("price_total"), "700")
        self.assertEqual(facts.get("location"), "Titisee")

    def test_failed_read_writes_nothing(self):
        self.reg.down = True
        self.poller.record_page_facts(SCOPE, self.lid, self.reg.scrape("u", None, None, 4))
        with self.storage._connect() as conn:
            self.assertEqual(lf.get_file(conn, SCOPE, self.lid), [])


class GermanDatesTest(unittest.TestCase):
    """Bug 11."""

    def test_forms(self):
        for text in ("2027-08-07", "2027-8-7", "7.8.2027", "07.08.2027", "7.8.27"):
            self.assertEqual(parse_date(text), date(2027, 8, 7), text)
        for text in ("31.02.2027", "7.8.", "next saturday", "2027/08/07", ""):
            self.assertIsNone(parse_date(text), text)


class HouseNumberTest(unittest.TestCase):
    """Bug 7: a house number that does not exist is not "close" to a name."""

    def test_out_of_range_number_is_ambiguous_and_never_fuzzy(self):
        rows = [{"label": "Haus am See mit Steg", "title": None, "location_name": None}]
        storage = mock.Mock()
        storage.list_listings.return_value = rows
        self.assertIsInstance(listing_resolver.resolve_listing(storage, SCOPE, "Haus 7"), listing_resolver.Ambiguous)
        self.assertIsNone(listing_resolver.fuzzy_listing(storage, SCOPE, "Haus 7"))
        self.assertIs(listing_resolver.resolve_listing(storage, SCOPE, "Haus 1"), rows[0])


class StayFromTheSentenceTest(unittest.TestCase):
    """Bug 9: the stay a free-text add names goes into the add."""

    def test_stay(self):
        self.assertEqual(action_plan._stay(Intent("add_listing", start="2027-08-07", end="2027-08-21", guests=8)),
                         " 2027-08-07 2027-08-21 8")
        self.assertEqual(action_plan._stay(Intent("add_listing", start="2027-08-07", end="2027-08-21")),
                         " 2027-08-07 2027-08-21")

    def test_no_or_wrong_stay(self):
        for intent in (Intent("add_listing"), Intent("add_listing", start="2027-08-21", end="2027-08-07"),
                       Intent("add_listing", start="soon", end="later", guests=4)):
            self.assertEqual(action_plan._stay(intent), "")


if __name__ == "__main__":
    unittest.main()
