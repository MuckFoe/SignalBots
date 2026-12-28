"""Tests for layout.py: fingerprint, detect (FR1, via FakeLlm) and validate."""
import copy
import json
import os
import unittest

import layout
from testing_fakes import FakeLlm

FIXTURE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")
FIXTURES = ["rows_one_tab", "rows_tab_per_day", "grid_chores_columns", "grid_chores_rows_tab_per_day"]


def load(name):
    with open(os.path.join(FIXTURE_DIR, name + ".json"), encoding="utf-8") as handle:
        return json.load(handle)


class DetectTest(unittest.TestCase):
    def test_fake_llm_layout_is_returned(self):
        for name in FIXTURES:
            with self.subTest(name):
                data = load(name)
                llm = FakeLlm(data["layout"])
                self.assertEqual(layout.detect(data["values"], llm), data["layout"])
                self.assertEqual(len(llm.calls), 1)

    def test_llm_none_gives_none(self):
        data = load("rows_one_tab")
        self.assertIsNone(layout.detect(data["values"], FakeLlm(None)))

    def test_llm_exception_gives_none(self):
        data = load("rows_one_tab")
        self.assertIsNone(layout.detect(data["values"], FakeLlm(RuntimeError("down"))))

    def test_preview_has_titles_and_a1_lines_up_to_row_15(self):
        data = load("rows_one_tab")
        llm = FakeLlm(data["layout"])
        layout.detect(data["values"], llm)
        messages, schema, name = llm.calls[0]
        text = "\n".join(m["content"] for m in messages)
        self.assertIn("Plan", text)
        self.assertIn("A1: Aufgabe", text)
        self.assertIn("B2: 10.07.2027", text)
        self.assertNotIn("A16:", text)
        self.assertNotIn("E16:", text)
        self.assertEqual(schema["required"], ["tabs", "year", "weekday_dates"])
        self.assertFalse(schema["additionalProperties"])

    def test_prompt_explains_both_grid_orientations(self):
        prompt = layout.SYSTEM_PROMPT
        self.assertIn('"chores_on": "columns"', prompt)
        self.assertIn('"chores_on": "rows"', prompt)
        self.assertIn("header_index = ROW number of the chore names", prompt)
        self.assertIn("header_index = COLUMN number of the chore names", prompt)
        self.assertIn("label_index = COLUMN number of the time labels", prompt)
        self.assertIn("label_index = ROW number of the time labels", prompt)
        self.assertIn("ONE date", prompt)
        self.assertIn("only needed when the dates in the sheet have no year", prompt)
        props = layout.SCHEMA["properties"]["tabs"]["items"]["properties"]
        for key in ("header_index", "label_index", "tab_date"):
            self.assertIn("description", props[key])
        self.assertIn("description", layout.SCHEMA["properties"]["year"])

    def test_one_correction_round_when_map_is_invalid(self):
        data = load("grid_chores_columns")
        bad = copy.deepcopy(data["layout"])
        bad["year"] = "Schichtplan-2099"
        llm = FakeLlm(bad, data["layout"])
        self.assertEqual(layout.detect(data["values"], llm), data["layout"])
        self.assertEqual(len(llm.calls), 2)
        messages, schema, name = llm.calls[1]
        self.assertEqual(schema, layout.SCHEMA)
        self.assertEqual(name, "layout_map")
        self.assertEqual(messages[:2], llm.calls[0][0])
        self.assertEqual(messages[2]["role"], "assistant")
        self.assertEqual(json.loads(messages[2]["content"]), bad)
        self.assertEqual(messages[3]["role"], "user")
        self.assertIn("Schichtplan-2099", messages[3]["content"])
        for problem in layout.validate(bad, data["values"]):
            self.assertIn(problem, messages[3]["content"])

    def test_correction_answer_is_returned_even_if_still_invalid(self):
        data = load("grid_chores_columns")
        bad = copy.deepcopy(data["layout"])
        bad["year"] = "2099"
        worse = copy.deepcopy(bad)
        worse["weekday_dates"] = {"Mo": "01.01.2099"}
        llm = FakeLlm(bad, worse)
        self.assertEqual(layout.detect(data["values"], llm), worse)
        self.assertEqual(len(llm.calls), 2)  # only one correction round

    def test_failed_correction_keeps_first_answer(self):
        data = load("grid_chores_columns")
        bad = copy.deepcopy(data["layout"])
        bad["year"] = "2099"
        for second in (None, RuntimeError("down")):
            with self.subTest(second=second):
                llm = FakeLlm(bad, second)
                self.assertEqual(layout.detect(data["values"], llm), bad)

    def test_valid_map_needs_no_correction(self):
        data = load("rows_one_tab")
        llm = FakeLlm(data["layout"], RuntimeError("must not be called"))
        self.assertEqual(layout.detect(data["values"], llm), data["layout"])
        self.assertEqual(len(llm.calls), 1)

    def test_preview_column_letters_past_z(self):
        self.assertEqual(layout.column_letter(1), "A")
        self.assertEqual(layout.column_letter(26), "Z")
        self.assertEqual(layout.column_letter(27), "AA")
        self.assertEqual(layout.column_index("AA"), 27)


class ValidateTest(unittest.TestCase):
    def test_each_fixture_layout_is_valid(self):
        for name in FIXTURES:
            with self.subTest(name):
                data = load(name)
                self.assertEqual(layout.validate(data["layout"], data["values"]), [])

    def test_made_up_weekday_date(self):
        data = load("grid_chores_columns")
        bad = copy.deepcopy(data["layout"])
        bad["weekday_dates"]["Fr"] = "09.07.2027"
        self.assertTrue(layout.validate(bad, data["values"]))

    def test_made_up_tab_date_and_year(self):
        data = load("rows_tab_per_day")
        bad = copy.deepcopy(data["layout"])
        bad["tabs"][0]["tab_date"] = "12.07.2027"
        self.assertTrue(layout.validate(bad, data["values"]))
        bad = copy.deepcopy(data["layout"])
        bad["year"] = "2031"
        self.assertTrue(layout.validate(bad, data["values"]))

    def test_year_must_be_a_year_even_if_the_word_is_in_the_sheet(self):
        data = load("grid_chores_columns")
        word = next(t for t in data["values"] if t.strip())  # a tab title, in the sheet's text
        bad = copy.deepcopy(data["layout"])
        bad["year"] = word
        self.assertTrue(layout.validate(bad, data["values"]))

    def test_column_past_data(self):
        data = load("rows_one_tab")
        bad = copy.deepcopy(data["layout"])
        bad["tabs"][0]["columns"]["names"].append("H")
        self.assertTrue(layout.validate(bad, data["values"]))

    def test_grid_index_past_data(self):
        data = load("grid_chores_columns")
        bad = copy.deepcopy(data["layout"])
        bad["tabs"][0]["label_index"] = 9  # only 4 columns
        self.assertTrue(layout.validate(bad, data["values"]))
        bad = copy.deepcopy(data["layout"])
        bad["tabs"][0]["header_index"] = 50  # only 7 rows
        self.assertTrue(layout.validate(bad, data["values"]))

    def test_header_row_past_data(self):
        data = load("rows_one_tab")
        bad = copy.deepcopy(data["layout"])
        bad["tabs"][0]["header_row"] = 99
        self.assertTrue(layout.validate(bad, data["values"]))

    def test_unknown_field(self):
        data = load("rows_one_tab")
        for target in ("top", "tab", "columns"):
            with self.subTest(target):
                bad = copy.deepcopy(data["layout"])
                if target == "top":
                    bad["notes"] = "x"
                elif target == "tab":
                    bad["tabs"][0]["color"] = "red"
                else:
                    bad["tabs"][0]["columns"]["place"] = "G"
                self.assertTrue(layout.validate(bad, data["values"]))

    def test_field_of_other_kind_set(self):
        data = load("rows_one_tab")
        bad = copy.deepcopy(data["layout"])
        bad["tabs"][0]["chores_on"] = "columns"
        self.assertTrue(layout.validate(bad, data["values"]))

    def test_unknown_kind_and_chores_on(self):
        data = load("grid_chores_columns")
        bad = copy.deepcopy(data["layout"])
        bad["tabs"][0]["kind"] = "calendar"
        self.assertTrue(layout.validate(bad, data["values"]))
        bad = copy.deepcopy(data["layout"])
        bad["tabs"][0]["chores_on"] = "diagonal"
        self.assertTrue(layout.validate(bad, data["values"]))

    def test_unknown_tab(self):
        data = load("rows_one_tab")
        bad = copy.deepcopy(data["layout"])
        bad["tabs"][0]["tab"] = "Elsewhere"
        self.assertTrue(layout.validate(bad, data["values"]))

    def test_rows_without_time(self):
        data = load("rows_one_tab")
        bad = copy.deepcopy(data["layout"])
        bad["tabs"][0]["columns"]["start"] = None
        self.assertTrue(layout.validate(bad, data["values"]))

    def test_not_a_dict_or_no_tabs(self):
        data = load("rows_one_tab")
        self.assertTrue(layout.validate(None, data["values"]))
        self.assertTrue(layout.validate({"tabs": [], "year": None, "weekday_dates": {}}, data["values"]))


class FingerprintTest(unittest.TestCase):
    def test_stable_when_names_below_row_3_change(self):
        data = load("rows_one_tab")
        before = layout.fingerprint(data["values"])
        changed = copy.deepcopy(data["values"])
        changed["Plan"][5][4] = "Somebody Else"  # column E, row 6
        self.assertEqual(layout.fingerprint(changed), before)

    def test_changes_when_tab_added(self):
        data = load("rows_one_tab")
        before = layout.fingerprint(data["values"])
        changed = copy.deepcopy(data["values"])
        changed["Neu"] = [["x"]]
        self.assertNotEqual(layout.fingerprint(changed), before)

    def test_changes_when_header_changes(self):
        data = load("rows_one_tab")
        before = layout.fingerprint(data["values"])
        changed = copy.deepcopy(data["values"])
        changed["Plan"][0][4] = "Person"
        self.assertNotEqual(layout.fingerprint(changed), before)


if __name__ == "__main__":
    unittest.main()
