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
        title = mock.patch("listing_name.fetch_title", return_value=None)  # no page title: the host stays the name
        title.start()
        self.addCleanup(title.stop)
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


FEWO = ("https://www.fewo-direkt.de/ferienwohnung-ferienhaus/p6110469?chkin=2027-04-04&chkout=2027-04-17"
        "&adults=8&expediaPropertyId=78070655&containsVideo=false")


class FreeTextAddTest(unittest.TestCase):
    """Spec 013 FR10: a link in free text, worded any way, starts the add with its trip."""

    say = AddFlowTest.say
    trip = AddFlowTest.trip

    def setUp(self):
        AddFlowTest.setUp(self)
        import llm_extract
        self.addCleanup(llm_extract.set_client, None)
        self.llm_extract = llm_extract

    def model_says(self, *actions):
        import json

        class Fake:
            def complete(self, messages):
                return json.dumps({"actions": list(actions)})
        self.llm_extract.set_client(Fake())

    def pending_trip_ids(self):
        th._ensure_names_table(self.conn)
        row = self.conn.execute("SELECT trip_ids FROM pending_add_trips WHERE scope_id = ?", (SCOPE,)).fetchone()
        return row[0] if row else None

    def check_started(self, reply, trip):
        pending = self.storage.get_pending_listing_add(SCOPE, ANNA)
        self.assertIsNotNone(pending, reply)
        self.assertIn("p6110469", pending["url"])
        self.assertIn("fewo-direkt.de", pending["url"])
        self.assertEqual(self.pending_trip_ids(), str(trip.id))

    def test_add_listing_kind_uses_link_from_text(self):
        t = self.trip("2027-Familie")
        # the model mangles the link: the bot must take it from the message instead
        self.model_says({"kind": "add_listing", "listing_ref": "https://broken", "trips": ["2027-Familie"]})
        reply = self.say(f"tracke folgendes haus fuer familie 2027. {FEWO}")
        self.check_started(reply, t)

    def test_assign_with_link_as_house_becomes_add(self):
        t = self.trip("2027-Familie")
        self.model_says({"kind": "trip_assign", "listing_ref": FEWO, "trips": ["2027-Familie"]})
        reply = self.say(f"tracke folgendes haus fuer familie 2027. {FEWO}")
        self.assertNotIn("nicht sicher", reply)
        self.check_started(reply, t)

    def test_add_listing_without_link_is_chatter(self):
        self.trip("Skiing")
        self.model_says({"kind": "add_listing", "trips": ["Skiing"]})
        self.say("track the nice house for skiing")
        self.assertIsNone(self.storage.get_pending_listing_add(SCOPE, ANNA))
