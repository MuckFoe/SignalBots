"""Spec 013 task 9: trip commands through handle_command (FR12, FR13, FR14, FR20)."""
from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
from unittest import mock

import trip_store as ts
from commands import handle_command
from poller import Poller
from scrape_types import ScrapeResult
from scrapers import ScraperRegistry
from storage import Storage

ANNA = "+491700000001"
SCOPE = f"dm:{ANNA}"
URL = "https://www.airbnb.com/rooms/123"


class TripCommandsTest(unittest.TestCase):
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
        title = mock.patch("listing_name.fetch_title", return_value=None)  # no page title: the host stays the name
        title.start()
        self.addCleanup(title.stop)
        self.conn = sqlite3.connect(self.path)
        self.conn.row_factory = sqlite3.Row
        ts.ensure_schema(self.conn)
        self.addCleanup(self.conn.close)

    def say(self, msg, lang=None):
        if lang:
            self.storage.set_language(SCOPE, lang)
        r = handle_command(self.storage, self.registry, self.poller, msg, ANNA, SCOPE, None)
        return "\n".join(r) if isinstance(r, list) else str(r)

    def add_listing(self):
        self.say(f"add {URL} 2027-07-01 2027-07-08 2")
        self.say("yes")

    def test_create_and_list_trips(self):
        self.say("trip new Skiing 14.-21.2.2027 4 guests", "en")
        self.assertEqual([t.trip.name for t in ts.list_trips(self.conn, SCOPE)], ["Skiing"])
        self.assertIn("Skiing", self.say("trips"))

    def test_german_create(self):
        out = self.say("neue Reise Skifahren", "de")
        self.assertIn("Skifahren", out)
        self.assertEqual(len(ts.list_trips(self.conn, SCOPE)), 1)

    def test_list_trip_gives_per_trip_list(self):
        self.say("trip new Skiing", "en")
        self.say("trip new Beach")
        self.add_listing()
        self.say("trip add 1 skiing")
        out = self.say("list skiing")
        self.assertIn("Skiing", out)
        self.assertIn("airbnb.com", out)
        self.assertNotIn("Beach", out)

    def test_plain_list_grouped_with_trips(self):
        self.say("trip new Skiing", "en")
        self.add_listing()
        self.say("trip add 1 skiing")
        self.assertIn("Skiing", self.say("list"))
        self.assertIn("Skiing", self.say("liste"))

    def test_plain_list_unchanged_without_trips(self):
        self.say("hi", "en")
        self.add_listing()
        from commands import _format_overview
        self.assertTrue(self.say("list").startswith(_format_overview(self.storage, SCOPE, "en")))

    def test_trip_delete_needs_confirmation(self):
        self.say("trip new Skiing", "en")
        out = self.say("trip delete skiing")
        self.assertEqual(len(ts.list_trips(self.conn, SCOPE)), 1)
        self.assertTrue(out)
        self.say("yes")
        self.assertEqual(len(ts.list_trips(self.conn, SCOPE)), 0)

    def test_trip_delete_answer_no_keeps(self):
        self.say("trip new Skiing", "en")
        self.say("trip delete skiing")
        self.say("no")
        self.assertEqual(len(ts.list_trips(self.conn, SCOPE)), 1)

    def test_pending_delete_other_message_is_handled_normally(self):
        self.say("trip new Skiing", "en")
        self.say("trip delete skiing")
        out = self.say("help")
        self.assertIn("add", out.lower())
        self.assertEqual(len(ts.list_trips(self.conn, SCOPE)), 1)

    def test_trip_remove_does_not_hit_remove_label(self):
        self.say("trip new Skiing", "en")
        self.add_listing()
        self.say("trip add 1 skiing")
        self.say("trip remove 1 skiing")
        self.assertEqual(len(self.storage.list_listings(SCOPE)), 1)
        self.assertEqual(ts.trips_of(self.conn, SCOPE, self.storage.list_listings(SCOPE)[0]["id"]), [])

    def test_remove_label_still_works(self):
        self.say("hi", "en")
        self.add_listing()
        self.assertIn("removed", self.say("remove airbnb.com").lower())

    def test_german_assign_follows_language(self):
        self.say("neue Reise Ski", "de")
        self.add_listing()
        out = self.say("trip zuordnen 1 ski")
        self.assertIn("Ski", out)

    def test_move_between_trips(self):
        self.say("trip new Skiing", "en")
        self.say("trip new Summer")
        self.add_listing()
        self.say("trip add 1 skiing")
        out = self.say("trip move 1 skiing to summer")
        lid = self.storage.list_listings(SCOPE)[0]["id"]
        self.assertEqual([t.name for t in ts.trips_of(self.conn, SCOPE, lid)], ["Summer"])
        self.assertIn("moved", out)
        self.assertEqual(len(self.storage.list_listings(SCOPE)), 1)

    def test_german_move(self):
        self.say("neue Reise Ski", "de")
        self.say("neue Reise Sommer")
        self.add_listing()
        self.say("trip zuordnen 1 ski")
        self.assertIn("verschoben", self.say("trip verschieben 1 ski nach sommer"))

    def test_help_mentions_move_once_there_are_trips(self):
        self.say("trip new Skiing", "en")
        self.assertIn("trip move", self.say("help"))

    def test_clarify_reply(self):
        self.say("trip new Skiing", "en")
        self.assertTrue(self.say("trip delete beach"))

    def test_help_unchanged_without_trips_and_extended_with(self):
        before = self.say("help", "en")
        self.assertNotIn("trip", before.lower())
        self.say("trip new Skiing")
        after = self.say("help")
        self.assertIn("trip", after.lower())
        self.assertTrue(after.startswith(before.rstrip()[:40]))

    def test_list_chart_keeps_working_with_trips(self):
        self.say("trip new Skiing", "en")
        self.assertNotIn("Clarify", self.say("list chart"))



if __name__ == "__main__":
    unittest.main()
