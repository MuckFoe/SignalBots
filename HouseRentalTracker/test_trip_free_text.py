"""Spec 013 task 10: trip intents through the shared free-text classifier (FR20, FR1, FR3, FR7, FR10)."""
from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import unittest
from datetime import date
from unittest import mock

import free_text
import llm_extract
import trip_store as ts
from commands import handle_command
from poller import Poller
from scrape_types import ScrapeResult
from scrapers import ScraperRegistry
from storage import Storage

ANNA = "+491700000001"
SCOPE = f"dm:{ANNA}"
GROUP = "grp1"


class FakeLlm:
    def __init__(self, answer=None):
        self.answer = answer
        self.calls = 0
        self.prompts = []

    def complete(self, messages):
        self.calls += 1
        self.prompts.append(messages)
        return json.dumps(self.answer) if isinstance(self.answer, dict) else self.answer


class TripFreeTextTest(unittest.TestCase):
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
        self.llm = FakeLlm()
        llm_extract.set_client(self.llm)
        self.addCleanup(llm_extract.set_client, None)
        self.storage.set_language(SCOPE, "en")

    def say(self, msg, answer=None):
        self.llm.answer = answer
        r = handle_command(self.storage, self.registry, self.poller, msg, ANNA, SCOPE, None)
        return "\n".join(r) if isinstance(r, list) else str(r)

    def add_listings(self, n=3):
        for i in range(1, n + 1):
            self.storage.add_listing(
                SCOPE, str(i), f"https://example.com/{i}", "json_ld", date(2027, 7, 1), date(2027, 7, 8), 4,
                ScrapeResult(available=True, total_price=1200.0), None, None)

    def trips(self):
        return [s.trip.name for s in ts.list_trips(self.conn, SCOPE)]

    def members(self, listing_idx):
        lid = self.storage.list_listings(SCOPE)[listing_idx - 1]["id"]
        return [t.name for t in ts.trips_of(self.conn, SCOPE, lid)]

    def test_assign_cross_language_reply_in_chat_language(self):
        self.say("trip new Summer")
        self.add_listings(3)
        self.llm.calls = 0
        out = self.say("pack Haus 3 in den Sommertrip",
                       {"kind": "trip_assign", "listing_ref": "Haus 3", "trips": ["Summer"]})
        self.assertEqual(self.members(3), ["Summer"])
        self.assertIn("Summer", out)
        self.assertNotIn("zugeordnet", out.lower())
        self.assertEqual(self.llm.calls, 1)

    def test_prompt_names_real_trips_and_listings(self):
        self.say("trip new Summer")
        self.add_listings(1)
        self.say("pack it please", {"kind": "chatter"})
        text = json.dumps(self.llm.prompts[-2])  # the last one is the FR24 question
        self.assertIn("Summer", text)
        self.assertIn("trip_assign", text)

    # open window: "sometime in 2027, but not May to July"
    def test_open_window_is_stored_and_shown_in_german(self):
        self.storage.set_language(SCOPE, "de")
        self.say("trip new Familie 2027")
        out = self.say(
            "datum fuer die trip familie 2027 soll irgendwann sein im jahr 2027 aber nicht mai juni juli",
            {"kind": "trip_change", "trip": "Familie 2027", "start": "2027-01-01", "end": "2027-12-31",
             "skip_months": [5, 6, 7]})
        trip = ts.list_trips(self.conn, SCOPE)[0].trip
        self.assertEqual((trip.start_date, trip.end_date), (None, None))
        self.assertEqual((trip.window_start, trip.window_end), (date(2027, 1, 1), date(2027, 12, 31)))
        self.assertEqual(trip.window_skip, (5, 6, 7))
        self.assertIn("ohne Mai–Juli", out)
        self.assertIn("ohne Mai–Juli", self.say("trips", None))

    def test_open_window_on_new_trip_and_exact_dates_replace_it(self):
        self.say("x", {"kind": "trip_new", "trip": "Autumn", "start": "2027-09-01", "end": "2027-11-30",
                       "skip_months": [10]})
        self.assertIn("not October", self.say("trips"))
        self.say("trip autumn dates 2027-09-05 - 2027-09-12")
        trip = ts.list_trips(self.conn, SCOPE)[0].trip
        self.assertEqual(trip.window_skip, ())
        self.assertIsNone(trip.window_start)
        self.assertEqual(trip.start_date, date(2027, 9, 5))

    # spec 012 FR22
    def test_unknown_trip_is_created_then_house_added_after_yes(self):
        self.say("trip new Summer")
        self.add_listings(2)
        out = self.say("pack Haus 2 into the winter trip",
                       {"kind": "trip_assign", "listing_ref": "Haus 2", "trips": ["Winter"]})
        self.assertIn("create trip \"Winter\"", out)
        self.assertIn("yes or no", out)
        self.assertEqual(self.members(2), [])
        self.assertEqual(self.trips(), ["Summer"])
        out = self.say("yes")
        self.assertEqual(self.trips(), ["Summer", "Winter"])
        self.assertEqual(self.members(2), ["Winter"])
        self.assertIn("Winter", out)

    def test_no_drops_the_plan(self):
        self.add_listings(2)
        self.say("pack Haus 2 into the winter trip",
                 {"kind": "trip_assign", "listing_ref": "Haus 2", "trips": ["Winter"]})
        self.assertIn("nothing changed", self.say("no"))
        self.assertEqual(self.trips(), [])

    def test_misspelt_house_is_confirmed_before_use(self):
        self.say("trip new Summer")
        self.storage.add_listing(SCOPE, "Villa Sonne", "https://example.com/v", "json_ld", date(2027, 7, 1),
                                 date(2027, 7, 8), 4, ScrapeResult(available=True, total_price=1.0), None, None)
        self.storage.add_listing(SCOPE, "Haus Meer", "https://example.com/m", "json_ld", date(2027, 7, 1),
                                 date(2027, 7, 8), 4, ScrapeResult(available=True, total_price=1.0), None, None)
        out = self.say("put villa sone in summer",
                       {"kind": "trip_assign", "listing_ref": "villa sone", "trips": ["Summer"]})
        self.assertIn("Villa Sonne", out)
        self.assertEqual(self.members(2), [])
        self.say("yes")
        self.assertEqual(self.members(2), ["Summer"])
        self.assertEqual(self.members(1), [])  # "Haus Meer" untouched

    def test_correction_goes_back_to_the_model(self):
        self.add_listings(2)
        self.say("pack Haus 2 into the winter trip",
                 {"kind": "trip_assign", "listing_ref": "Haus 2", "trips": ["Winter"]})
        out = self.say("no, Haus 1 and call it Ski",
                       {"actions": [{"kind": "trip_assign", "listing_ref": "Haus 1", "trips": ["Ski"]}]})
        self.assertIn("house \"Haus 1\"", out)
        self.assertIn("\"Ski\"", out)
        self.assertIn("proposed this plan", self.llm.prompts[-1][0]["content"])
        self.say("yes")
        self.assertEqual(self.members(1), ["Ski"])
        self.assertEqual(self.members(2), [])

    def test_assign_and_note_in_one_message_runs_both_after_yes(self):
        self.add_listings(2)
        out = self.say("Haus 2 in den Ski trip and note it has a sauna", {"actions": [
            {"kind": "trip_assign", "listing_ref": "2", "trips": ["Ski"]},
            {"kind": "add_note", "listing_ref": "2", "note": "has a sauna"}]})
        self.assertIn("1. create trip", out)
        self.assertIn("3. note", out)
        self.say("yes")
        self.assertEqual(self.members(2), ["Ski"])

    def test_unknown_trip_on_delete_clarifies(self):
        self.say("trip new Summer")
        out = self.say("drop the winter trip", {"kind": "trip_delete", "trip": "Winter"})
        self.assertTrue(out)
        self.assertEqual(self.trips(), ["Summer"])

    def test_delete_asks_to_confirm(self):
        self.say("trip new Summer")
        self.say("please delete the summer trip", {"kind": "trip_delete", "trip": "summer"})
        self.assertEqual(self.trips(), ["Summer"])
        self.say("yes")
        self.assertEqual(self.trips(), [])

    def test_create_with_dates_and_guests(self):
        self.say("we should plan a skiing trip", {
            "kind": "trip_new", "trip": "Skiing", "start": "2027-02-14", "end": "2027-02-21", "guests": 4})
        s = ts.list_trips(self.conn, SCOPE)[0].trip
        self.assertEqual((s.name, s.guests), ("Skiing", 4))
        self.assertEqual(str(s.start_date), "2027-02-14")

    def test_create_with_one_date_clarifies(self):
        out = self.say("lets do a ski week from feb 14", {"kind": "trip_new", "trip": "Skiing", "start": "2027-02-14"})
        self.assertTrue(out)
        self.assertEqual(self.trips(), [])

    def test_change_guests(self):
        self.say("trip new Skiing")
        self.say("we are 6 for skiing now", {"kind": "trip_change", "trip": "Skiing", "guests": 6})
        self.assertEqual(ts.list_trips(self.conn, SCOPE)[0].trip.guests, 6)

    def test_show_trips_and_one_trip(self):
        self.say("trip new Skiing")
        self.assertIn("Skiing", self.say("which trips do we have?", {"kind": "trip_show"}))
        self.assertIn("Skiing", self.say("what is in skiing?", {"kind": "trip_show", "trip": "Skiing"}))

    def test_unassign(self):
        self.say("trip new Skiing")
        self.add_listings(1)
        self.say("trip add 1 skiing")
        self.say("take house 1 out of skiing", {"kind": "trip_unassign", "listing_ref": "house 1", "trip": "Skiing"})
        self.assertEqual(self.members(1), [])

    def test_move(self):
        self.say("trip new Skiing")
        self.say("trip new Summer")
        self.add_listings(1)
        self.say("trip add 1 skiing")
        self.say("move house 1 from skiing to summer",
                 {"kind": "trip_move", "listing_ref": "house 1", "trip": "Skiing", "trips": ["Summer"]})
        self.assertEqual(self.members(1), ["Summer"])

    def test_move_with_unknown_target_changes_nothing(self):
        self.say("trip new Skiing")
        self.add_listings(1)
        self.say("trip add 1 skiing")
        out = self.say("move house 1 to the beach",
                       {"kind": "trip_move", "listing_ref": "house 1", "trips": ["Beach"]})
        self.assertTrue(out)
        self.assertEqual(self.members(1), ["Skiing"])

    def test_ambiguous_listing_clarifies(self):
        self.say("trip new Skiing")
        self.add_listings(2)
        out = self.say("put it in skiing", {"kind": "trip_assign", "listing_ref": None, "trips": ["Skiing"]})
        self.assertTrue(out)
        self.assertEqual(self.members(1) + self.members(2), [])

    def test_answer_to_which_trip_question(self):
        self.say("trip new Skiing")
        self.say("trip new Beach")
        self.say("add https://www.airbnb.com/rooms/900 2027-07-01 2027-07-08 2")
        self.say("yes")
        self.assertTrue(ts.get_pending_question(self.conn, SCOPE))
        out = self.say("the beach one", {"kind": "trip_answer", "trips": ["Beach"]})
        self.assertEqual(self.members(1), ["Beach"])
        self.assertIn("Beach", out)

    def test_answer_none(self):
        self.say("trip new Skiing")
        self.say("add https://www.airbnb.com/rooms/900 2027-07-01 2027-07-08 2")
        self.say("yes")
        self.say("no trip for that", {"kind": "trip_answer", "no_trip": True})
        self.assertEqual(self.members(1), [])
        self.assertIsNone(ts.get_pending_question(self.conn, SCOPE))

    def test_answer_without_question_falls_through_silently_in_group(self):
        self.say("trip new Skiing")
        self.llm.answer = {"kind": "trip_answer", "trips": ["Skiing"]}
        self.storage.set_language(SCOPE, "en")
        out = self.say("skiing it is", {"kind": "trip_answer", "trips": ["Skiing"]})
        self.assertNotIn("Skiing it", out)
        self.assertEqual(self.members(1) if self.storage.list_listings(SCOPE) else [], [])

    def test_chatter_sends_nothing_in_group(self):
        g = "grp-chatter"
        self.storage.set_language(g, "en")
        self.storage.add_admin(g, ANNA)
        self.storage.set_bot_id(g, "default")
        self.llm.answer = {"kind": "chatter"}
        r = handle_command(self.storage, self.registry, self.poller, "what a nice day", ANNA, g, "gid")
        self.assertEqual(r, "")

    def test_explicit_commands_do_not_call_llm(self):
        self.say("trip new Skiing")
        self.say("trips")
        self.say("list skiing")
        self.assertEqual(self.llm.calls, 0)

    def test_garbage_trip_kind_fields_are_safe(self):
        self.say("trip new Skiing")
        out = self.say("hm", {"kind": "trip_change", "trip": "Skiing", "guests": "many", "start": "x", "end": "y"})
        self.assertTrue(out)  # clarify: nothing changed
        self.assertIsNone(ts.list_trips(self.conn, SCOPE)[0].trip.guests)

    def test_classify_parses_trip_fields(self):
        llm_extract.set_client(FakeLlm({"kind": "trip_assign", "listing_ref": "Haus 3", "trips": ["A", " B "], "guests": 2}))
        i = free_text.classify("x", "de", free_text.Context(("A", "B"), ("1",)))
        self.assertEqual((i.kind, i.trips, i.guests), ("trip_assign", ("A", "B"), 2))


class RequirementKindsTest(unittest.TestCase):
    """Spec 014 task 9: settings, require, unrequire and check as free text (FR1, FR9, FR16, NFR Clear on doubt)."""

    setUp = TripFreeTextTest.setUp
    say = TripFreeTextTest.say
    add_listings = TripFreeTextTest.add_listings

    def to_intent(self, answer, context=None):
        import trip_free_text
        llm_extract.set_client(FakeLlm(answer))
        ctx = context or trip_free_text.build_context(self.storage, SCOPE)
        it = free_text.classify("x", "en", ctx)
        return it, trip_free_text.to_trip_intent(self.storage, SCOPE, it)

    def test_new_kinds_are_trip_kinds_and_in_prompt(self):
        for k in ("trip_settings", "trip_require", "trip_unrequire", "trip_check"):
            self.assertIn(k, free_text.TRIP_KINDS)
        self.say("trip new Skifahren")
        self.say("hm", {"kind": "chatter"})
        text = json.dumps(self.llm.prompts[-1])
        self.assertIn("trip_require", text)
        self.assertIn("requirement", text)
        self.assertIn("condition", text)

    def test_fr16_german_require_in_english_chat(self):
        import trip_parse as tp
        self.say("trip new Skifahren")
        it, parsed = self.to_intent({"kind": "trip_require", "trip": "Skifahren", "requirement": "Sauna",
                                     "condition": None})
        self.assertEqual((it.requirement, it.condition), ("Sauna", None))
        self.assertEqual(parsed, tp.TripRequire(trip="Skifahren", name="Sauna", condition=None))

    def test_fr24_stored_requirements_are_in_the_prompt(self):
        self.say("trip new Skiing")
        self.say("we take the dog", {"kind": "trip_require", "requirement": "dogs allowed"})
        self.say("hm", {"kind": "chatter"})
        self.assertIn("dogs allowed", json.dumps(self.llm.prompts[-1]))

    def test_fr24_same_need_again_is_not_stored_twice(self):
        import requirement_store
        self.say("trip new Skiing")
        self.say("we take the dog", {"kind": "trip_require", "requirement": "dogs allowed"})
        out = self.say("the pup comes too", {"kind": "trip_require", "requirement": "dogs allowed"})
        self.assertIn("already has", out)
        trip = ts.list_trips(self.conn, SCOPE)[0].trip
        self.assertEqual(len(requirement_store.of_trip(self.conn, SCOPE, trip.id)), 1)

    def test_fr24_wish_without_any_trip_is_silent(self):
        llm_extract.set_client(FakeLlm({"kind": "trip_require", "requirement": "dogs allowed"}))
        self.assertEqual(free_text.classify_plan("we take the dog", "en", free_text.Context()), [])

    def test_fr24_chatter_is_asked_for_an_implied_need(self):
        import trip_free_text
        self.say("trip new Skiing")
        answers = [{"kind": "chatter"}, {"about_trip": True, "needs": ["EV charging"]}]
        real = llm_extract.complete_json
        llm_extract.complete_json = lambda *a, **k: json.dumps(answers.pop(0))
        self.addCleanup(setattr, llm_extract, "complete_json", real)
        plan = free_text.classify_plan("Tom bought an electric car", "en", trip_free_text.build_context(self.storage, SCOPE))
        self.assertEqual([(i.kind, i.requirement) for i in plan], [("trip_require", "EV charging")])

    def test_fr24_need_not_about_the_trip_is_dropped(self):
        import trip_free_text
        self.say("trip new Skiing")
        answers = [{"kind": "chatter"}, {"about_trip": False, "needs": ["pets allowed"]}]
        real = llm_extract.complete_json
        llm_extract.complete_json = lambda *a, **k: json.dumps(answers.pop(0))
        self.addCleanup(setattr, llm_extract, "complete_json", real)
        ctx = trip_free_text.build_context(self.storage, SCOPE)
        self.assertEqual(free_text.classify_plan("our dog was at the vet", "en", ctx), [])

    def test_fr24_beds_never_replace_stored_bedrooms(self):
        self.say("trip new Skiing")
        ctx = free_text.Context(("Skiing",), (), False, (("Skiing", ("bedrooms",)),))
        for said, want in (("we need at least 6 beds", "beds"), ("mindestens 6 Schlafzimmer", "bedrooms")):
            llm_extract.set_client(FakeLlm({"kind": "trip_require", "requirement": "bedrooms", "condition": "at least 6"}))
            self.assertEqual(free_text.classify(said, "en", ctx).requirement, want)

    def test_fr24_wish_with_several_trips_asks(self):
        self.say("trip new Skiing")
        self.say("trip new Summer")
        out = self.say("we take the dog", {"kind": "trip_require", "requirement": "dogs allowed"})
        self.assertIn("Skiing", out)
        self.assertIn("Summer", out)

    def test_fr24_wordy_condition_joins_the_name(self):
        import trip_parse as tp
        self.say("trip new Skiing")
        _, parsed = self.to_intent({"kind": "trip_require", "requirement": "Piste", "condition": "direkt"})
        self.assertEqual(parsed, tp.TripRequire(trip="Skiing", name="Piste direkt", condition=None))

    def test_require_keeps_condition_as_written(self):
        import trip_parse as tp
        self.say("trip new Skiing")
        _, parsed = self.to_intent({"kind": "trip_require", "trip": "skiing", "requirement": " bedrooms ",
                                    "condition": "at least 5"})
        self.assertEqual(parsed, tp.TripRequire(trip="Skiing", name="bedrooms", condition="at least 5"))

    def test_require_without_name_clarifies(self):
        import trip_parse as tp
        self.say("trip new Skiing")
        _, parsed = self.to_intent({"kind": "trip_require", "trip": "Skiing", "condition": "at least 5"})
        self.assertIsInstance(parsed, tp.Clarify)

    def test_fr1_settings_for_trip(self):
        import trip_parse as tp
        self.say("trip new 2027-Familie")
        _, parsed = self.to_intent({"kind": "trip_settings", "trip": "2027-Familie"})
        self.assertEqual(parsed, tp.TripSettings(trip="2027-Familie"))

    def test_unrequire(self):
        import trip_parse as tp
        self.say("trip new Skiing")
        _, parsed = self.to_intent({"kind": "trip_unrequire", "trip": "Skiing", "requirement": "Sauna"})
        self.assertEqual(parsed, tp.TripUnrequire(trip="Skiing", name="Sauna"))

    def test_check_and_why(self):
        import trip_parse as tp
        self.say("trip new Skiing")
        self.add_listings(2)
        _, parsed = self.to_intent({"kind": "trip_check", "trip": "Skiing"})
        self.assertEqual(parsed, tp.TripCheck(trip="Skiing"))
        _, parsed = self.to_intent({"kind": "trip_check", "trip": "Skiing", "listing_ref": "Haus 2",
                                    "requirement": "sauna"})
        self.assertEqual(parsed, tp.TripCheck(trip="Skiing", listing="2", requirement="sauna"))

    def test_two_trips_clarify_and_change_nothing(self):
        import trip_parse as tp
        self.say("trip new Skiing")
        self.say("trip new Summer")
        for kind in ("trip_settings", "trip_require", "trip_unrequire", "trip_check"):
            _, parsed = self.to_intent({"kind": kind, "trips": ["Skiing", "Summer"], "requirement": "Sauna"})
            self.assertIsInstance(parsed, tp.Clarify, kind)
            _, parsed = self.to_intent({"kind": kind, "trip": "Skiing", "trips": ["Summer"], "requirement": "Sauna"})
            self.assertIsInstance(parsed, tp.Clarify, kind)

    def test_unknown_trip_or_house_clarifies(self):
        import trip_parse as tp
        self.say("trip new Skiing")
        self.add_listings(2)
        _, parsed = self.to_intent({"kind": "trip_require", "trip": "Beach", "requirement": "Sauna"})
        self.assertIsInstance(parsed, tp.Clarify)
        _, parsed = self.to_intent({"kind": "trip_check", "trip": "Skiing", "listing_ref": None,
                                    "requirement": "sauna"})
        self.assertEqual(parsed, tp.TripCheck(trip="Skiing", requirement="sauna"))
        _, parsed = self.to_intent({"kind": "trip_check", "trip": "Skiing", "listing_ref": "Haus 9",
                                    "requirement": "sauna"})
        self.assertIsInstance(parsed, tp.Clarify)


if __name__ == "__main__":
    unittest.main()
