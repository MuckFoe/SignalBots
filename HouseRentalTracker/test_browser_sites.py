"""fewo-direkt prices through the page reader, at spec 015's pace (browser_sites)."""
from __future__ import annotations

import os
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import browser_sites
import page_tiers
from page_reader_client import LoadResult
from poller import Poller
from scrape_types import ScrapeResult
from storage import Storage

HERE = Path(__file__).parent / "testdata" / "fewo_direkt"
FREE = (HERE / "free.txt").read_text()
NO_CHECK_IN = (HERE / "no_check_in.txt").read_text()
URL = "https://www.fewo-direkt.de/ferienwohnung-ferienhaus/p11203372"
SCOPE = "group:g"
ENV = {"PAGE_READER_URL": "http://mini:8765", "PAGE_READER_TOKEN": "t"}


def berlin(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2027, 1, day, hour, minute, tzinfo=page_tiers.BERLIN).astimezone(timezone.utc)


class ParserTest(unittest.TestCase):
    site = browser_sites.FewoDirekt()

    def test_free_with_total(self):
        answer = self.site.read_text(FREE, date(2027, 7, 3), 7)
        self.assertEqual((answer.state, answer.outcome, answer.total_price), ("free", "answered", 4228))

    def test_no_check_in_is_not_free(self):
        answer = self.site.read_text(NO_CHECK_IN, date(2027, 8, 21), 14)
        self.assertEqual((answer.state, answer.outcome, answer.total_price), ("not_free", "answered", None))

    def test_price_for_other_nights_is_not_taken(self):
        answer = self.site.read_text(FREE, date(2027, 7, 3), 14)
        self.assertEqual((answer.state, answer.total_price), ("free", None))

    def test_page_without_wording_is_unclear(self):
        self.assertEqual(self.site.read_text("Zum Hauptinhalt springen\nAnmelden", date(2027, 7, 3), 7).outcome,
                         "unclear")

    def test_house_facts(self):
        self.assertEqual(self.site.facts(FREE), {"guests_max": 12, "bedrooms": 6, "bathrooms": 4})

    def test_dated_link(self):
        link, wait_for = self.site.page_request(URL + "?foo=1", date(2027, 7, 3), 7, 10)
        self.assertEqual(link, URL + "?chkin=2027-07-03&chkout=2027-07-10&adults=10")
        self.assertIn("Deine Daten sind verfügbar", wait_for)

    def test_only_fewo_direkt(self):
        self.assertIsNotNone(browser_sites.site_for(URL))
        self.assertIsNone(browser_sites.site_for("https://www.casamundo.de/rental/abc"))


class StaticRegistry:
    """The plain page read: name and nothing about price (as fewo-direkt's plain page)."""

    def scrape(self, url, check_in, check_out, guests, adapter_id=None, scope_id=None):
        return ScrapeResult(title="Almhütte mit Sauna", nights=(check_out - check_in).days)


class FakeReader:
    def __init__(self, text=FREE, outcome="ok"):
        self.text, self.outcome, self.calls = text, outcome, []

    def __call__(self, url, wait_for, browser):
        self.calls.append((url, browser))
        return LoadResult(self.outcome, self.text if self.outcome == "ok" else "", None)


class LoaderTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = mock.patch.dict(os.environ, ENV)
        env.start()
        self.addCleanup(env.stop)
        self.storage = Storage(os.path.join(tmp.name, "r.db"))
        self.poller = Poller(self.storage, StaticRegistry(), today=lambda: date(2027, 1, 4))
        self.reports = []
        self.reader = FakeReader()

    def add(self, scope=SCOPE, label="Almhütte", check_in=date(2027, 7, 3), nights=7, guests=10):
        result, dm, dk = self.poller.initial_scrape(scope, URL, "json_ld", check_in,
                                                    check_in + timedelta(days=nights), guests)
        self.storage.add_listing(scope, label, URL, "json_ld", check_in, check_in + timedelta(days=nights),
                                 guests, result, dm, dk)
        return result

    def tick(self, now):
        return browser_sites.tick(self.storage, self.poller, now,
                                  lambda outcomes, asked, first: self.reports.append((outcomes, list(asked))),
                                  load=self.reader)

    def row(self, scope=SCOPE):
        return self.storage.list_listings(scope)[0]

    def test_add_has_no_price_yet(self):
        result = self.add()
        self.assertTrue(result.price_later)
        self.assertIsNone(result.total_price)

    def test_first_read_tells_the_price_once(self):
        self.add()
        self.assertEqual(self.tick(berlin(4, 10)), 1)
        self.assertEqual(self.reader.calls, [(URL + "?chkin=2027-07-03&chkout=2027-07-10&adults=10", "ordinary")])
        (outcomes, asked), = self.reports
        self.assertTrue(outcomes[0].changed)
        self.assertTrue(outcomes[0].first_read)
        row = self.row()
        self.assertEqual((row["total_price"], row["price_per_night"], row["available"]), (4228, 604, 1))
        self.assertEqual(row["guests_max"], 12)

    def test_at_most_one_load_an_hour_and_not_at_night(self):
        self.add()
        self.add(label="Zweite Woche", check_in=date(2027, 7, 10))
        self.tick(berlin(4, 10))
        self.assertEqual(self.tick(berlin(4, 10, 40)), 0)
        self.assertEqual(self.tick(berlin(4, 11, 0)), 1)
        self.assertEqual(len(self.reader.calls), 2)
        self.assertEqual(self.tick(berlin(5, 3)), 0)  # 03:00 is outside 07:00-23:00

    def test_fresh_answer_is_not_read_again_the_same_day(self):
        self.add()
        self.tick(berlin(4, 10))
        self.assertEqual(self.tick(berlin(4, 15)), 0)
        self.assertEqual(self.tick(berlin(5, 7)), 1)  # 21 h later: due again

    def test_two_chats_with_the_same_stay_share_one_load(self):
        self.add()
        self.add(scope="group:h")
        self.tick(berlin(4, 10))
        self.assertEqual(len(self.reader.calls), 1)
        self.assertEqual({o[0]["scope_id"] for o in self.reports[0][0] if o.changed}, {SCOPE, "group:h"})

    def test_nightly_check_keeps_the_answer_and_finds_no_change(self):
        self.add()
        self.tick(berlin(4, 10))
        changed, result = self.poller.poll_listing_row(self.row())
        self.assertFalse(changed)
        self.assertEqual(result.total_price, 4228)

    def test_booked_after_the_first_read_is_one_change(self):
        self.add()
        self.tick(berlin(4, 10))
        self.reader.text = NO_CHECK_IN.replace("p11203372", "p11203372")
        self.tick(berlin(5, 8))
        outcomes, _ = self.reports[-1]
        self.assertTrue(outcomes[0].changed)
        self.assertFalse(getattr(outcomes[0], "first_read", False))
        self.assertEqual(self.row()["available"], 0)

    def test_refused_switches_to_last_resort_at_the_next_check_and_keeps_values(self):
        self.add()
        self.tick(berlin(4, 10))
        self.reader.outcome = "refused"
        self.tick(berlin(5, 8))
        self.assertEqual(self.row()["total_price"], 4228)  # nothing changed for the chat
        self.assertEqual(len(self.reports), 1)
        self.reader.outcome = "ok"
        self.assertEqual(self.tick(berlin(5, 9)), 1)
        self.assertEqual(self.reader.calls[-1][1], "last_resort")

    def test_asked_stay_goes_first_and_the_chat_gets_the_answer(self):
        self.add()
        self.add(scope="group:h", label="Andere", check_in=date(2027, 7, 24))
        self.tick(berlin(4, 10))   # reads the first-added stay (both never read: earliest check-in)
        self.assertEqual(browser_sites.ask(self.storage, self.poller, self.row(SCOPE), SCOPE, berlin(4, 12)), "later")
        self.tick(berlin(4, 12))   # "Andere" was never read, but the asked stay goes first
        outcomes, asked = self.reports[-1]
        self.assertEqual(asked, [SCOPE])
        self.assertIn("chkin=2027-07-03", self.reader.calls[-1][0])

    def test_fresh_answer_needs_no_new_read_when_asked(self):
        self.add()
        self.tick(berlin(4, 10))
        self.assertIsNone(browser_sites.ask(self.storage, self.poller, self.row(), SCOPE, berlin(4, 10, 30)))

    def test_paused_site_loads_nothing_and_says_so(self):
        self.add()
        self.storage.update_site_state("fewo-direkt.de", paused_at=berlin(4, 9).isoformat())
        self.assertEqual(self.tick(berlin(4, 10)), 0)
        self.assertEqual(browser_sites.ask(self.storage, self.poller, self.row(), SCOPE, berlin(4, 10)), "paused")
        self.assertEqual(self.reader.calls, [])

    def test_stale_answer_is_a_failed_read(self):
        self.add()
        self.tick(berlin(4, 10))
        result = ScrapeResult()
        browser_sites.apply_answer(self.storage, URL, date(2027, 7, 3), date(2027, 7, 10), 10, result,
                                   berlin(7, 11))
        self.assertTrue(result.read_failed)

    def test_off_without_settings(self):
        self.add()
        with mock.patch.dict(os.environ, {"PAGE_READER_URL": ""}):
            self.assertEqual(self.tick(berlin(4, 10)), 0)
            result = ScrapeResult(total_price=5.0)
            browser_sites.apply_answer(self.storage, URL, date(2027, 7, 3), date(2027, 7, 10), 10, result,
                                       berlin(4, 10))
            self.assertEqual(result.total_price, 5.0)  # as before: the plain page read alone

    def test_past_stays_are_not_read(self):
        self.add(check_in=date(2027, 1, 2), nights=3)
        self.assertEqual(self.tick(berlin(4, 10)), 0)


if __name__ == "__main__":
    unittest.main()
