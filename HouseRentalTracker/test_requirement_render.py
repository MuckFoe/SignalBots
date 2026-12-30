"""Spec 014 task 12: requirement texts in German and English (pure)."""

import unittest
from datetime import date

import listing_facts as lf
import requirement_render as rr
from requirement_check import MET, NOT_MET, UNKNOWN, Result
from requirement_parse import Condition
from requirement_store import Requirement
from trip_store import Trip


def _trip(**kw):
    base = dict(id=1, scope_id="s", name="2027-Familie", start_date=None, end_date=None, guests=10,
                start_address="Stuttgart", start_geo=None, ended_notified=None, created_at="")
    base.update(kw)
    return Trip(**base)


GUESTS = Requirement(0, 1, "guests", Condition("number", "guests", ">=", 10.0))
SAUNA = Requirement(1, 1, "sauna", Condition("yes_no", "amenity:sauna", wanted=True))
BEDROOMS = Requirement(2, 1, "bedrooms", Condition("number", "bedrooms", ">=", 5.0))
PRICE = Requirement(3, 1, "price per night", Condition("number", "price_per_night", "<=", 400.0, "€"))
LAKE = Requirement(4, 1, "lake view", Condition("text", "text", text="lake view"))
CROW = Requirement(5, 1, "straight-line distance", Condition("number", "crow_distance", "<=", 3000.0, "km"))
DRIVE = Requirement(6, 1, "drive time", Condition("number", "drive_time", "<=", 300.0, "h"))
PETS = Requirement(7, 1, "pets allowed", Condition("yes_no", "rule:pets", wanted=True))

HOUSE1 = {"label": "Chalet Alpenblick", "idx": 1}
HOUSE2 = {"label": "Haus am See", "idx": 2}
HOUSE3 = {"label": "Hütte", "idx": 3}


def _fact(mark, key, value):
    return lf.Fact(id=1, scope_id="s", listing_id=1, mark=mark, fact_key=key, value=value, note_text=None,
                   author_member_id=None, source=None, recorded_at="2026-12-01")


class SettingsTests(unittest.TestCase):
    def test_fr1_one_message_shows_everything(self):
        trip = _trip(window_start=date(2027, 1, 1), window_end=date(2027, 12, 31), window_skip=(5, 6, 7))
        text = rr.settings_text(trip, [GUESTS, SAUNA, BEDROOMS], "de")
        self.assertIn("2027-Familie", text)
        self.assertIn("10", text)
        self.assertIn("ohne Mai–Juli", text)
        self.assertIn("Stuttgart", text)
        self.assertIn("sauna: ja", text)
        self.assertIn("bedrooms: mindestens 5", text)

    def test_fr1_exact_dates(self):
        trip = _trip(start_date=date(2027, 2, 1), end_date=date(2027, 2, 8))
        self.assertIn("2027-02-01 – 2027-02-08", rr.settings_text(trip, [], "en"))

    def test_fr1_unset_settings_show_not_set(self):
        trip = _trip(name="Summer", guests=None, start_address=None)
        text = rr.settings_text(trip, [], "en")
        self.assertIn("Guests: not set", text)
        self.assertIn("Time: not set", text)
        self.assertIn("Start address: not set", text)
        self.assertIn("Requirements: none", text)
        de = rr.settings_text(trip, [], "de")
        self.assertIn("Gäste: nicht festgelegt", de)

    def test_fr16_name_as_written_in_english(self):
        sauna = Requirement(9, 1, "Sauna", Condition("yes_no", "amenity:sauna", wanted=True))
        text = rr.settings_text(_trip(name="Skifahren"), [sauna], "en")
        self.assertIn("Sauna: yes", text)
        self.assertIn("Requirements", text)


class ConfirmationTests(unittest.TestCase):
    def test_added(self):
        text = rr.added_text("Skiing", BEDROOMS, "en")
        self.assertIn("bedrooms: at least 5", text)
        self.assertIn("Skiing", text)

    def test_fr16_added_english_name_as_written(self):
        sauna = Requirement(9, 1, "Sauna", Condition("yes_no", "amenity:sauna", wanted=True))
        text = rr.added_text("Skifahren", sauna, "en")
        self.assertIn("Sauna: yes", text)
        self.assertIn("added", text)

    def test_fr3_replaced(self):
        new = Requirement(2, 1, "bedrooms", Condition("number", "bedrooms", ">=", 4.0))
        text = rr.added_text("Skiing", new, "en", replaced=BEDROOMS)
        self.assertIn("replaced", text)
        self.assertIn("at least 5", text)
        self.assertIn("at least 4", text)
        self.assertIn("ersetzt", rr.added_text("Skiing", new, "de", replaced=BEDROOMS))

    def test_fr4_removed_and_unknown(self):
        self.assertIn("sauna", rr.removed_text("Skiing", "sauna", "en"))
        self.assertIn("removed", rr.removed_text("Skiing", "sauna", "en"))
        text = rr.not_found_text("Skiing", "pool", "en")
        self.assertIn("Skiing has no requirement \"pool\"", text)
        self.assertIn("pool", rr.not_found_text("Skiing", "pool", "de"))

    def test_fr5_fr18_asks(self):
        self.assertIn("bedrooms nice", rr.unreadable_text("bedrooms nice", "en"))
        self.assertIn("straight-line", rr.flight_time_text("en"))
        self.assertIn("Luftlinie", rr.flight_time_text("de"))

    def test_fr6_guests_not_removable(self):
        self.assertIn("guest count", rr.guests_not_removable_text("Skiing", "en"))


class ResultLineTests(unittest.TestCase):
    def test_fr9_value_and_page_mark(self):
        res = Result(MET, "6", _fact("page", "bedrooms", "6"), "page")
        line = rr.result_line(BEDROOMS, res, "en")
        self.assertTrue(line.startswith("✓"))
        self.assertIn("6", line)
        self.assertIn("listing page", line)
        self.assertIn("Inserat", rr.result_line(BEDROOMS, res, "de"))

    def test_not_met_and_unknown_marks(self):
        self.assertTrue(rr.result_line(SAUNA, Result(NOT_MET, "no", None, "note"), "en").startswith("✗"))
        line = rr.result_line(SAUNA, Result(UNKNOWN, reason="no_fact"), "en")
        self.assertTrue(line.startswith("?"))
        self.assertIn("unknown", line)

    def test_fr19_unknown_reasons(self):
        line = rr.result_line(DRIVE, Result(UNKNOWN, reason="no_route"), "en")
        self.assertIn("no road route", line)
        for reason in ("no_fact", "no_route", "routing_down", "no_start", "currency", "no_window_search",
                       "no_text", "llm_down"):
            for lang in ("de", "en"):
                text = rr.reason_text(reason, lang)
                self.assertNotEqual(reason, text)
                self.assertIn(text, rr.result_line(DRIVE, Result(UNKNOWN, reason=reason), lang))

    def test_fr18_crow_computed(self):
        res = Result(MET, "1900 km", None, "computed")
        line = rr.result_line(CROW, res, "en")
        self.assertIn("1900 km", line)
        self.assertIn("computed", line)
        why = rr.why_text(HOUSE1, CROW, res, "en")
        self.assertIn("about 1900 km", why)
        self.assertIn("computed", why)

    def test_fr22_quote(self):
        res = Result(MET, "Panoramablick auf den See", None, "page", quote="Panoramablick auf den See")
        self.assertIn("\"Panoramablick auf den See\"", rr.result_line(LAKE, res, "en"))
        self.assertIn("\"Panoramablick auf den See\"", rr.why_text(HOUSE1, LAKE, res, "de"))

    def test_fr9_why_names_value_and_page(self):
        res = Result(MET, "6", _fact("page", "bedrooms", "6"), "page")
        why = rr.why_text(HOUSE1, BEDROOMS, res, "en")
        self.assertIn("6", why)
        self.assertIn("listing page", why)
        self.assertIn("met", why)
        self.assertIn("House 1", why)

    def test_guests_label(self):
        line = rr.result_line(GUESTS, Result(NOT_MET, "8", None, "page"), "en")
        self.assertIn("at least 10 guests", line)
        self.assertIn("mindestens 10 Gäste", rr.result_line(GUESTS, Result(NOT_MET, "8"), "de"))

    def test_period(self):
        res = Result(MET, "380 €", None, "check", period=(date(2027, 9, 4), date(2027, 9, 11)))
        self.assertIn("2027-09-04 – 2027-09-11", rr.result_line(PRICE, res, "en"))


class BlockTests(unittest.TestCase):
    def test_fr11_added_house_lines(self):
        text = rr.house_added_text("Skiing", [(SAUNA, Result(MET, "yes", None, "page")),
                                              (BEDROOMS, Result(NOT_MET, "4", None, "page"))], "en")
        self.assertIn("✓ sauna", text)
        self.assertIn("✗ bedrooms", text)
        self.assertEqual(rr.house_added_text("Summer", [], "en"), "")

    def test_fr13_check_shows_every_house_and_requirement(self):
        res = [(SAUNA, Result(MET)), (BEDROOMS, Result(NOT_MET, "4")), (LAKE, Result(UNKNOWN, reason="no_text"))]
        text = rr.check_trip_text("Skiing", [(HOUSE1, res), (HOUSE2, res)], "en")
        self.assertIn("House 1 \"Chalet Alpenblick\"", text)
        self.assertIn("House 2 \"Haus am See\"", text)
        self.assertEqual(text.count("sauna"), 2)
        self.assertEqual(text.count("lake view"), 2)
        self.assertIn("Unterkunft 1", rr.check_trip_text("Skiing", [(HOUSE1, res)], "de"))

    def test_check_empty(self):
        self.assertIn("no houses", rr.check_trip_text("Skiing", [], "en"))

    def test_fr12_recheck_block_sums_up_unchanged(self):
        changed = [(HOUSE1, [(PETS, Result(MET))]), (HOUSE2, [(PETS, Result(UNKNOWN, reason="no_fact"))])]
        text = rr.recheck_text("Skiing", changed, [HOUSE3], "en")
        self.assertIn("House 1", text)
        self.assertIn("House 2", text)
        self.assertEqual(text.count("pets: yes"), 2)
        self.assertEqual(len([l for l in text.splitlines() if "Hütte" in l]), 1)
        self.assertIn("unchanged", text.lower())
        self.assertNotIn("unchanged", rr.recheck_text("Skiing", changed, [], "en").lower())
        self.assertIn("unverändert", rr.recheck_text("Skiing", changed, [HOUSE3], "de").lower())

    def test_fr12_no_houses(self):
        self.assertEqual(rr.recheck_text("Skiing", [], [], "en"), "")


class SummaryTests(unittest.TestCase):
    def test_fr14_summary(self):
        res = [(GUESTS, Result(MET)), (BEDROOMS, Result(MET)), (PETS, Result(MET)), (SAUNA, Result(NOT_MET))]
        self.assertEqual(rr.summary_line(res, "en"), "3 met, 1 not met: sauna")
        self.assertEqual(rr.summary_line(res, "de"), "3 erfüllt, 1 nicht erfüllt: sauna")

    def test_summary_with_unknown(self):
        res = [(BEDROOMS, Result(MET)), (LAKE, Result(UNKNOWN)), (SAUNA, Result(NOT_MET)), (PETS, Result(NOT_MET))]
        self.assertEqual(rr.summary_line(res, "en"), "1 met, 1 unknown, 2 not met: sauna, pets allowed")
        self.assertEqual(rr.summary_line([(BEDROOMS, Result(MET))], "en"), "1 met")
        self.assertEqual(rr.summary_line([], "en"), "")

    def test_summary_accepts_stored_status_strings(self):
        self.assertEqual(rr.summary_line([(SAUNA, "not_met"), (BEDROOMS, "met")], "en"), "1 met, 1 not met: sauna")


class AlertTests(unittest.TestCase):
    def test_fr15_price_no_longer_met(self):
        text = rr.change_alert("Skiing", HOUSE1, [(PRICE, MET, "380 €", Result(NOT_MET, "420 €", None, "check"))],
                               "en")
        self.assertIn("House 1", text)
        self.assertIn("no longer meets", text)
        self.assertIn("price per night: at most 400 €", text)
        self.assertIn("Skiing", text)
        self.assertIn("380 € → 420 €", text)

    def test_fr15_met_to_unknown(self):
        text = rr.change_alert("Skiing", HOUSE2, [(SAUNA, MET, "yes", Result(UNKNOWN, reason="no_fact"))], "en")
        self.assertIn("sauna", text)
        self.assertIn("House 2", text)
        self.assertIn("from met to unknown", text)
        de = rr.change_alert("Skiing", HOUSE2, [(SAUNA, MET, "yes", Result(UNKNOWN, reason="no_fact"))], "de")
        self.assertIn("von erfüllt zu unbekannt", de)

    def test_fr15_now_met_and_several(self):
        text = rr.change_alert("Skiing", HOUSE1, [
            (PRICE, NOT_MET, "420 €", Result(MET, "380 €")),
            (SAUNA, UNKNOWN, None, Result(MET, "yes", None, "page")),
        ], "en")
        self.assertIn("now meets", text)
        self.assertIn("420 € → 380 €", text)
        self.assertIn("from unknown to met", text)
        self.assertEqual(rr.change_alert("Skiing", HOUSE1, [], "en"), "")

    def test_fr20_trip_change_alert(self):
        text = rr.trip_change_alert("Skiing", [(HOUSE2, [(GUESTS, Result(NOT_MET, "8", None, "page"))])], "en")
        self.assertIn("House 2", text)
        self.assertIn("at least 10 guests", text)
        self.assertIn("not met", text)
        self.assertNotIn("House 1", text)

    def test_fr20_unknown_drive_time_and_met_filtered(self):
        text = rr.trip_change_alert("Summer", [(HOUSE1, [(DRIVE, Result(UNKNOWN, reason="no_route")),
                                                         (SAUNA, Result(MET))])], "en")
        self.assertIn("drive time", text)
        self.assertIn("no road route", text)
        self.assertNotIn("sauna", text)

    def test_fr20_empty(self):
        self.assertEqual(rr.trip_change_alert("Skiing", [], "en"), "")
        self.assertEqual(rr.trip_change_alert("Skiing", [(HOUSE1, [(SAUNA, Result(MET))])], "de"), "")


class HouseNameTests(unittest.TestCase):
    def test_house_name_without_number(self):
        self.assertEqual(rr.house_name({"label": "Chalet"}, "en"), "House \"Chalet\"")
        self.assertEqual(rr.house_name({"label": "Chalet", "idx": 4}, "de"), "Unterkunft 4 \"Chalet\"")

    def test_sqlite_row(self):
        import sqlite3
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT 'Chalet' AS label").fetchone()
        self.assertEqual(rr.house_name(row, "en"), "House \"Chalet\"")


if __name__ == "__main__":
    unittest.main()
