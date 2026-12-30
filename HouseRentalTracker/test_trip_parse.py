import unittest
from datetime import date

from trip_parse import (
    Clarify, TripAssign, TripCheck, TripCreate, TripDelete, TripList, TripsList,
    TripMove, TripRequire, TripSettings, TripUnassign, TripUnrequire, TripUpdate,
    parse_trip_command,
)
from utils import parse_date_range

TODAY = date(2027, 1, 10)
NAMES = ["Skiing", "Summer", "Summer Break"]
REFS = ["1", "2", "3"]


def p(text, names=NAMES):
    return parse_trip_command(text, names, REFS, today=TODAY)


class DateRangeTests(unittest.TestCase):
    def test_short_range(self):
        self.assertEqual(parse_date_range("14.–21.2.", TODAY), (date(2027, 2, 14), date(2027, 2, 21)))

    def test_full_dotted(self):
        self.assertEqual(parse_date_range("14.2.–21.2.", TODAY), (date(2027, 2, 14), date(2027, 2, 21)))

    def test_iso(self):
        self.assertEqual(parse_date_range("2027-02-14 – 2027-02-21", TODAY), (date(2027, 2, 14), date(2027, 2, 21)))

    def test_past_month_rolls_to_next_year(self):
        self.assertEqual(parse_date_range("1.–5.1.", date(2027, 3, 1)), (date(2028, 1, 1), date(2028, 1, 5)))

    def test_year_crossing(self):
        self.assertEqual(parse_date_range("28.12.–3.1.", date(2027, 6, 1)), (date(2027, 12, 28), date(2028, 1, 3)))

    def test_single_date_is_no_range(self):
        self.assertIsNone(parse_date_range("14.2.", TODAY))
        self.assertIsNone(parse_date_range("2027-02-14", TODAY))

    def test_garbage_and_invalid(self):
        self.assertIsNone(parse_date_range("hello", TODAY))
        self.assertIsNone(parse_date_range("31.–40.2.", TODAY))
        self.assertIsNone(parse_date_range("21.–14.2.", TODAY))


class CreateTests(unittest.TestCase):
    def test_fr1_german(self):
        r = p("neuer Trip Skifahren 14.–21.2.")
        self.assertEqual(r, TripCreate(name="Skifahren", start=date(2027, 2, 14), end=date(2027, 2, 21)))
        self.assertIsNone(r.address)
        self.assertIsNone(r.guests)

    def test_english_forms(self):
        for text in ("new trip Beach 1.–8.3.", "trip new Beach 1.–8.3.", "Trip neu Beach 1.–8.3."):
            r = p(text)
            self.assertEqual((r.name, r.start, r.end), ("Beach", date(2027, 3, 1), date(2027, 3, 8)), text)

    def test_guests_and_address(self):
        r = p("trip new Beach 1.–8.3. 4 guests start Munich")
        self.assertEqual((r.name, r.guests, r.address), ("Beach", 4, "Munich"))
        r = p("neuer Trip Strand 4 Gäste ab Berlin Mitte")
        self.assertEqual((r.name, r.guests, r.address, r.start), ("Strand", 4, "Berlin Mitte", None))

    def test_name_only(self):
        self.assertEqual(p("trip new Beach"), TripCreate(name="Beach"))

    def test_no_name(self):
        self.assertIsInstance(p("trip new"), Clarify)


class OtherCommandTests(unittest.TestCase):
    def test_list_trips(self):
        for t in ("trips", "Reisen", " TRIPS "):
            self.assertEqual(p(t), TripsList())

    def test_fr13_list_trip(self):
        self.assertEqual(p("list skiing"), TripList(trip="Skiing"))
        self.assertEqual(p("Liste SUMMER"), TripList(trip="Summer"))

    def test_plain_list_is_none(self):
        self.assertIsNone(p("list"))
        self.assertIsNone(p("liste"))

    def test_not_trip_commands(self):
        for t in ("add https://x.y", "overview", "status", "hello", ""):
            self.assertIsNone(p(t), t)

    def test_update_rename_dates_guests_start(self):
        self.assertEqual(p("trip Skiing rename Winter"), TripUpdate(trip="Skiing", name="Winter"))
        r = p("trip Summer Break dates 1.–8.8.")
        self.assertEqual((r.trip, r.start, r.end), ("Summer Break", date(2027, 8, 1), date(2027, 8, 8)))
        self.assertEqual(p("trip skiing guests 5"), TripUpdate(trip="Skiing", guests=5))
        self.assertEqual(p("trip Skiing start Munich Hbf"), TripUpdate(trip="Skiing", address="Munich Hbf"))

    def test_fr3_start_address_sentence(self):
        self.assertEqual(p("start address for skiing: Munich"), TripUpdate(trip="Skiing", address="Munich"))
        self.assertEqual(p("Startadresse für Skiing: München"), TripUpdate(trip="Skiing", address="München"))

    def test_update_bad_value_clarifies(self):
        self.assertIsInstance(p("trip Skiing dates tomorrow"), Clarify)
        self.assertIsInstance(p("trip Skiing guests many"), Clarify)

    def test_delete(self):
        self.assertEqual(p("trip delete skiing"), TripDelete(trip="Skiing"))
        self.assertEqual(p("trip löschen Summer Break"), TripDelete(trip="Summer Break"))

    def test_assign_unassign(self):
        self.assertEqual(p("trip add 2 Skiing"), TripAssign(listing="2", trips=["Skiing"]))
        self.assertEqual(p("trip add 1 skiing, Summer"), TripAssign(listing="1", trips=["Skiing", "Summer"]))
        self.assertEqual(p("trip remove 3 Summer"), TripUnassign(listing="3", trip="Summer"))
        self.assertEqual(p("trip entfernen 3 Summer"), TripUnassign(listing="3", trip="Summer"))

    def test_assign_unknown_listing_clarifies(self):
        r = p("trip add 9 Skiing")
        self.assertIsInstance(r, Clarify)


class ClarifyTests(unittest.TestCase):
    def test_unknown_trip(self):
        for t in ("trip delete Nowhere", "list nowhere", "trip add 1 Nowhere", "trip remove 1 Nowhere"):
            r = p(t)
            self.assertIsInstance(r, Clarify, t)
            self.assertEqual(sorted(r.candidates), sorted(NAMES), t)

    def test_two_trips_same_name_ignoring_case(self):
        r = p("list summer", names=["Summer", "SUMMER"])
        self.assertIsInstance(r, Clarify)
        self.assertEqual(sorted(r.candidates), ["SUMMER", "Summer"])

    def test_list_unknown_without_trips_is_none(self):
        self.assertIsNone(p("list foo", names=[]))


if __name__ == "__main__":
    unittest.main()


class MoveTests(unittest.TestCase):
    def test_move_between_two_trips(self):
        self.assertEqual(p("trip move 1 Skiing to Summer"), TripMove(listing="1", source="Skiing", target="Summer"))
        self.assertEqual(p("trip verschieben 2 skiing nach summer"), TripMove(listing="2", source="Skiing", target="Summer"))
        self.assertEqual(p("trip move 3 Skiing -> Summer Break"), TripMove(listing="3", source="Skiing", target="Summer Break"))
        self.assertEqual(p("trip move 3 Skiing \u2192 Summer"), TripMove(listing="3", source="Skiing", target="Summer"))

    def test_move_with_only_a_target(self):
        self.assertEqual(p("trip move 1 Summer"), TripMove(listing="1", source=None, target="Summer"))
        self.assertEqual(p("trip move 1 Summer Break"), TripMove(listing="1", source=None, target="Summer Break"))

    def test_move_unknown_trip_or_listing_clarifies(self):
        self.assertIsInstance(p("trip move 1 Skiing to Nowhere"), Clarify)
        self.assertIsInstance(p("trip move 1 Nowhere"), Clarify)
        r = p("trip move 9 Skiing to Summer")
        self.assertEqual((r.reason, r.candidates), ("listing", ["1", "2", "3"]))

    def test_move_same_trip_is_clarified(self):
        self.assertIsInstance(p("trip move 1 Skiing to Skiing"), Clarify)


class RequirementCommandTests(unittest.TestCase):
    """Spec 014: settings, check, need, drop (FR1-FR4, FR13, FR16)."""

    def test_fr16_need_without_condition(self):
        r = p("trip skifahren need sauna", names=["Skifahren"])
        self.assertEqual(r, TripRequire(trip="Skifahren", name="sauna", condition=None))

    def test_settings(self):
        self.assertEqual(p("settings skiing"), TripSettings("Skiing"))
        self.assertEqual(p("Einstellungen Summer Break"), TripSettings("Summer Break"))

    def test_check_with_trip(self):
        self.assertEqual(p("check skiing"), TripCheck("Skiing"))
        self.assertEqual(p("prüfe summer break"), TripCheck("Summer Break"))

    def test_bare_check_is_not_a_trip_command(self):
        for t in ("check", "Check", "prüfe", "prüfen"):
            self.assertIsNone(p(t), t)

    def test_need_with_condition_untouched(self):
        self.assertEqual(p("trip skiing need bedrooms: at least 4"),
                         TripRequire(trip="Skiing", name="bedrooms", condition="at least 4"))
        self.assertEqual(p("trip Summer Break braucht Schlafzimmer: mindestens 4"),
                         TripRequire(trip="Summer Break", name="Schlafzimmer", condition="mindestens 4"))
        self.assertEqual(p("trip skiing need drive time: under 3h: from Munich"),
                         TripRequire(trip="Skiing", name="drive time", condition="under 3h: from Munich"))

    def test_drop(self):
        self.assertEqual(p("trip skiing drop sauna"), TripUnrequire(trip="Skiing", name="sauna"))
        self.assertEqual(p("trip Summer Break ohne Sauna"), TripUnrequire(trip="Summer Break", name="Sauna"))

    def test_trip_name_holding_the_keyword(self):
        names = ["Need Break"]
        self.assertEqual(p("trip need break need wifi", names=names),
                         TripRequire(trip="Need Break", name="wifi", condition=None))

    def test_unknown_trip_clarifies(self):
        for t in ("settings nowhere", "check nowhere", "trip nowhere need sauna", "trip nowhere drop sauna"):
            r = p(t)
            self.assertIsInstance(r, Clarify, t)
            self.assertEqual(sorted(r.candidates), sorted(NAMES), t)

    def test_no_trips_is_none(self):
        for t in ("settings skiing", "check skiing"):
            self.assertIsNone(p(t, names=[]), t)

    def test_need_without_a_name_is_not_require(self):
        self.assertNotIsInstance(p("trip skiing need"), TripRequire)
        self.assertNotIsInstance(p("trip skiing need : 4"), TripRequire)
