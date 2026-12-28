"""Tests for plan_parse.py (layout map applied to cell values, no LLM). FR1, FR2."""
import json
import os
import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

import plan_parse
from plan_parse import ParseResult, Shift, Unreadable, parse, replace_name, split_names

TZ = ZoneInfo("Europe/Berlin")
FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")
NAMES = ["rows_one_tab", "rows_tab_per_day", "grid_chores_columns",
         "grid_chores_rows_tab_per_day"]


def load(name):
    with open(os.path.join(FIXTURES, name + ".json"), encoding="utf-8") as f:
        return json.load(f)


def as_expected(shift):
    return {
        "chore": shift.chore,
        "start": shift.start.isoformat(),
        "end": shift.end.isoformat(),
        "tab": shift.tab,
        "names": [list(pair) for pair in shift.names],
    }


class FixtureCase(unittest.TestCase):
    """FR1: each fixture with its expected layout gives exactly its expected shifts."""

    def test_each_fixture(self):
        for name in NAMES:
            with self.subTest(fixture=name):
                fx = load(name)
                result = parse(fx["values"], fx["layout"], TZ)
                self.assertIsInstance(result, ParseResult)
                got = [as_expected(s) for s in result.shifts]
                self.assertEqual(got, fx["shifts"])
                self.assertEqual(
                    [(u.tab, u.row) for u in result.unreadable],
                    [(u["tab"], u["row"]) for u in fx["unreadable"]])

    def test_ordered_by_start_with_positions_and_stable_ids(self):
        fx = load("rows_one_tab")
        shifts = parse(fx["values"], fx["layout"], TZ).shifts
        starts = [s.start for s in shifts]
        self.assertEqual(starts, sorted(starts))
        self.assertEqual([s.position for s in shifts], list(range(len(shifts))))
        ids = [s.id for s in shifts]
        self.assertEqual(len(set(ids)), len(ids))
        self.assertTrue(all(len(i) == 16 for i in ids))
        again = parse(fx["values"], fx["layout"], TZ).shifts
        self.assertEqual(ids, [s.id for s in again])
        self.assertIsInstance(shifts[0], Shift)
        self.assertEqual(shifts[0].start.tzinfo, TZ)


class RowsCase(unittest.TestCase):
    def test_row_without_time_is_unreadable_others_kept(self):
        """FR2: the row with no time is reported, all others become shifts."""
        fx = load("rows_one_tab")
        result = parse(fx["values"], fx["layout"], TZ)
        self.assertEqual(len(result.unreadable), 1)
        bad = result.unreadable[0]
        self.assertIsInstance(bad, Unreadable)
        self.assertEqual((bad.tab, bad.row), ("Plan", 11))
        self.assertTrue(bad.reason)
        self.assertEqual(len(result.shifts), 13)
        self.assertNotIn("Gustav", [n for s in result.shifts for n, _ in s.names])

    def test_merged_cells_take_value_above(self):
        fx = load("rows_one_tab")
        shifts = parse(fx["values"], fx["layout"], TZ).shifts
        row5 = [s for s in shifts if ("Anna Müller", "'Plan'!E5") in s.names][0]
        self.assertEqual(row5.chore, "Tor")
        self.assertEqual(row5.start, datetime(2027, 7, 11, 10, 0, tzinfo=TZ))

    def test_past_midnight_ends_next_day(self):
        fx = load("rows_tab_per_day")
        shifts = parse(fx["values"], fx["layout"], TZ).shifts
        night = [s for s in shifts if s.start.hour == 22][0]
        self.assertEqual(night.start, datetime(2027, 7, 10, 22, 0, tzinfo=TZ))
        self.assertEqual(night.end, datetime(2027, 7, 11, 2, 0, tzinfo=TZ))

    def test_missing_chore_is_unreadable(self):
        values = {"P": [["Aufgabe", "Datum", "Zeit", "Wer"],
                        ["", "10.07.2027", "14-16", "Anna"]]}
        layout = {"tabs": [{"tab": "P", "kind": "rows", "header_row": 1,
                            "columns": {"chore": "A", "date": "B", "start": None,
                                        "end": None, "time_range": "C", "names": ["D"]},
                            "tab_date": None}],
                  "year": "2027", "weekday_dates": {}}
        result = parse(values, layout, TZ)
        self.assertEqual(result.shifts, [])
        self.assertEqual([(u.tab, u.row) for u in result.unreadable], [("P", 2)])


class GridLabelCase(unittest.TestCase):
    def layout(self, **tab):
        base = {"tab": "G", "kind": "grid", "chores_on": "columns",
                "header_index": 1, "label_index": 1, "tab_date": None}
        base.update(tab)
        return {"tabs": [base], "year": "2027",
                "weekday_dates": {"Sa": "10.07.2027", "So": "11.07.2027"}}

    def test_label_with_short_date_and_year(self):
        values = {"G": [["Zeit", "Tor"], ["11.07. 14:00-16:00", "Anna"]]}
        shifts = parse(values, self.layout(), TZ).shifts
        self.assertEqual(len(shifts), 1)
        self.assertEqual(shifts[0].start, datetime(2027, 7, 11, 14, 0, tzinfo=TZ))
        self.assertEqual(shifts[0].end, datetime(2027, 7, 11, 16, 0, tzinfo=TZ))
        self.assertEqual(shifts[0].names, (("Anna", "'G'!B2"),))

    def test_unparseable_label_is_unreadable(self):
        values = {"G": [["Zeit", "Tor"], ["Sa nachmittags", "Anna"],
                        ["So 10–12", "Ben"]]}
        result = parse(values, self.layout(), TZ)
        self.assertEqual([s.chore for s in result.shifts], ["Tor"])
        self.assertEqual([(u.tab, u.row) for u in result.unreadable], [("G", 2)])


class NamesCase(unittest.TestCase):
    def test_split_names(self):
        self.assertEqual(split_names("Anna Müller, Ben"), ["Anna Müller", "Ben"])
        self.assertEqual(split_names("Clara und Emil"), ["Clara", "Emil"])
        self.assertEqual(split_names("A; B / C + D & E\nF and G"),
                         ["A", "B", "C", "D", "E", "F", "G"])
        self.assertEqual(split_names("  "), [])
        self.assertEqual(split_names("Undine"), ["Undine"])

    def test_replace_name_keeps_separators(self):
        self.assertEqual(replace_name("Ben / Clara", "Ben", "Anna"), "Anna / Clara")
        self.assertEqual(replace_name("Clara und Emil", "Emil", "Finn"), "Clara und Finn")
        self.assertEqual(replace_name("Anna Müller, Ben", "Ben", "Dana"),
                         "Anna Müller, Dana")
        self.assertEqual(replace_name("Ben", "Ben", "Anna"), "Anna")


if __name__ == "__main__":
    unittest.main()
