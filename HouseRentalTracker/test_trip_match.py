"""Spec 014 FR23 (task 21): trip names fall back to an LLM pick when the usual match fails."""
from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import unittest
from unittest import mock

import action_plan
import llm_extract
import trip_match
import trip_parse as tp
import trip_store as ts
from commands import handle_command
from free_text import Intent
from poller import Poller
from scrape_types import ScrapeResult
from scrapers import ScraperRegistry
from storage import Storage

ANNA = "+491700000001"
SCOPE = f"dm:{ANNA}"


class FakeLlm:
    def __init__(self, answer=None, error=None):
        self.answer = answer
        self.error = error
        self.calls = 0
        self.prompts = []

    def complete(self, messages):
        self.calls += 1
        self.prompts.append(messages)
        if self.error:
            raise self.error
        return json.dumps(self.answer) if isinstance(self.answer, dict) else self.answer


class PickTest(unittest.TestCase):
    def tearDown(self):
        llm_extract.set_client(None)

    def use(self, llm):
        llm_extract.set_client(llm)
        return llm

    def test_pick_in_list(self):
        llm = self.use(FakeLlm({"trip": "2027-Familie"}))
        self.assertEqual(trip_match.pick("2027 Familie", ["Skiing", "2027-Familie"]), "2027-Familie")
        self.assertEqual(llm.calls, 1)
        self.assertIn("2027-Familie", llm.prompts[0][1]["content"])

    def test_pick_not_in_list_none(self):
        self.use(FakeLlm({"trip": "Beach"}))
        self.assertIsNone(trip_match.pick("2027 Familie", ["Skiing", "2027-Familie"]))

    def test_null_several_error_garbage(self):
        for llm in (FakeLlm({"trip": None}), FakeLlm({"trip": ["Skiing", "2027-Familie"]}),
                    FakeLlm(error=RuntimeError("down")), FakeLlm("not json"), FakeLlm(None)):
            self.use(llm)
            self.assertIsNone(trip_match.pick("x", ["Skiing", "2027-Familie"]))

    def test_no_client_none(self):
        with mock.patch.dict(os.environ, {"RENTAL_LLM_ENABLED": ""}):
            self.assertIsNone(trip_match.pick("2027 Familie", ["2027-Familie"]))

    def test_no_trips_no_call(self):
        llm = self.use(FakeLlm({"trip": "x"}))
        self.assertIsNone(trip_match.pick("x", []))
        self.assertEqual(llm.calls, 0)


class StoreAndParseTest(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        ts.ensure_schema(self.conn)
        self.addCleanup(self.conn.close)
        self.addCleanup(llm_extract.set_client, None)
        ts.create_trip(self.conn, SCOPE, "2027-Familie")
        ts.create_trip(self.conn, SCOPE, "Skiing")

    def test_resolve_falls_back_to_llm(self):
        for text in ("2027 Familie", "familie 2027"):
            llm_extract.set_client(FakeLlm({"trip": "2027-Familie"}))
            t = ts.resolve_trip(self.conn, SCOPE, text)
            self.assertIsInstance(t, ts.Trip, text)
            self.assertEqual(t.name, "2027-Familie")

    def test_exact_match_no_llm_call(self):
        llm = FakeLlm({"trip": "Skiing"})
        llm_extract.set_client(llm)
        self.assertEqual(ts.resolve_trip(self.conn, SCOPE, " 2027-familie ").name, "2027-Familie")
        self.assertEqual(llm.calls, 0)

    def test_no_llm_unknown(self):
        with mock.patch.dict(os.environ, {"RENTAL_LLM_ENABLED": ""}):
            self.assertIsInstance(ts.resolve_trip(self.conn, SCOPE, "2027 Familie"), ts.Unknown)

    def test_pick_not_in_list_unknown(self):
        llm_extract.set_client(FakeLlm({"trip": "Beach"}))
        self.assertIsInstance(ts.resolve_trip(self.conn, SCOPE, "2027 Familie"), ts.Unknown)

    def test_no_trips_no_llm_call(self):
        llm = FakeLlm({"trip": "Skiing"})
        llm_extract.set_client(llm)
        self.assertIsInstance(ts.resolve_trip(self.conn, "other", "Skiing"), ts.Unknown)
        self.assertEqual(llm.calls, 0)

    def test_create_and_rename_stay_exact(self):
        llm = FakeLlm({"trip": "Skiing"})
        llm_extract.set_client(llm)
        self.assertIsInstance(ts.create_trip(self.conn, SCOPE, "Skiing 2028"), ts.Trip)
        self.assertEqual(llm.calls, 0)

    def test_short_command_uses_llm(self):
        names = ["Skiing", "2027-Familie"]
        llm_extract.set_client(FakeLlm({"trip": "2027-Familie"}))
        self.assertEqual(tp.parse_trip_command("settings 2027 Familie", names, ["1"]), tp.TripSettings(trip="2027-Familie"))
        llm_extract.set_client(FakeLlm({"trip": "2027-Familie"}))
        self.assertEqual(tp.parse_trip_command("trip familie 2027 need sauna", names, ["1"]),
                         tp.TripRequire(trip="2027-Familie", name="sauna", condition=None))
        llm_extract.set_client(FakeLlm({"trip": "2027-Familie"}))
        out = tp.parse_trip_command("trip add 1 2027 Familie", names, ["1"])
        self.assertEqual(out, tp.TripAssign(listing="1", trips=["2027-Familie"]))

    def test_short_command_exact_no_call_and_no_llm_unknown(self):
        names = ["Skiing", "2027-Familie"]
        llm = FakeLlm({"trip": "Skiing"})
        llm_extract.set_client(llm)
        self.assertEqual(tp.parse_trip_command("check skiing", names, ["1"]), tp.TripCheck(trip="Skiing"))
        self.assertEqual(llm.calls, 0)
        llm_extract.set_client(None)
        with mock.patch.dict(os.environ, {"RENTAL_LLM_ENABLED": ""}):
            out = tp.parse_trip_command("settings 2027 Familie", names, ["1"])
        self.assertIsInstance(out, tp.Clarify)
        self.assertEqual(out.reason, "unknown")

    def test_short_command_at_most_one_llm_call(self):
        names = ["Skiing", "2027-Familie"]
        for text in ("trip familie 2027 need drop zone need sauna",   # three need/drop split points
                     "trip familie 2027 rename start dates guests 4",  # four update split points
                     "trip move 1 a to b to c",                       # two move separators, no exact side
                     "trip add 1 a, b, c"):                           # three unknown trips
            llm = FakeLlm({"trip": None})
            llm_extract.set_client(llm)
            out = tp.parse_trip_command(text, names, ["1"])
            self.assertIsInstance(out, tp.Clarify, text)
            self.assertEqual(llm.calls, 1, text)

    def test_one_call_picks_the_first_failing_split(self):
        llm = FakeLlm({"trip": "2027-Familie"})
        llm_extract.set_client(llm)
        out = tp.parse_trip_command("trip move 1 skiing to familie 2027", ["Skiing", "2027-Familie"], ["1"])
        self.assertEqual(out, tp.TripMove(listing="1", source="Skiing", target="2027-Familie"))
        self.assertEqual(llm.calls, 1)

    def test_short_create_never_asks(self):
        llm = FakeLlm({"trip": "Skiing"})
        llm_extract.set_client(llm)
        out = tp.parse_trip_command("trip new Skiing 2028", ["Skiing"], ["1"])
        self.assertIsInstance(out, tp.TripCreate)
        self.assertEqual(llm.calls, 0)


class ActionPlanTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.storage = Storage(os.path.join(self.tmp.name, "r.db"))
        self.addCleanup(llm_extract.set_client, None)
        with self.storage._connect() as conn:
            ts.ensure_schema(conn)
            ts.create_trip(conn, SCOPE, "2027-Familie")

    def test_existing_trip_via_llm(self):
        llm_extract.set_client(FakeLlm({"trip": "2027-Familie"}))
        steps, interpreted = action_plan.build(self.storage, SCOPE, [Intent("trip_show", trip="familie 2027")])
        self.assertEqual(steps[0].trip, "2027-Familie")
        self.assertTrue(interpreted)

    def test_still_creates_when_llm_names_none(self):
        llm_extract.set_client(FakeLlm({"trip": None}))
        steps, _ = action_plan.build(self.storage, SCOPE,
                                     [Intent("trip_assign", listing_ref="1", trips=("Summer 2028",))])
        self.assertEqual([s.kind for s in steps], ["trip_new", "trip_assign"])
        self.assertEqual(steps[0].trip, "Summer 2028")


class CommandTest(unittest.TestCase):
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
        self.addCleanup(llm_extract.set_client, None)
        self.storage.set_language(SCOPE, "en")

    def say(self, msg):
        r = handle_command(self.storage, self.registry, self.poller, msg, ANNA, SCOPE, None)
        return "\n".join(r) if isinstance(r, list) else str(r)

    def names(self):
        with self.storage._connect() as conn:
            return sorted(s.trip.name for s in ts.list_trips(conn, SCOPE))

    def test_new_trip_not_taken_as_existing(self):
        self.say("trip new Summer 2027")
        llm = FakeLlm({"trip": "Summer 2027"})
        llm_extract.set_client(llm)
        self.say("trip new Summer 2028")
        self.assertEqual(self.names(), ["Summer 2027", "Summer 2028"])
        self.assertEqual(llm.calls, 0)

    def test_delete_via_llm(self):
        self.say("trip new 2027-Familie")
        self.say("trip new Skiing")
        llm_extract.set_client(FakeLlm({"trip": "2027-Familie"}))
        out = self.say("trip delete familie 2027")
        self.assertIn('Delete trip "2027-Familie"?', out)
        self.say("yes")
        self.assertEqual(self.names(), ["Skiing"])


if __name__ == "__main__":
    unittest.main()
