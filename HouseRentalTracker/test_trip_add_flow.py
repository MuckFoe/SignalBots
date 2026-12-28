"""Spec 013 task 8: add-listing flow with trips (FR9, FR10, FR12)."""
from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
from datetime import date, datetime, timedelta
from unittest import mock

import trip_handlers as th
import trip_store as ts
from commands import handle_command
from poller import Poller
from scrape_types import ScrapeResult
from scrapers import ScraperRegistry
from storage import Storage
from trip_parse import TripAnswer

ANNA = "+491700000001"
SCOPE = f"dm:{ANNA}"
URL = "https://www.airbnb.com/rooms/123"
URL2 = "https://www.booking.com/hotel/de/x.html"


class AddFlowTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, "r.db")
        self.storage = Storage(self.path)
        self.registry = ScraperRegistry()
        self.poller = Poller(self.storage, self.registry)
        env = mock.patch.dict(os.environ, {"BOT_REGISTRY": "", "BOT_INSTANCE_ID": "default"})
        env.start()
        self.addCleanup(env.stop)
        p = mock.patch.object(Poller, "initial_scrape",
                              return_value=(ScrapeResult(available=True, total_price=100.0), None, None))
        p.start()
        self.addCleanup(p.stop)
        self.conn = sqlite3.connect(self.path)
        self.conn.row_factory = sqlite3.Row
        ts.ensure_schema(self.conn)
        self.addCleanup(self.conn.close)

    def say(self, msg, lang_scope=SCOPE):
        r = handle_command(self.storage, self.registry, self.poller, msg, ANNA, lang_scope, None)
        return "\n".join(r) if isinstance(r, list) else str(r)

    def trip(self, name):
        return ts.create_trip(self.conn, SCOPE, name)

    def full_add(self, prefix, url=URL):
        self.say(f"{prefix} {url} 2027-07-01 2027-07-08 2")
        return self.say("yes")

    def listing_id(self, n=1):
        return self.storage.list_listings(SCOPE)[n - 1]["id"]

    # FR12
    def test_no_trips_reply_is_unchanged(self):
        reply = self.full_add("add")
        self.assertEqual(reply, "✅ Rental added: airbnb.com.")
        self.assertIsNone(ts.get_pending_question(self.conn, SCOPE))

    # FR10
    def test_trip_named_assigns_and_asks_nothing(self):
        t = self.trip("Skiing")
        reply = self.full_add("track this for skiing")
        self.assertIn("Skiing", reply)
        self.assertNotIn("?", reply)
        self.assertEqual([x.id for x in ts.trips_of(self.conn, SCOPE, self.listing_id())], [t.id])
        self.assertIsNone(ts.get_pending_question(self.conn, SCOPE))

    def test_german_for_trip_named(self):
        t = self.trip("Skifahren")
        reply = self.full_add("add für Skifahren")
        self.assertIn("Skifahren", reply)
        self.assertEqual([x.id for x in ts.trips_of(self.conn, SCOPE, self.listing_id())], [t.id])

    def test_unknown_trip_asks_and_adds_nothing(self):
        self.trip("Skiing")
        reply = self.say(f"track this for beach {URL} 2027-07-01 2027-07-08 2")
        self.assertIn("beach", reply)
        self.assertIn("Skiing", reply)
        self.assertEqual(self.storage.list_listings(SCOPE), [])
        self.assertIsNone(self.storage.get_pending_listing_add(SCOPE, ANNA))

    # FR9
    def test_no_trip_named_asks_and_writes_pending(self):
        self.trip("Skiing")
        reply = self.full_add("add")
        self.assertTrue(reply.startswith("✅ Rental added: airbnb.com."))
        self.assertIn("Skiing", reply)
        self.assertIn("?", reply)
        self.assertEqual(ts.get_pending_question(self.conn, SCOPE)[0], self.listing_id())
        self.assertEqual(ts.trips_of(self.conn, SCOPE, self.listing_id()), [])

    def test_answer_assigns_and_none_clears(self):
        t = self.trip("Skiing")
        self.full_add("add")
        out = th.trip_answer(self.storage, SCOPE, TripAnswer(trips=["skiing"]), "en")
        self.assertIn("Skiing", out)
        self.assertEqual([x.id for x in ts.trips_of(self.conn, SCOPE, self.listing_id())], [t.id])
        self.assertIsNone(ts.get_pending_question(self.conn, SCOPE))

    def test_none_answer_clears(self):
        self.trip("Skiing")
        self.full_add("add")
        out = th.trip_answer(self.storage, SCOPE, TripAnswer(trips=None), "en")
        self.assertTrue(out)
        self.assertIsNone(ts.get_pending_question(self.conn, SCOPE))
        self.assertEqual(ts.trips_of(self.conn, SCOPE, self.listing_id()), [])

    def test_unknown_answer_keeps_question(self):
        self.trip("Skiing")
        self.full_add("add")
        out = th.trip_answer(self.storage, SCOPE, TripAnswer(trips=["beach"]), "en")
        self.assertIn("beach", out)
        self.assertIsNotNone(ts.get_pending_question(self.conn, SCOPE))

    def test_answer_without_pending_is_silent(self):
        self.trip("Skiing")
        self.assertEqual(th.trip_answer(self.storage, SCOPE, TripAnswer(trips=["skiing"]), "en"), "")

    def test_lapses_after_24h_silently(self):
        self.trip("Skiing")
        self.full_add("add")
        later = datetime.now() + timedelta(hours=25)
        self.assertEqual(th.trip_answer(self.storage, SCOPE, TripAnswer(trips=["skiing"]), "en", now=later), "")
        self.assertIsNone(ts.get_pending_question(self.conn, SCOPE))
        self.assertEqual(ts.trips_of(self.conn, SCOPE, self.listing_id()), [])

    def test_expire_helper(self):
        self.trip("Skiing")
        self.full_add("add")
        th.expire_pending_question(self.storage, SCOPE, now=datetime.now() + timedelta(hours=25))
        self.assertIsNone(ts.get_pending_question(self.conn, SCOPE))

    def test_next_add_replaces_question(self):
        self.trip("Skiing")
        self.full_add("add")
        self.full_add("add", URL2)
        pend = ts.get_pending_question(self.conn, SCOPE)
        self.assertEqual(pend[0], self.listing_id(2))


if __name__ == "__main__":
    unittest.main()
