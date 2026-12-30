"""Spec 014 task 8 (FR21, NFR No extra page loads): the poller keeps the page text on every read."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from datetime import date

import listing_facts
import llm_extract
import page_store
from poller import Poller
from scrape_types import ScrapeResult
from storage import Storage

SCOPE = "group:g"
TODAY = date(2026, 12, 28)
OLD_HTML = "<html><body><h1>Haus am See</h1><p>Sauna, Skiraum. Keine Haustiere.</p></body></html>"
NEW_HTML = "<html><body><h1>Haus am See</h1><p>Sauna, Skiraum, Kamin. Haustiere erlaubt.</p></body></html>"


class FakeLlm:
    def __init__(self, reply):
        self.reply = reply

    def complete(self, messages):
        return self.reply


class CountingRegistry:
    def __init__(self, result):
        self.result = result
        self.calls = 0

    def scrape(self, *args, **kwargs):
        self.calls += 1
        return self.result


def page_result(html, **kw):
    r = ScrapeResult(available=True, price_per_night=100.0, **kw)
    r.page_html = html
    r.page_text = llm_extract.page_text(html)
    return r


class KeepPageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.storage = Storage(os.path.join(self.tmp.name, "r.db"))
        with self.storage._connect() as conn:
            listing_facts.ensure_schema(conn)
            page_store.ensure_schema(conn)
            conn.commit()
        self.addCleanup(llm_extract.set_client, None)
        llm_extract.set_client(FakeLlm(json.dumps({"amenity:sauna": True, "amenity:ski_room": True})))
        self.registry = CountingRegistry(page_result(OLD_HTML))
        self.poller = Poller(self.storage, self.registry, today=lambda: TODAY)

    def add(self):
        result, dm, dk = self.poller.initial_scrape(
            SCOPE, "https://x", "json_ld", date(2027, 1, 1), date(2027, 1, 8), 4)
        self.assertTrue(self.storage.add_listing(
            SCOPE, "house", "https://x", "json_ld", date(2027, 1, 1), date(2027, 1, 8), 4, result, dm, dk))
        self.poller.record_page_facts(SCOPE, "house", result)
        return self.storage.list_listings(SCOPE)[0]

    def kept(self, row):
        with self.storage._connect() as conn:
            return page_store.get(conn, SCOPE, row["id"])

    def test_add_keeps_text_and_no_html(self):
        row = self.add()
        kept = self.kept(row)
        self.assertIsNotNone(kept)
        self.assertEqual(kept.text, llm_extract.page_text(OLD_HTML).strip())
        self.assertIn("Skiraum", kept.text)
        self.assertNotIn("<", kept.text)
        self.assertEqual(self.registry.calls, 1)

    def test_nightly_read_replaces_text(self):
        row = self.add()
        self.registry.result = page_result(NEW_HTML)
        self.poller.poll_all()
        kept = self.kept(row)
        self.assertIn("Kamin", kept.text)
        self.assertEqual(kept.text, llm_extract.page_text(NEW_HTML).strip())
        self.assertEqual(self.registry.calls, 2)

    def test_text_kept_even_without_facts(self):
        row = self.add()
        llm_extract.set_client(FakeLlm(None))
        self.registry.result = page_result(NEW_HTML)
        self.poller.poll_listing_row(row)
        self.assertIn("Kamin", self.kept(row).text)

    def test_failed_read_keeps_old_text(self):
        row = self.add()
        before = self.kept(row)
        for res in (ScrapeResult(error="boom"),
                    ScrapeResult(fallback_failed=True, page_html=NEW_HTML, page_text="Kamin"),
                    ScrapeResult(available=True)):
            self.registry.result = res
            self.poller.poll_listing_row(row)
            self.assertEqual(self.kept(row), before)

    def test_no_extra_scrape_per_poll(self):
        self.add()
        for n in range(3):
            self.registry.result = page_result(NEW_HTML if n % 2 else OLD_HTML)
            self.poller.poll_all()
        self.assertEqual(self.registry.calls, 4)



# --- task 14: nightly change alerts (FR15, FR22, NFR No extra page loads) ---------------------

import importlib
import sys
from unittest import mock

import requirement_check
import requirement_store
import trip_store
from requirement_parse import parse_condition

SAUNA_HTML = "<html><body><h1>Haus 2</h1><p>Sauna im Keller.</p></body></html>"
NO_SAUNA_HTML = "<html><body><h1>Haus 2</h1><p>3 Schlafzimmer, Skiraum im Keller.</p></body></html>"


class RoutingLlm:
    """Page-fact extraction gets ``facts``; requirement questions get ``verdict``; counts questions."""

    def __init__(self, facts, verdict=None):
        self.facts = facts
        self.verdict = verdict or {"verdict": "not_stated", "quote": None}
        self.questions = 0

    def complete(self, messages):
        if messages[-1]["content"].startswith("Question:"):
            self.questions += 1
            return json.dumps(self.verdict)
        return json.dumps(self.facts)


class UrlRegistry:
    """Returns ``results[url]``; records every scrape."""

    def __init__(self, results):
        self.results = results
        self.calls = 0

    def scrape(self, url, *args, **kwargs):
        self.calls += 1
        return self.results[url]


class AfterPollTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.storage = Storage(os.path.join(self.tmp.name, "r.db"))
        self.addCleanup(llm_extract.set_client, None)
        self.llm = RoutingLlm({"amenity:sauna": True})
        llm_extract.set_client(self.llm)
        self.registry = UrlRegistry({})
        self.poller = Poller(self.storage, self.registry, today=lambda: TODAY)
        with self.storage._connect() as conn:
            listing_facts.ensure_schema(conn)
            requirement_store.ensure_schema(conn)
            conn.commit()
        mock.patch("requests.get", side_effect=AssertionError("network")).start()
        mock.patch("requests.post", side_effect=AssertionError("network")).start()
        self.addCleanup(mock.patch.stopall)
        with self.storage._connect() as conn:
            self.trip = trip_store.create_trip(conn, SCOPE, "Skiing", date(2027, 2, 1), date(2027, 2, 8))

    def house(self, label, html, price):
        url = f"https://x/{label}"
        self.registry.results[url] = self._result(html, price)
        result, dm, dk = self.poller.initial_scrape(
            SCOPE, url, "json_ld", date(2027, 2, 1), date(2027, 2, 8), 4)
        self.assertTrue(self.storage.add_listing(
            SCOPE, label, url, "json_ld", date(2027, 2, 1), date(2027, 2, 8), 4, result, dm, dk))
        self.poller.record_page_facts(SCOPE, label, result)
        row = self.storage._find_listing(SCOPE, label)
        with self.storage._connect() as conn:
            trip_store.add_to_trips(conn, SCOPE, row["id"], [self.trip.id])
        return row

    @staticmethod
    def _result(html, price):
        r = ScrapeResult(available=True, price_per_night=price, currency="EUR")
        r.page_html = html
        r.page_text = llm_extract.page_text(html)
        return r

    def need(self, name, condition=None):
        with self.storage._connect() as conn:
            return requirement_store.put(conn, SCOPE, self.trip.id, name,
                                         parse_condition(name, condition, "en"))[0]

    def night(self):
        outcomes = self.poller.poll_all()
        return requirement_check.after_poll(self.storage, outcomes)

    def stored(self, row):
        with self.storage._connect() as conn:
            return requirement_store.get_results(conn, SCOPE, self.trip.id, row["id"])

    def test_price_change_alerts_once(self):
        row = self.house("Chalet", OLD_HTML, 380.0)
        req = self.need("price per night", "at most 400 €")
        self.assertEqual(self.night(), [])  # first result: saved silently
        self.assertEqual(self.stored(row)[f"req:{req.id}"], ("met", "380 €"))
        self.registry.results[row["url"]] = self._result(OLD_HTML, 420.0)
        messages = self.night()
        self.assertEqual(len(messages), 1)
        scope, text = messages[0]
        self.assertEqual(scope, SCOPE)
        self.assertIn("House 1", text)
        self.assertIn("Chalet", text)
        self.assertIn("Skiing", text)
        self.assertIn("price per night", text)
        self.assertIn("380", text)
        self.assertIn("420", text)
        self.assertEqual(self.stored(row)[f"req:{req.id}"], ("not_met", "420 €"))
        self.assertEqual(self.night(), [])  # 420 € again: nothing

    def test_sauna_gone_from_page_met_to_unknown(self):
        self.house("A Haus", OLD_HTML, 100.0)
        row = self.house("B Haus", SAUNA_HTML, 100.0)
        req = self.need("sauna")
        self.assertEqual(self.night(), [])
        self.assertEqual(self.stored(row)[f"req:{req.id}"][0], "met")
        self.llm.facts = {"bedrooms": 3}  # the newer page names no sauna
        self.registry.results[row["url"]] = self._result(NO_SAUNA_HTML, 100.0)
        messages = [m for _s, m in self.night()]
        self.assertEqual(len(messages), 1, messages)
        self.assertIn("House 2", messages[0])
        self.assertIn("sauna", messages[0])
        self.assertIn("met", messages[0])
        self.assertIn("unknown", messages[0])
        self.assertEqual(self.stored(row)[f"req:{req.id}"][0], "unknown")

    def test_llm_asked_only_when_text_changed(self):
        row = self.house("Chalet", OLD_HTML, 100.0)
        self.need("lake view")
        self.night()
        asked = self.llm.questions
        self.assertGreaterEqual(asked, 1)
        self.night()  # same text: the cached answer counts, no new question
        self.assertEqual(self.llm.questions, asked)
        self.registry.results[row["url"]] = self._result(NEW_HTML, 100.0)
        self.night()
        self.assertEqual(self.llm.questions, asked + 1)

    def test_no_extra_scrape(self):
        self.house("Chalet", OLD_HTML, 380.0)
        self.need("price per night", "at most 400 €")
        self.need("sauna")
        before = self.registry.calls
        self.night()
        self.registry.results["https://x/Chalet"] = self._result(NEW_HTML, 420.0)
        self.night()
        self.assertEqual(self.registry.calls, before + 2)  # one per house per poll, none from the check

    def test_failed_read_sends_nothing(self):
        row = self.house("Chalet", OLD_HTML, 380.0)
        req = self.need("price per night", "at most 400 €")
        self.night()
        self.registry.results[row["url"]] = ScrapeResult(error="boom")
        self.assertEqual(self.night(), [])
        self.assertEqual(self.stored(row)[f"req:{req.id}"], ("met", "380 €"))

    def test_trip_without_requirements_sends_nothing(self):
        row = self.house("Chalet", OLD_HTML, 380.0)
        self.night()
        self.registry.results[row["url"]] = self._result(OLD_HTML, 420.0)
        self.assertEqual(self.night(), [])


class RunPollTests(unittest.TestCase):
    """app._run_poll sends what after_poll returns through _notify_scope."""

    def test_run_poll_sends_after_poll_messages(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = {"SIGNAL_BOT_NUMBER": "+490000", "DATABASE_PATH": os.path.join(tmp.name, "app.db")}
        with mock.patch.dict(os.environ, env):
            sys.modules.pop("app", None)
            app = importlib.import_module("app")
        self.addCleanup(sys.modules.pop, "app", None)
        sent = []
        with mock.patch.object(app.poller, "poll_all", return_value=[]), \
                mock.patch.object(app, "_announce_ended_trips"), \
                mock.patch.object(app, "_notify_scope", side_effect=lambda s, m: sent.append((s, m))), \
                mock.patch.object(requirement_check, "after_poll",
                                  return_value=[(SCOPE, "House 1 no longer meets")]) as after:
            app._run_poll()
        after.assert_called_once_with(app.storage, [])
        self.assertEqual(sent, [(SCOPE, "House 1 no longer meets")])

if __name__ == "__main__":
    unittest.main()
