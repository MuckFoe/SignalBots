"""Spec 014 task 13: check flows ``check_house``, ``check_trip``, ``recheck_after_trip_change``.

FR12, FR13, FR18, FR19, FR20, FR22 and the NFR "no extra page loads": no check
ever calls a scraper, and the network is blocked; lookups are patched.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import types
import unittest
from datetime import date
from unittest import mock

import listing_facts as lf
import llm_extract
import lookups
import page_store
import requirement_check as rc
import requirement_store as rs
import scrapers
import trip_store as ts
from lookups import LookupUnavailable
from poller import Poller
from requirement_parse import parse_condition
from storage import Storage

SCOPE = "group:g"
MUNICH = (48.137, 11.575)
STUTTGART = (48.775, 9.182)
LISBON = (38.722, -9.139)
FUNCHAL = (32.650, -16.908)
INNSBRUCK = (47.269, 11.404)


class FakeLlm:
    """Answers from a {phrase in the question: reply dict} table; records every call."""

    def __init__(self, table=None):
        self.table = table or {}
        self.calls = []

    def complete(self, messages):
        self.calls.append(messages)
        user = messages[-1]["content"]
        for phrase, reply in self.table.items():
            if phrase in user:
                return json.dumps(reply)
        return json.dumps({"verdict": "not_stated", "quote": None})


class FlowBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.storage = Storage(os.path.join(self.tmp.name, "r.db"))
        self.llm = FakeLlm()
        llm_extract.set_client(self.llm)
        self.addCleanup(llm_extract.set_client, None)
        # NFR: no page load and no network from any check.
        self.scrape = mock.patch.object(scrapers.ScraperRegistry, "scrape",
                                        side_effect=AssertionError("page fetched")).start()
        self.initial = mock.patch.object(Poller, "initial_scrape",
                                         side_effect=AssertionError("page fetched")).start()
        mock.patch("requests.get", side_effect=AssertionError("network")).start()
        mock.patch("requests.post", side_effect=AssertionError("network")).start()
        self.geocode = mock.patch.object(lookups, "geocode", return_value=None).start()
        self.drive = mock.patch.object(lookups, "drive", return_value=None).start()
        self.addCleanup(mock.patch.stopall)
        self._render_module()

    def _render_module(self):
        try:
            import requirement_render  # noqa: F401
        except ImportError:  # written by task 12; a stand-in until it lands
            module = types.ModuleType("requirement_render")
            module.trip_change_alert = lambda trip_name, houses, lang: ""
            sys.modules["requirement_render"] = module
            self.addCleanup(sys.modules.pop, "requirement_render", None)
        self.render = sys.modules["requirement_render"]

    def tearDown(self):
        self.assertEqual(self.scrape.call_count, 0)
        self.assertEqual(self.initial.call_count, 0)

    # helpers ---------------------------------------------------------------

    def conn(self):
        c = self.storage._connect()
        self.addCleanup(c.close)
        return c

    def trip(self, name="Skiing", guests=None, address=None, geo=None, **kw):
        c = self.conn()
        t = ts.create_trip(c, SCOPE, name, date(2027, 2, 1), date(2027, 2, 8), guests=guests,
                           address=address, **kw)
        if geo:
            c.execute("UPDATE trips SET start_geo = ? WHERE id = ?", (f"{geo[0]},{geo[1]}", t.id))
            c.commit()
        return ts._get(c, SCOPE, t.id)

    def reload(self, trip):
        return ts._get(self.conn(), SCOPE, trip.id)

    def house(self, label, trip, facts=None, text=None, coords=None):
        c = self.conn()
        lat, lon = coords or (None, None)
        cur = c.execute(
            "INSERT INTO listings (scope_id, label, url, adapter_id, check_in, check_out, guests, lat, lon) "
            "VALUES (?, ?, ?, 'json_ld', '2027-02-01', '2027-02-08', 4, ?, ?)",
            (SCOPE, label, f"https://x/{label}", lat, lon))
        lid = cur.lastrowid
        lf.replace_page_facts(c, SCOPE, lid, [lf.PageFact(k, v) for k, v in (facts or {}).items()],
                              date(2026, 12, 28))
        if text:
            page_store.keep(c, SCOPE, lid, text, "2026-12-28")
        c.commit()
        ts.add_to_trips(c, SCOPE, lid, [trip.id])
        return c.execute("SELECT * FROM listings WHERE id = ?", (lid,)).fetchone()

    def need(self, trip, name, condition=None):
        cond = parse_condition(name, condition, "en")
        return rs.put(self.conn(), SCOPE, trip.id, name, cond)[0]

    def statuses(self, results):
        return [(req.name, res.status) for req, res in results]

    def by_label(self, checked):
        return {row["label"]: (results, changed) for row, results, changed in checked}


class CheckHouseTest(FlowBase):
    def test_saves_results_with_fact_value(self):
        t = self.trip(guests=8)
        bed = self.need(t, "bedrooms", "at least 5")
        row = self.house("Haus 1", t, {"max_guests": "10", "bedrooms": "6"})
        c = self.conn()
        out = rc.check_house(self.storage, c, SCOPE, t, row, lookups_ok=False)
        self.assertEqual(self.statuses(out), [("guests", "met"), ("bedrooms", "met")])
        self.assertEqual(rs.get_results(c, SCOPE, t.id, row["id"]),
                         {"guests": ("met", "10"), f"req:{bed.id}": ("met", "6")})

    def test_unknown_without_fact(self):
        t = self.trip()
        self.need(t, "sauna")
        row = self.house("Haus 1", t)
        out = rc.check_house(self.storage, self.conn(), SCOPE, t, row, lookups_ok=False)
        self.assertEqual(out[0][1].status, "unknown")


class TripCheckTest(FlowBase):
    def test_fr13_every_house_every_requirement(self):
        t = self.trip()
        self.need(t, "sauna")
        self.need(t, "bedrooms", "at least 5")
        self.need(t, "pets allowed")
        self.house("Haus 1", t, {"amenity:sauna": "yes", "bedrooms": "6", "rule:pets": "no"})
        self.house("Haus 2", t, {"bedrooms": "4"})
        got = self.by_label(rc.check_trip(self.storage, SCOPE, t))
        self.assertEqual(set(got), {"Haus 1", "Haus 2"})
        self.assertEqual(self.statuses(got["Haus 1"][0]),
                         [("sauna", "met"), ("bedrooms", "met"), ("pets allowed", "not_met")])
        self.assertEqual(self.statuses(got["Haus 2"][0]),
                         [("sauna", "unknown"), ("bedrooms", "not_met"), ("pets allowed", "unknown")])

    def test_fr12_changed_flags(self):
        t = self.trip()
        self.need(t, "bedrooms", "at least 5")
        self.house("Haus 1", t, {"bedrooms": "6", "rule:pets": "yes"})
        self.house("Haus 2", t, {"bedrooms": "5", "rule:pets": "no"})
        self.house("Haus 3", t, {"bedrooms": "4"})
        rc.check_trip(self.storage, SCOPE, t)
        # Adding "pets allowed": every house gets a new result.
        self.need(t, "pets allowed")
        got = self.by_label(rc.check_trip(self.storage, SCOPE, t))
        self.assertEqual(len(got), 3)
        self.assertTrue(all(changed for _, changed in got.values()))
        self.assertEqual([res.status for req, res in got["Haus 1"][0] if req.name == "pets allowed"], ["met"])
        # Nothing changed: every house unchanged.
        got = self.by_label(rc.check_trip(self.storage, SCOPE, t))
        self.assertFalse(any(changed for _, changed in got.values()))
        # bedrooms 5 -> 6: only Haus 2 changes (met -> not met).
        self.need(t, "bedrooms", "at least 6")
        got = self.by_label(rc.check_trip(self.storage, SCOPE, t))
        self.assertEqual({k: v[1] for k, v in got.items()}, {"Haus 1": False, "Haus 2": True, "Haus 3": False})

    def test_trip_without_houses(self):
        t = self.trip()
        self.need(t, "sauna")
        self.assertEqual(rc.check_trip(self.storage, SCOPE, t), [])


class RecheckTest(FlowBase):
    def test_fr20_guests_change(self):
        t = self.trip(guests=8)
        self.house("Haus 1", t, {"max_guests": "10"})
        self.house("Haus 2", t, {"max_guests": "8"})
        seen = []

        def alert(trip_name, houses, lang):
            seen.append((trip_name, houses, lang))
            return "ALERT"

        with mock.patch.object(self.render, "trip_change_alert", side_effect=alert, create=True):
            self.assertEqual(rc.recheck_after_trip_change(self.storage, SCOPE, t), "")
            ts.update_trip(self.conn(), SCOPE, t.id, guests=10)
            # The stale trip object is fine: the flow reads the trip again.
            self.assertEqual(rc.recheck_after_trip_change(self.storage, SCOPE, t), "ALERT")
            ts.update_trip(self.conn(), SCOPE, t.id, guests=8)
            self.assertEqual(rc.recheck_after_trip_change(self.storage, SCOPE, t), "")
        self.assertEqual(len(seen), 1)
        trip_name, houses, lang = seen[0]
        self.assertEqual((trip_name, lang), ("Skiing", "en"))
        self.assertEqual([row["label"] for row, _ in houses], ["Haus 2"])
        (req, res), = houses[0][1]
        self.assertEqual((req.name, res.status, res.value), ("guests", "not_met", "8"))

    def test_chat_language_is_used(self):
        self.storage.set_language(SCOPE, "de")
        t = self.trip(guests=8)
        self.house("Haus 1", t, {"max_guests": "6"})
        with mock.patch.object(self.render, "trip_change_alert", return_value="X", create=True) as alert:
            rc.recheck_after_trip_change(self.storage, SCOPE, t)
        self.assertEqual(alert.call_args[0][2], "de")

    def test_fr20_fr19_address_without_road_route(self):
        t = self.trip("Summer", address="Stuttgart", geo=STUTTGART)
        drive = self.need(t, "drive time", "max 5 h")
        crow = self.need(t, "straight-line distance", "max 3000 km")
        row = self.house("Haus 4", t, coords=FUNCHAL)
        ts.update_trip(self.conn(), SCOPE, t.id, address="Funchal")
        self.geocode.return_value = (32.66, -16.92)
        self.drive.return_value = None  # no road route
        with mock.patch.object(self.render, "trip_change_alert", return_value="ALERT", create=True) as alert:
            self.assertEqual(rc.recheck_after_trip_change(self.storage, SCOPE, t), "ALERT")
        houses = alert.call_args[0][1]
        self.assertEqual(len(houses), 1)
        named = {req.id: res for req, res in houses[0][1]}
        self.assertEqual((named[drive.id].status, named[drive.id].reason), ("unknown", "no_route"))
        self.assertNotIn(crow.id, named)  # met, so not in the alert
        stored = rs.get_results(self.conn(), SCOPE, t.id, row["id"])
        self.assertEqual(stored[f"req:{crow.id}"][0], "met")


class LookupTest(FlowBase):
    def test_fr18_crow_distance_stored_as_computed(self):
        t = self.trip("Summer", address="Stuttgart", geo=STUTTGART)
        self.need(t, "straight-line distance", "max 3000 km")
        row = self.house("Haus 4", t, coords=LISBON)
        c = self.conn()
        (req, res), = rc.check_house(self.storage, c, SCOPE, t, row, lookups_ok=False)
        self.assertEqual((res.status, res.source), ("met", "computed"))
        km = float(res.value.split()[0])
        self.assertTrue(1800 < km < 2000, res.value)
        fact = lf.get_derived(c, SCOPE, row["id"], lf.crow_distance_key("Stuttgart"))
        self.assertIsNotNone(fact)
        self.assertEqual(fact.mark, "computed")
        self.assertEqual(fact.value, res.value)
        self.geocode.assert_not_called()

    def test_drive_time_looked_up_and_reused(self):
        t = self.trip(address="Munich", geo=MUNICH)
        self.need(t, "drive time", "max 5 h")
        row = self.house("Haus 1", t, coords=INNSBRUCK)
        self.drive.return_value = (2 * 3600, 160000)
        c = self.conn()
        (req, res), = rc.check_house(self.storage, c, SCOPE, t, row, lookups_ok=True)
        self.assertEqual((res.status, res.source), ("met", "looked_up"))
        self.assertEqual(self.drive.call_count, 1)
        self.assertIsNotNone(lf.get_derived(c, SCOPE, row["id"], lf.drive_time_key("Munich")))
        (req, res), = rc.check_house(self.storage, c, SCOPE, t, row, lookups_ok=True)
        self.assertEqual(res.status, "met")
        self.assertEqual(self.drive.call_count, 1)

    def test_fr19_routing_down(self):
        t = self.trip(address="Munich", geo=MUNICH)
        self.need(t, "drive time", "max 5 h")
        self.need(t, "straight-line distance", "max 3000 km")
        row = self.house("Haus 1", t, coords=INNSBRUCK)
        self.drive.side_effect = LookupUnavailable("osrm")
        out = rc.check_house(self.storage, self.conn(), SCOPE, t, row, lookups_ok=True)
        self.assertEqual([(r.status, r.reason) for _, r in out], [("unknown", "routing_down"), ("met", None)])

    def test_no_lookups_uses_only_stored_values(self):
        t = self.trip(address="Munich")  # not geocoded yet
        self.need(t, "drive time", "max 5 h")
        self.need(t, "straight-line distance", "max 3000 km")
        row = self.house("Haus 1", t, coords=INNSBRUCK)
        out = rc.check_house(self.storage, self.conn(), SCOPE, t, row, lookups_ok=False)
        self.assertEqual([r.status for _, r in out], ["unknown", "unknown"])
        self.geocode.assert_not_called()
        self.drive.assert_not_called()

    def test_lookups_geocode_the_start_once(self):
        t = self.trip(address="Munich")
        self.need(t, "straight-line distance", "max 3000 km")
        row = self.house("Haus 1", t, coords=INNSBRUCK)
        self.geocode.return_value = MUNICH
        (req, res), = rc.check_house(self.storage, self.conn(), SCOPE, t, row, lookups_ok=True)
        self.assertEqual(res.status, "met")
        self.assertEqual(self.reload(t).start_geo, f"{MUNICH[0]},{MUNICH[1]}")


class PageTextTest(FlowBase):
    def setUp(self):
        super().setUp()
        self.llm.table = {
            "lake view": {"verdict": "has", "quote": "Panoramablick auf den See"},
            "ski room": {"verdict": "has_not", "quote": "kein Skikeller"},
        }
        self.t = self.trip()
        self.lake = self.need(self.t, "lake view")

    def test_fr22_answers_from_kept_text_once(self):
        h1 = self.house("Haus 1", self.t, text="Ferienhaus mit Sauna.\nPanoramablick auf den See.")
        h2 = self.house("Haus 2", self.t, text="Hütte im Wald, 3 Schlafzimmer.")
        c = self.conn()
        (_, r1), = rc.check_house(self.storage, c, SCOPE, self.t, h1, lookups_ok=False)
        (_, r2), = rc.check_house(self.storage, c, SCOPE, self.t, h2, lookups_ok=False)
        self.assertEqual((r1.status, r1.quote, r1.source), ("met", "Panoramablick auf den See", "page"))
        self.assertEqual(r2.status, "unknown")
        calls = len(self.llm.calls)
        self.assertEqual(calls, 2)
        rc.check_trip(self.storage, SCOPE, self.t)
        self.assertEqual(len(self.llm.calls), calls)  # same kept text: the LLM is asked nothing

    def test_fr22_yes_no_without_fact_asks_the_page(self):
        ski = self.need(self.t, "ski room", "yes")
        h3 = self.house("Haus 3", self.t, text="Ferienwohnung mit Balkon. Leider kein Skikeller vorhanden.")
        out = dict((req.id, res) for req, res in
                   rc.check_house(self.storage, self.conn(), SCOPE, self.t, h3, lookups_ok=False))
        self.assertEqual(out[ski.id].status, "not_met")

    def test_fact_decides_without_asking(self):
        rs.remove(self.conn(), SCOPE, self.t.id, "lake view")
        self.need(self.t, "ski room", "yes")
        h = self.house("Haus 1", self.t, {"amenity:ski_storage": "yes"}, text="Skikeller vorhanden.")
        (_, res), = rc.check_house(self.storage, self.conn(), SCOPE, self.t, h, lookups_ok=False)
        self.assertEqual(res.status, "met")
        self.assertEqual(self.llm.calls, [])

    def test_fr22_llm_off_is_unknown(self):
        llm_extract.set_client(None)
        h1 = self.house("Haus 1", self.t, text="Panoramablick auf den See.")
        (_, res), = rc.check_house(self.storage, self.conn(), SCOPE, self.t, h1, lookups_ok=False)
        self.assertEqual((res.status, res.reason), ("unknown", "llm_down"))

    def test_ask_not_ok_asks_nothing(self):
        h1 = self.house("Haus 1", self.t, text="Panoramablick auf den See.")
        (_, res), = rc.check_house(self.storage, self.conn(), SCOPE, self.t, h1, lookups_ok=False, ask_ok=False)
        self.assertEqual(res.status, "unknown")
        self.assertEqual(self.llm.calls, [])



class HandlerTest(FlowBase):
    """Spec 014 task 15: settings, require, unrequire, check and why through the handlers."""

    def run_intent(self, intent, lang="en"):
        import trip_handlers
        return trip_handlers.handle_trip_intent(self.storage, SCOPE, "+49", intent, lang)

    def reqs(self, trip):
        return {r.name: r.cond for r in rs.of_trip(self.conn(), SCOPE, trip.id)}

    def test_fr1_settings_show_everything(self):
        import trip_parse as tp
        c = self.conn()
        t = ts.create_trip(c, SCOPE, "2027-Familie", guests=10, address="Stuttgart",
                           window=(date(2027, 1, 1), date(2027, 12, 31), (5, 6, 7)))
        self.need(t, "sauna", "yes")
        self.need(t, "bedrooms", "at least 5")
        self.llm.table = {"Name written": {"trip": "2027-Familie"}}
        reply = self.run_intent(tp.TripSettings(trip="2027 Familie"), "de")
        for part in ("2027-Familie", "10", "Stuttgart", "sauna: ja", "bedrooms: mindestens 5",
                     ts.window_text(self.reload(t), "de")):
            self.assertIn(part, reply)
        summer = ts.create_trip(c, SCOPE, "Summer")
        reply = self.run_intent(tp.TripSettings(trip="summer"))
        self.assertIn("Guests: not set", reply)
        self.assertIn("Summer", reply)
        self.assertEqual(self.reload(summer).guests, None)

    def test_settings_unknown_trip(self):
        import trip_parse as tp
        llm_extract.set_client(None)
        self.trip("2027-Familie")
        reply = self.run_intent(tp.TripSettings(trip="2027 Familie"))
        self.assertIn("do not know a trip", reply)

    def test_fr2_add_confirms_with_echo(self):
        import trip_parse as tp
        t = self.trip()
        reply = self.run_intent(tp.TripRequire(trip="skiing", name="bedrooms", condition="at least 5"))
        self.assertIn("bedrooms: at least 5", reply)
        cond = self.reqs(t)["bedrooms"]
        self.assertEqual((cond.subject, cond.op, cond.number), ("bedrooms", ">=", 5))
        self.run_intent(tp.TripRequire(trip="skiing", name="drive time", condition="under 6 h"))
        self.assertEqual(self.reqs(t)["drive time"].op, "<")
        self.run_intent(tp.TripRequire(trip="skiing", name="lake view", condition=None))
        self.assertEqual(self.reqs(t)["lake view"].kind, "text")

    def test_fr3_replace_says_so(self):
        import trip_parse as tp
        t = self.trip()
        self.need(t, "bedrooms", "at least 5")
        reply = self.run_intent(tp.TripRequire(trip="Skiing", name="bedrooms", condition="at least 4"))
        self.assertIn("replaced", reply)
        self.assertIn("at least 5", reply)
        self.assertIn("at least 4", reply)
        self.assertEqual([c.number for c in self.reqs(t).values()], [4])

    def test_fr4_remove_and_unknown(self):
        import trip_parse as tp
        t = self.trip()
        self.need(t, "sauna", "yes")
        reply = self.run_intent(tp.TripUnrequire(trip="Skiing", name="sauna"))
        self.assertIn("removed", reply)
        self.assertEqual(self.reqs(t), {})
        reply = self.run_intent(tp.TripUnrequire(trip="Skiing", name="pool"))
        self.assertIn("Skiing has no requirement \"pool\"", reply)

    def test_fr4_remove_by_subject_names_the_stored_one(self):
        import trip_parse as tp
        t = self.trip()
        self.need(t, "no stairs")
        reply = self.run_intent(tp.TripUnrequire(trip="Skiing", name="stairs"))
        self.assertIn("\"no stairs\" removed", reply)
        self.assertEqual(self.reqs(t), {})

    def test_fr6_guests_not_removable(self):
        import trip_parse as tp
        t = self.trip(guests=10)
        for name, lang in (("guests", "en"), ("Gäste", "de")):
            reply = self.run_intent(tp.TripUnrequire(trip="Skiing", name=name), lang)
            self.assertIn("Skiing", reply)
            self.assertIn("guest" if lang == "en" else "Gäste", reply)
            self.assertNotIn("no requirement", reply)
        self.assertEqual(self.reload(t).guests, 10)

    def test_fr5_unreadable_stores_nothing(self):
        import trip_parse as tp
        t = self.trip()
        for cond in ("nice", "5"):
            reply = self.run_intent(tp.TripRequire(trip="Skiing", name="bedrooms", condition=cond))
            self.assertIn("How is it meant", reply)
        self.assertEqual(self.reqs(t), {})

    def test_fr18_flight_time_stores_nothing(self):
        import trip_parse as tp
        t = self.trip("Summer")
        reply = self.run_intent(tp.TripRequire(trip="summer", name="flight", condition="max 24 h"))
        self.assertIn("straight-line", reply)
        self.assertEqual(self.reqs(t), {})

    def test_fr12_one_message_for_all_houses(self):
        import trip_parse as tp
        t = self.trip()
        for n in (1, 2, 3):
            self.house(f"Haus {n}", t, {"amenity:pets": "yes"} if n == 1 else None)
        reply = self.run_intent(tp.TripRequire(trip="Skiing", name="pets allowed", condition=None))
        self.assertIsInstance(reply, str)
        for n in (1, 2, 3):
            self.assertIn(f"Haus {n}", reply)
        self.assertIn("House 1 \"Haus 1\"", reply)  # numbered as in the overview

    def test_fr12_no_houses_only_confirmation(self):
        import trip_parse as tp
        self.trip()
        reply = self.run_intent(tp.TripRequire(trip="Skiing", name="sauna", condition="yes"))
        self.assertEqual(reply, "Trip \"Skiing\": requirement added: sauna: yes.")

    def test_fr13_check_two_houses_three_requirements(self):
        import trip_parse as tp
        t = self.trip()
        self.need(t, "sauna", "yes")
        self.need(t, "bedrooms", "at least 5")
        self.need(t, "pets allowed")
        self.house("Haus 1", t, {"bedrooms": "6"})
        self.house("Haus 2", t, {"bedrooms": "3"})
        reply = self.run_intent(tp.TripCheck(trip="skiing"))
        self.assertIn("Haus 1", reply)
        self.assertIn("Haus 2", reply)
        self.assertEqual(reply.count("sauna: yes"), 2)
        self.assertEqual(reply.count("bedrooms: at least 5"), 2)
        self.assertEqual(reply.count("pets: yes"), 2)

    def test_fr9_why_names_value_and_page(self):
        import trip_parse as tp
        t = self.trip()
        self.need(t, "bedrooms", "at least 5")
        self.house("Haus 1", t, {"bedrooms": "6"})
        reply = self.run_intent(tp.TripCheck(trip="Skiing", listing="1", requirement="bedrooms"))
        self.assertIn("met", reply)
        self.assertIn("6", reply)
        self.assertIn("listing page", reply)

    def test_fr22_why_quotes_the_page(self):
        import trip_parse as tp
        self.llm.table = {"lake view": {"verdict": "has", "quote": "Panoramablick auf den See"}}
        t = self.trip()
        self.need(t, "lake view")
        self.house("Haus 1", t, text="Ferienhaus.\nPanoramablick auf den See.")
        reply = self.run_intent(tp.TripCheck(trip="Skiing", listing="1", requirement="lake view"))
        self.assertIn("\"Panoramablick auf den See\"", reply)

    def test_why_unknown_requirement(self):
        import trip_parse as tp
        t = self.trip()
        self.house("Haus 1", t)
        reply = self.run_intent(tp.TripCheck(trip="Skiing", listing="1", requirement="pool"))
        self.assertIn("no requirement \"pool\"", reply)

    def test_fr16_english_chat_german_words(self):
        import action_plan
        import commands
        from free_text import Intent
        t = self.trip("Skifahren")
        reply = action_plan.handle(self.storage, SCOPE, "+49", "Skifahren braucht eine Sauna", "en",
                                   [Intent("trip_require", trip="Skifahren", requirement="Sauna")],
                                   run_command=lambda cmd: self.fail(cmd))
        self.assertIn("requirement added: Sauna: yes", reply)
        cond = self.reqs(t)["Sauna"]
        self.assertEqual((cond.kind, cond.wanted), ("yes_no", True))
        rs.remove(self.conn(), SCOPE, t.id, "Sauna")
        reply = commands._dispatch_trip_command(self.storage, SCOPE, "+49", "trip skifahren need sauna", "en")
        self.assertIn("requirement added: sauna: yes", reply)
        self.assertEqual(self.reqs(t)["sauna"].wanted, True)


class ActionPlanKindsTest(FlowBase):
    """Task 15 also: a plan holding each spec 014 kind describes and runs."""

    def test_each_kind_describes_and_runs(self):
        import action_plan
        from free_text import Intent
        t = self.trip()
        self.house("Haus 1", t, {"bedrooms": "6"})
        steps = [Intent("trip_require", trip="skiing", requirement="bedrooms", condition="at least 5"),
                 Intent("trip_settings", trip="skiing"),
                 Intent("trip_check", trip="skiing"),
                 Intent("trip_check", trip="skiing", listing_ref="1", requirement="bedrooms"),
                 Intent("trip_unrequire", trip="skiing", requirement="bedrooms")]
        built, _ = action_plan.build(self.storage, SCOPE, steps)
        self.assertEqual({s.trip for s in built}, {"Skiing"})
        for lang in ("en", "de"):
            text = action_plan.describe(built, lang)
            self.assertEqual(text.count("Skiing"), 5)
        self.assertIn("bedrooms", action_plan.describe(built, "en"))
        self.assertTrue(action_plan.needs_confirmation(built, False))  # require + unrequire are two writes
        replies = action_plan.execute(self.storage, SCOPE, "+49", built, "", "en", lambda cmd: self.fail(cmd))
        self.assertEqual(len(replies), 5)
        self.assertIn("requirement added: bedrooms: at least 5", replies[0])
        self.assertIn("Settings of trip", replies[1])
        self.assertIn("Requirements check", replies[2])
        self.assertIn("6", replies[3])
        self.assertIn("removed", replies[4])
        self.assertEqual(rs.of_trip(self.conn(), SCOPE, t.id), [])

    def test_writes(self):
        import action_plan
        self.assertTrue({"trip_require", "trip_unrequire"} <= action_plan.WRITES)
        self.assertFalse({"trip_settings", "trip_check"} & action_plan.WRITES)


class HouseAddedTest(FlowBase):
    """Spec 014 task 17 (FR11): result lines when a house goes into a trip with requirements."""

    URL = "https://www.airbnb.com/rooms/123"
    ANNA = "+491700000001"

    def setUp(self):
        super().setUp()
        from scrape_types import ScrapeResult
        env = mock.patch.dict(os.environ, {"BOT_REGISTRY": "", "BOT_INSTANCE_ID": "default"})
        env.start()
        self.addCleanup(env.stop)
        # The add's own first page load is the only one allowed (once per add).
        self.initial.side_effect = None
        self.initial.return_value = (ScrapeResult(available=True, total_price=100.0, page_text="Chalet"),
                                     None, None)
        import page_facts
        mock.patch.object(page_facts, "extract_page_facts",
                          return_value=[lf.PageFact("amenity:sauna", "yes"), lf.PageFact("bedrooms", "4")]).start()
        self.adds = 0

    def tearDown(self):
        self.assertEqual(self.scrape.call_count, 0)
        self.assertEqual(self.initial.call_count, self.adds)

    def say(self, msg):
        from commands import handle_command
        from poller import Poller as RealPoller
        poller = RealPoller(self.storage, scrapers.ScraperRegistry())
        r = handle_command(self.storage, scrapers.ScraperRegistry(), poller, msg, self.ANNA, SCOPE, None)
        return "\n".join(r) if isinstance(r, list) else str(r)

    def full_add(self, prefix):
        self.say(f"{prefix} {self.URL} 2027-07-01 2027-07-08 2")
        self.adds += 1
        return self.say("yes")

    def skiing(self):
        t = self.trip("Skiing")
        self.need(t, "sauna", "yes")
        self.need(t, "bedrooms", "at least 5")
        return t

    def assert_lines(self, reply):
        self.assertIn("Requirements of \"Skiing\":", reply)
        self.assertIn("✓ sauna: yes", reply)  # met
        self.assertIn("✗ bedrooms: at least 5", reply)  # not met
        self.assertNotIn("?", reply)  # the bot asks nothing about it

    def run_intent(self, intent):
        import trip_handlers
        return trip_handlers.handle_trip_intent(self.storage, SCOPE, "+49", intent, "en")

    def listing_id(self):
        return self.storage.list_listings(SCOPE)[0]["id"]

    def test_fr11_add_for_trip_with_requirements(self):
        t = self.skiing()
        reply = self.full_add("track this for skiing")
        self.assertTrue(reply.startswith("✅ Rental added: airbnb.com. In trip: Skiing."), reply)
        self.assert_lines(reply)
        lid = self.listing_id()
        self.assertEqual([x.id for x in ts.trips_of(self.conn(), SCOPE, lid)], [t.id])
        stored = rs.get_results(self.conn(), SCOPE, t.id, lid)
        self.assertEqual(sorted(v[0] for v in stored.values()), ["met", "not_met"])

    def test_fr11_trip_without_requirements_replies_as_before(self):
        self.trip("Summer")
        reply = self.full_add("track this for summer")
        self.assertEqual(reply, "✅ Rental added: airbnb.com. In trip: Summer.")

    def test_guest_count_counts_as_requirement(self):
        self.trip("Summer", guests=8)
        reply = self.full_add("track this for summer")
        self.assertIn("Requirements of \"Summer\":", reply)
        self.assertIn("8 guests", reply)

    def test_trip_answer_shows_lines(self):
        import trip_handlers
        from trip_parse import TripAnswer
        self.skiing()
        self.trip("Summer")
        self.full_add("add")
        out = trip_handlers.trip_answer(self.storage, SCOPE, TripAnswer(trips=["skiing"]), "en")
        self.assertTrue(out.startswith("House \"airbnb.com\" is now in: Skiing."), out)
        self.assert_lines(out)

    def test_trip_answer_without_requirements_as_before(self):
        import trip_handlers
        from trip_parse import TripAnswer
        self.trip("Summer")
        self.full_add("add")
        out = trip_handlers.trip_answer(self.storage, SCOPE, TripAnswer(trips=["summer"]), "en")
        self.assertEqual(out, "House \"airbnb.com\" is now in: Summer.")

    def tracked(self, label="Haus 1", trip=None):
        other = trip or self.trip("Autumn")
        row = self.house(label, other, {"amenity:sauna": "yes", "bedrooms": "4"})
        return row, other

    def test_assign_shows_lines_only_for_trips_with_requirements(self):
        import trip_parse as tp
        self.skiing()
        self.trip("Summer")
        self.tracked()
        out = self.run_intent(tp.TripAssign(listing="1", trips=["summer", "skiing"]))
        self.assertTrue(out.startswith("House \"Haus 1\" is now in: Summer, Skiing."), out)
        self.assert_lines(out)
        self.assertNotIn("Requirements of \"Summer\"", out)

    def test_assign_without_requirements_as_before(self):
        import trip_parse as tp
        self.trip("Summer")
        self.tracked()
        out = self.run_intent(tp.TripAssign(listing="1", trips=["summer"]))
        self.assertEqual(out, "House \"Haus 1\" is now in: Summer.")

    def test_move_shows_lines(self):
        import trip_parse as tp
        self.skiing()
        self.tracked()
        out = self.run_intent(tp.TripMove(listing="1", source=None, target="skiing"))
        self.assertTrue(out.startswith("House \"Haus 1\" moved from trip \"Autumn\" to \"Skiing\"."), out)
        self.assert_lines(out)

    def test_move_from_no_trip_shows_lines(self):
        import trip_parse as tp
        t = self.skiing()
        row, other = self.tracked()
        ts.remove_from_trip(self.conn(), SCOPE, row["id"], other.id)
        out = self.run_intent(tp.TripMove(listing="1", source=None, target="skiing"))
        self.assertTrue(out.startswith("House \"Haus 1\" is now in: Skiing."), out)
        self.assert_lines(out)
        self.assertEqual([x.id for x in ts.trips_of(self.conn(), SCOPE, row["id"])], [t.id])

    def test_move_without_requirements_as_before(self):
        import trip_parse as tp
        self.trip("Summer")
        self.tracked()
        out = self.run_intent(tp.TripMove(listing="1", source="autumn", target="summer"))
        self.assertEqual(out, "House \"Haus 1\" moved from trip \"Autumn\" to \"Summer\". It is still tracked.")

    def test_german(self):
        import trip_parse as tp
        self.skiing()
        self.tracked()
        import trip_handlers
        out = trip_handlers.handle_trip_intent(self.storage, SCOPE, "+49",
                                               tp.TripAssign(listing="1", trips=["skiing"]), "de")
        self.assertIn("Anforderungen von \"Skiing\":", out)


class TripChangeTest(FlowBase):
    """Spec 014 task 18 (FR6, FR8, FR20, NFR Honest): re-check after a trip setting changes."""

    def run_intent(self, intent, lang="en"):
        import trip_handlers
        return trip_handlers.handle_trip_intent(self.storage, SCOPE, "+49", intent, lang)

    def price_need(self, trip, limit=1000):
        from requirement_parse import Condition
        cond = Condition(kind="number", subject="total_price", op="<=", number=limit, unit="€")
        return rs.put(self.conn(), SCOPE, trip.id, "total price", cond)[0]

    def read(self, row, trip, total, when):
        """What the nightly check of spec 013 stores for (house, trip) after reading the page."""
        ts.save_check_state(self.conn(), SCOPE, row["id"], trip.id,
                            {"total_price": total, "currency": "EUR", "available": True}, None, None, when)

    def test_fr20_guests_change_alerts_then_only_confirms(self):
        import trip_parse as tp
        t = self.trip(guests=8)
        self.house("Haus 1", t, {"max_guests": "10"})
        h2 = self.house("Haus 2", t, {"max_guests": "8"})
        reply = self.run_intent(tp.TripUpdate(trip="skiing", guests=10))
        confirm, alert = reply.split("\n\n", 1)
        self.assertEqual(confirm, 'Trip "Skiing" updated (2027-02-01 - 2027-02-08, 10 guests).')
        self.assertIn('After the change to "Skiing"', alert)
        self.assertIn("Haus 2", alert)
        self.assertIn("at least 10 guests", alert)
        self.assertNotIn("Haus 1", alert)
        self.assertEqual(rs.get_results(self.conn(), SCOPE, t.id, h2["id"])["guests"][0], "not_met")
        reply = self.run_intent(tp.TripUpdate(trip="skiing", guests=8))
        self.assertEqual(reply, 'Trip "Skiing" updated (2027-02-01 - 2027-02-08, 8 guests).')

    def test_fr6_stored_result_met_after_change_to_8(self):
        import trip_parse as tp
        t = self.trip(guests=10)
        row = self.house("Haus 1", t, {"max_guests": "8"})
        self.assertIn("Haus 1", self.run_intent(tp.TripUpdate(trip="skiing", guests=9)))
        self.assertEqual(rs.get_results(self.conn(), SCOPE, t.id, row["id"])["guests"][0], "not_met")
        self.run_intent(tp.TripUpdate(trip="skiing", guests=8))
        self.assertEqual(rs.get_results(self.conn(), SCOPE, t.id, row["id"])["guests"][0], "met")

    def test_fr20_address_change_without_road_route(self):
        import trip_parse as tp
        t = self.trip("Summer", address="Stuttgart", geo=STUTTGART)
        self.need(t, "drive time", "max 5 h")
        self.house("Haus 4", t, coords=FUNCHAL)
        self.geocode.return_value = (32.66, -16.92)
        self.drive.return_value = None  # no road route
        import trip_handlers
        reply = trip_handlers.handle_trip_intent(self.storage, SCOPE, "+49",
                                                 tp.TripUpdate(trip="summer", address="Funchal"), "en",
                                                 geocode=lambda _a: (32.66, -16.92))
        _confirm, alert = reply.split("\n\n", 1)
        self.assertIn("Haus 4", alert)
        self.assertIn("drive time", alert)
        self.assertIn("unknown", alert)
        self.assertIn("no road route", alert)

    def test_rename_rechecks_nothing(self):
        import trip_parse as tp
        t = self.trip(guests=10)
        row = self.house("Haus 1", t, {"max_guests": "8"})
        with mock.patch.object(rc, "recheck_after_trip_change") as recheck:
            reply = self.run_intent(tp.TripUpdate(trip="skiing", name="Ski 2027"))
        recheck.assert_not_called()
        self.assertEqual(reply, 'Trip "Ski 2027" updated (2027-02-01 - 2027-02-08, 10 guests).')
        self.assertEqual(rs.get_results(self.conn(), SCOPE, t.id, row["id"]), {})

    def test_trip_without_requirements_replies_as_before(self):
        import trip_parse as tp
        self.trip("Summer")
        reply = self.run_intent(tp.TripUpdate(trip="summer", start=date(2027, 7, 1), end=date(2027, 7, 8)))
        self.assertEqual(reply, 'Trip "Summer" updated (2027-07-01 - 2027-07-08).')

    def test_honest_dates_change_price_unknown_until_nightly_read(self):
        import trip_parse as tp
        from scrape_types import ScrapeResult
        t = self.trip()
        price = self.price_need(t)
        avail = self.need(t, "available", "yes")
        row = self.house("Haus 1", t)
        self.read(row, t, 800.0, "2026-12-29 02:00:00")  # read for the old dates
        self.assertEqual(self.statuses(rc.check_trip(self.storage, SCOPE, t)[0][1]),
                         [("total price", "met"), ("available", "met")])
        reply = self.run_intent(tp.TripUpdate(trip="skiing", start=date(2027, 3, 1), end=date(2027, 3, 8)))
        _confirm, alert = reply.split("\n\n", 1)
        self.assertIn("total price", alert)
        self.assertIn("not checked for the new dates or guest count yet", alert)
        stored = rs.get_results(self.conn(), SCOPE, t.id, row["id"])
        self.assertEqual(stored[f"req:{price.id}"][0], "unknown")
        self.assertEqual(stored[f"req:{avail.id}"][0], "unknown")
        res = dict((req.id, r) for req, r in rc.check_trip(self.storage, SCOPE, t)[0][1])
        self.assertEqual(res[price.id].reason, "trip_changed")
        # The old read stays for spec 013 (price display, change detection).
        self.assertEqual(ts.get_check_state(self.conn(), row["id"], t.id)["total_price"], 800.0)
        # The nightly check reads the new dates: decided from the fresh read.
        self.read(row, t, 1200.0, "2026-12-30 02:00:00")
        messages = rc.after_poll(self.storage, [(row, True, ScrapeResult())], today=date(2026, 12, 30))
        self.assertEqual(len(messages), 1)
        stored = rs.get_results(self.conn(), SCOPE, t.id, row["id"])
        self.assertEqual(stored[f"req:{price.id}"][0], "not_met")
        self.assertEqual(stored[f"req:{avail.id}"][0], "met")
        # A second night with the same read sends nothing.
        self.assertEqual(rc.after_poll(self.storage, [(row, True, ScrapeResult())], today=date(2026, 12, 30)), [])

    def test_honest_german_reason(self):
        import trip_parse as tp
        t = self.trip()
        self.price_need(t)
        row = self.house("Haus 1", t)
        self.read(row, t, 800.0, "2026-12-29 02:00:00")
        reply = self.run_intent(tp.TripUpdate(trip="skiing", start=date(2027, 3, 1), end=date(2027, 3, 8)), "de")
        self.assertIn("für die neuen Daten oder Gästezahl noch nicht geprüft", reply)

    def test_honest_window_change_and_same_dates(self):
        import trip_parse as tp
        t = self.trip()
        price = self.price_need(t)
        row = self.house("Haus 1", t)
        self.read(row, t, 800.0, "2026-12-29 02:00:00")
        # The same dates again: the read still holds.
        self.assertNotIn("\n\n", self.run_intent(
            tp.TripUpdate(trip="skiing", start=date(2027, 2, 1), end=date(2027, 2, 8))))
        self.run_intent(tp.TripUpdate(trip="skiing", window=(date(2027, 1, 1), date(2027, 12, 31), ())))
        self.run_intent(tp.TripUpdate(trip="skiing", start=date(2027, 2, 1), end=date(2027, 2, 8)))
        res = dict((req.id, r) for req, r in rc.check_trip(self.storage, SCOPE, t)[0][1])
        self.assertEqual((res[price.id].status, res[price.id].reason), ("unknown", "trip_changed"))

    def test_honest_guests_change_price_unknown_same_guests_not_stale(self):
        import trip_parse as tp
        t = self.trip(guests=4)
        price = self.price_need(t)
        row = self.house("Haus 1", t, {"max_guests": "10"})
        self.read(row, t, 800.0, "2026-12-29 02:00:00")  # read for 4 guests
        # The same guest count again: the read still holds.
        self.assertEqual(self.run_intent(tp.TripUpdate(trip="skiing", guests=4)),
                         'Trip "Skiing" updated (2027-02-01 - 2027-02-08, 4 guests).')
        self.assertFalse(ts.get_check_state(self.conn(), row["id"], t.id)["dates_stale"])
        reply = self.run_intent(tp.TripUpdate(trip="skiing", guests=6))
        self.assertIn("total price", reply)
        self.assertIn("not checked for the new dates or guest count yet", reply)
        res = dict((req.id, r) for req, r in rc.check_trip(self.storage, SCOPE, t)[0][1])
        self.assertEqual((res[price.id].status, res[price.id].reason), ("unknown", "trip_changed"))
        self.read(row, t, 900.0, "2026-12-30 02:00:00")  # the nightly read for 6 guests
        res = dict((req.id, r) for req, r in rc.check_trip(self.storage, SCOPE, t)[0][1])
        self.assertEqual(res[price.id].status, "met")


if __name__ == "__main__":
    unittest.main()
