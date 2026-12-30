"""Pure ``requirement_check.decide`` (spec 014 FR6-FR8, FR17-FR19, FR22)."""

import unittest
from datetime import date
from unittest import mock

import listing_facts as lf
import requirement_check as rc
from requirement_llm import PageAnswer
from requirement_parse import Condition
from trip_store import Trip

MUNICH = (48.137, 11.575)
STUTTGART = (48.775, 9.182)
LISBON = (38.722, -9.139)


def trip(**kw):
    base = dict(id=1, scope_id="g", name="Skiing", start_date=date(2027, 2, 1), end_date=date(2027, 2, 8),
                guests=10, start_address="Munich", start_geo=None, ended_notified=None, created_at="")
    base.update(kw)
    return Trip(**base)


WINDOW_TRIP = dict(start_date=None, end_date=None, window_start=date(2027, 1, 1), window_end=date(2027, 12, 31))


def fact(key, value, mark="page", fid=1):
    return lf.Fact(fid, "g", 7, mark, key, value, None, None, None)


def view(file=(), snapshot=None, answers=None, drive=None, coords=None, start_geo=None, **kw):
    return rc.FactView(list(file), snapshot, answers or {}, drive, coords, start_geo, **kw)


def num(subject, op, n, unit=None):
    return Condition("number", subject, op=op, number=float(n), unit=unit)


def yes_no(subject, wanted=True):
    return Condition("yes_no", subject, wanted=wanted)


class GuestsTest(unittest.TestCase):
    def test_fr6_follows_guest_count(self):
        v = view([fact("max_guests", "8")])
        r = rc.decide(num("guests", ">=", 10), v, trip(guests=10))
        self.assertEqual(r.status, "not_met")
        self.assertEqual(r.value, "8")
        self.assertEqual(r.source, "page")
        self.assertEqual(r.fact.fact_key, "max_guests")
        self.assertEqual(rc.decide(num("guests", ">=", 8), v, trip(guests=8)).status, "met")

    def test_no_max_guests_is_unknown(self):
        r = rc.decide(num("guests", ">=", 8), view(), trip())
        self.assertEqual((r.status, r.reason), ("unknown", "no_fact"))


class NumberFactTest(unittest.TestCase):
    def test_bedrooms_from_page(self):
        r = rc.decide(num("bedrooms", ">=", 5), view([fact("bedrooms", "6")]), trip())
        self.assertEqual((r.status, r.value, r.source), ("met", "6", "page"))

    def test_note_wins_over_page(self):
        v = view([fact("bedrooms", "6", "page", 1), fact("bedrooms", "4", "note", 2)])
        r = rc.decide(num("bedrooms", ">=", 5), v, trip())
        self.assertEqual((r.status, r.value, r.source), ("not_met", "4", "note"))

    def test_ops(self):
        v = view([fact("bathrooms", "2")])
        for op, n, want in ((">", 2, "not_met"), ("<", 3, "met"), ("<=", 2, "met"), ("=", 2, "met"),
                            ("=", 3, "not_met"), (">=", 3, "not_met")):
            self.assertEqual(rc.decide(num("bathrooms", op, n), v, trip()).status, want, (op, n))

    def test_unreadable_value_is_unknown(self):
        r = rc.decide(num("beds", ">=", 4), view([fact("beds", "many")]), trip())
        self.assertEqual((r.status, r.reason), ("unknown", "no_fact"))


class PriceTest(unittest.TestCase):
    def test_price_from_snapshot(self):
        snap = {"price_per_night": 380.0, "total_price": 2660.0, "currency": "EUR"}
        r = rc.decide(num("price_per_night", "<=", 400, "€"), view(snapshot=snap), trip())
        self.assertEqual((r.status, r.value, r.source, r.fact), ("met", "380 €", "check", None))
        r = rc.decide(num("total_price", "<=", 2000, "€"), view(snapshot=snap), trip())
        self.assertEqual((r.status, r.value), ("not_met", "2660 €"))

    def test_other_currency_is_unknown(self):
        snap = {"price_per_night": 300.0, "currency": "CHF"}
        r = rc.decide(num("price_per_night", "<=", 400, "€"), view(snapshot=snap), trip())
        self.assertEqual((r.status, r.reason), ("unknown", "currency"))

    def test_no_snapshot_or_no_price_is_unknown(self):
        for snap in (None, {"price_per_night": None, "currency": "EUR"}):
            r = rc.decide(num("price_per_night", "<=", 400, "€"), view(snapshot=snap), trip())
            self.assertEqual((r.status, r.reason), ("unknown", "no_fact"))

    def test_available(self):
        r = rc.decide(yes_no("available"), view(snapshot={"available": True}), trip())
        self.assertEqual((r.status, r.source), ("met", "check"))
        self.assertEqual(rc.decide(yes_no("available"), view(snapshot={"available": False}), trip()).status,
                         "not_met")
        self.assertEqual(rc.decide(yes_no("available"), view(snapshot={}), trip()).reason, "no_fact")


class WindowTest(unittest.TestCase):
    def test_fr17_window_only_price_and_available_unknown(self):
        snap = {"price_per_night": 300.0, "currency": "EUR", "available": True}
        t = trip(**WINDOW_TRIP)
        for cond in (num("price_per_night", "<=", 400, "€"), num("total_price", "<=", 4000, "€"),
                     yes_no("available")):
            r = rc.decide(cond, view(snapshot=snap), t)
            self.assertEqual((r.status, r.reason), ("unknown", "no_window_search"), cond)

    def test_window_search_seam_is_called_and_returns_none(self):
        row = {"id": 7}
        cond = num("price_per_night", "<=", 400, "€")
        t = trip(**WINDOW_TRIP)
        self.assertIsNone(rc.window_search(t, row, cond))
        with mock.patch.object(rc, "window_search", return_value=None) as seam:
            rc.decide(cond, view(listing_row=row), t)
        seam.assert_called_once_with(t, row, cond)

    def test_window_only_other_subjects_decided_as_usual(self):
        r = rc.decide(num("bedrooms", ">=", 5), view([fact("bedrooms", "6")]), trip(**WINDOW_TRIP))
        self.assertEqual(r.status, "met")


class DriveTimeTest(unittest.TestCase):
    def test_fr8_per_trip(self):
        cond = num("drive_time", "<", 240, "h")
        r = rc.decide(cond, view(drive=180), trip(start_address="Munich"))
        self.assertEqual((r.status, r.value, r.source), ("met", "3 h", "check"))
        r = rc.decide(cond, view(drive=300), trip(start_address="Stuttgart"))
        self.assertEqual((r.status, r.value), ("not_met", "5 h"))

    def test_derived_fact_for_start(self):
        cond = num("drive_time", "<=", 240, "h")
        f = fact(lf.drive_time_key("Munich"), "200 min (250 km)", "looked_up")
        other = fact(lf.drive_time_key("Stuttgart"), "500 min (600 km)", "looked_up", 2)
        r = rc.decide(cond, view([other, f]), trip(start_address="munich"))
        self.assertEqual((r.status, r.value, r.source, r.fact), ("met", "3 h 20 min", "looked_up", f))

    def test_fr19_no_route_and_routing_down(self):
        cond = num("drive_time", "<=", 300, "h")
        for status in ("no_route", "routing_down"):
            r = rc.decide(cond, view(route_status=status), trip())
            self.assertEqual((r.status, r.reason), ("unknown", status))

    def test_no_start(self):
        r = rc.decide(num("drive_time", "<=", 300, "h"), view(), trip(start_address=None))
        self.assertEqual((r.status, r.reason), ("unknown", "no_start"))

    def test_nothing_known(self):
        r = rc.decide(num("drive_time", "<=", 300, "h"), view(), trip())
        self.assertEqual((r.status, r.reason), ("unknown", "no_fact"))


class CrowDistanceTest(unittest.TestCase):
    def test_fr18_computed(self):
        cond = num("crow_distance", "<=", 3000, "km")
        r = rc.decide(cond, view(coords=LISBON, start_geo=STUTTGART), trip(start_address="Stuttgart"))
        self.assertEqual((r.status, r.source), ("met", "computed"))
        km = int(r.value.split()[0])
        self.assertTrue(1800 <= km <= 2000, r.value)
        self.assertTrue(r.value.endswith(" km"))
        r = rc.decide(num("crow_distance", "<", 1000, "km"), view(coords=LISBON, start_geo=STUTTGART), trip())
        self.assertEqual(r.status, "not_met")

    def test_fr19_madeira_drive_unknown_distance_decided(self):
        v = view(coords=(32.65, -16.91), start_geo=STUTTGART, route_status="no_route")
        t = trip(start_address="Stuttgart")
        self.assertEqual(rc.decide(num("drive_time", "<=", 300, "h"), v, t).reason, "no_route")
        self.assertEqual(rc.decide(num("crow_distance", "<=", 3000, "km"), v, t).status, "met")

    def test_missing_coords_or_start(self):
        cond = num("crow_distance", "<=", 3000, "km")
        r = rc.decide(cond, view(coords=LISBON), trip(start_address=None))
        self.assertEqual(r.reason, "no_start")
        r = rc.decide(cond, view(coords=LISBON), trip(start_address="Nowhere"))
        self.assertEqual(r.reason, "no_start")
        r = rc.decide(cond, view(start_geo=MUNICH), trip())
        self.assertEqual(r.reason, "no_fact")

    def test_stored_computed_fact_used_without_coords(self):
        f = fact(lf.crow_distance_key("Munich"), "1950 km", "computed")
        r = rc.decide(num("crow_distance", "<=", 3000, "km"), view([f], start_geo=MUNICH), trip())
        self.assertEqual((r.status, r.value, r.source, r.fact), ("met", "1950 km", "computed", f))


class YesNoTest(unittest.TestCase):
    def test_page_fact(self):
        r = rc.decide(yes_no("amenity:sauna"), view([fact("amenity:sauna", "yes")]), trip())
        self.assertEqual((r.status, r.value, r.source), ("met", "yes", "page"))
        r = rc.decide(yes_no("amenity:sauna"), view([fact("amenity:sauna", "no")]), trip())
        self.assertEqual(r.status, "not_met")

    def test_wanted_false(self):
        cond = yes_no("amenity:stairs", wanted=False)
        self.assertEqual(rc.decide(cond, view([fact("amenity:stairs", "yes")]), trip()).status, "not_met")
        self.assertEqual(rc.decide(cond, view([fact("amenity:stairs", "no")]), trip()).status, "met")

    def test_rules(self):
        v_no = view([fact("rule:pets", "no")])
        self.assertEqual(rc.decide(yes_no("rule:pets"), v_no, trip()).status, "not_met")
        self.assertEqual(rc.decide(yes_no("rule:pets", False), v_no, trip()).status, "met")
        v_yes = view(answers={3: PageAnswer("has", "Hunde willkommen")}, has_text=True)
        r = rc.decide(yes_no("rule:pets"), v_yes, trip(), req_id=3)
        self.assertEqual((r.status, r.quote), ("met", "Hunde willkommen"))

    def test_fr7_not_stated_is_unknown(self):
        v = view(answers={4: PageAnswer("not_stated", None)}, has_text=True)
        r = rc.decide(yes_no("amenity:sauna"), v, trip(), req_id=4)
        self.assertEqual((r.status, r.reason), ("unknown", "no_fact"))

    def test_fr22_page_answers(self):
        cond = yes_no("amenity:ski_storage")
        cases = {
            "has": ("met", None), "has_not": ("not_met", None), "not_stated": ("unknown", "no_fact"),
        }
        for verdict, (status, reason) in cases.items():
            quote = None if verdict == "not_stated" else "kein Skikeller"
            v = view(answers={5: PageAnswer(verdict, quote)}, has_text=True)
            r = rc.decide(cond, v, trip(), req_id=5)
            self.assertEqual((r.status, r.reason), (status, reason), verdict)
            if status != "unknown":
                self.assertEqual((r.source, r.quote, r.fact), ("page", "kein Skikeller", None))

    def test_fr22_no_answer(self):
        cond = yes_no("amenity:ski_storage")
        r = rc.decide(cond, view(answers={5: None}, has_text=True), trip(), req_id=5)
        self.assertEqual((r.status, r.reason), ("unknown", "llm_down"))
        r = rc.decide(cond, view(answers={5: None}), trip(), req_id=5)
        self.assertEqual((r.status, r.reason), ("unknown", "no_text"))
        r = rc.decide(cond, view(has_text=True), trip())
        self.assertEqual((r.status, r.reason), ("unknown", "llm_down"))

    def test_source_order_note_then_page_then_llm(self):
        cond = yes_no("amenity:sauna")
        answers = {1: PageAnswer("has_not", "keine Sauna")}
        v = view([fact("amenity:sauna", "no", "page", 1), fact("amenity:sauna", "ja", "note", 2)],
                 answers=answers, has_text=True)
        r = rc.decide(cond, v, trip(), req_id=1)
        self.assertEqual((r.status, r.source), ("met", "note"))
        v = view([fact("amenity:sauna", "yes", "page", 1)], answers=answers, has_text=True)
        r = rc.decide(cond, v, trip(), req_id=1)
        self.assertEqual((r.status, r.source), ("met", "page"))
        self.assertIsNone(r.quote)

    def test_unclear_note_falls_through(self):
        cond = yes_no("amenity:sauna")
        v = view([fact("amenity:sauna", "maybe", "note"), fact("amenity:sauna", "yes", "page", 2)])
        self.assertEqual(rc.decide(cond, v, trip()).source, "page")


class TextTest(unittest.TestCase):
    cond = Condition("text", "text", text="lake view")

    def test_fr22_quote(self):
        v = view(answers={9: PageAnswer("has", "Panoramablick auf den See")}, has_text=True)
        r = rc.decide(self.cond, v, trip(), req_id=9)
        self.assertEqual((r.status, r.source, r.quote), ("met", "page", "Panoramablick auf den See"))

    def test_unknown_reasons(self):
        r = rc.decide(self.cond, view(answers={9: PageAnswer("not_stated", None)}, has_text=True), trip(), req_id=9)
        self.assertEqual(r.reason, "no_fact")
        self.assertEqual(rc.decide(self.cond, view(), trip(), req_id=9).reason, "no_text")
        self.assertEqual(rc.decide(self.cond, view(has_text=True), trip(), req_id=9).reason, "llm_down")

    def test_note_wins(self):
        note = fact(rc.text_note_key(self.cond), "no", "note")
        v = view([note], answers={9: PageAnswer("has", "Seeblick")}, has_text=True)
        r = rc.decide(self.cond, v, trip(), req_id=9)
        self.assertEqual((r.status, r.source, r.fact), ("not_met", "note", note))


if __name__ == "__main__":
    unittest.main()
