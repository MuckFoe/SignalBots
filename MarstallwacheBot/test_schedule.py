import unittest
from datetime import datetime

from schedule import DEFAULT_RULES, describe, due_times, validate

EVENING = {"kind": "clock", "day": "before", "time": "20:00"}
HALF_HOUR = {"kind": "before", "minutes": 30}


class ValidateTest(unittest.TestCase):
    def test_valid_rules_pass(self):
        self.assertEqual(validate([EVENING, HALF_HOUR]), [EVENING, HALF_HOUR])
        same = {"kind": "clock", "day": "same", "time": "08:15"}
        self.assertEqual(validate([same]), [same])
        self.assertEqual(validate([{"kind": "before", "minutes": 2880}]),
                         [{"kind": "before", "minutes": 2880}])

    def test_duplicates_removed(self):
        self.assertEqual(validate([HALF_HOUR, EVENING, dict(HALF_HOUR)]), [HALF_HOUR, EVENING])

    def test_five_rules_rejected(self):
        rules = [{"kind": "before", "minutes": m} for m in (10, 20, 30, 40, 50)]
        self.assertIsNone(validate(rules))

    def test_four_rules_allowed(self):
        rules = [{"kind": "before", "minutes": m} for m in (10, 20, 30, 40)]
        self.assertEqual(validate(rules), rules)

    def test_bad_values_rejected(self):
        for bad in (
            {"kind": "before", "minutes": 0},
            {"kind": "before", "minutes": 2881},
            {"kind": "before", "minutes": "30"},
            {"kind": "before", "minutes": True},
            {"kind": "clock", "day": "before", "time": "25:00"},
            {"kind": "clock", "day": "before", "time": "8:00"},
            {"kind": "clock", "day": "after", "time": "20:00"},
            {"kind": "clock", "day": "before"},
            {"kind": "sometime"},
            {"kind": "before", "minutes": 30, "extra": 1},
            "30 minutes",
        ):
            with self.subTest(bad=bad):
                self.assertIsNone(validate([bad]))

    def test_not_a_list_or_empty_rejected(self):
        self.assertIsNone(validate(None))
        self.assertIsNone(validate(HALF_HOUR))
        self.assertIsNone(validate([]))


class DescribeTest(unittest.TestCase):
    def test_fr15_german(self):
        self.assertEqual(describe([EVENING, HALF_HOUR], "de"),
                         "20:00 am Abend vorher und 30 Minuten vorher")

    def test_fr15_english(self):
        self.assertEqual(describe([EVENING, HALF_HOUR], "en"),
                         "20:00 the evening before and 30 minutes before")

    def test_default(self):
        self.assertEqual(describe(DEFAULT_RULES, "de"), "60 Minuten vorher")
        self.assertEqual(describe(DEFAULT_RULES, "en"), "60 minutes before")

    def test_three_rules_and_same_day(self):
        rules = [EVENING, {"kind": "clock", "day": "same", "time": "08:00"}, HALF_HOUR]
        self.assertEqual(describe(rules, "en"),
                         "20:00 the evening before, 08:00 on the day and 30 minutes before")
        self.assertEqual(describe(rules, "de"),
                         "20:00 am Abend vorher, 08:00 am Tag selbst und 30 Minuten vorher")

    def test_one_minute_singular(self):
        self.assertEqual(describe([{"kind": "before", "minutes": 1}], "en"), "1 minute before")
        self.assertEqual(describe([{"kind": "before", "minutes": 1}], "de"), "1 Minute vorher")


class DueTimesTest(unittest.TestCase):
    def test_fr18(self):
        start = datetime(2026, 7, 11, 14, 0)  # Saturday
        due = due_times([EVENING, HALF_HOUR], start)
        self.assertEqual(due, [(EVENING, datetime(2026, 7, 10, 20, 0)),
                               (HALF_HOUR, datetime(2026, 7, 11, 13, 30))])

    def test_fr17_default(self):
        self.assertEqual(DEFAULT_RULES, [{"kind": "before", "minutes": 60}])
        start = datetime(2026, 7, 11, 14, 0)
        self.assertEqual(due_times(DEFAULT_RULES, start),
                         [(DEFAULT_RULES[0], datetime(2026, 7, 11, 13, 0))])

    def test_rule_at_or_after_start_skipped(self):
        start = datetime(2026, 7, 11, 14, 0)
        at = {"kind": "clock", "day": "same", "time": "14:00"}
        after = {"kind": "clock", "day": "same", "time": "18:00"}
        before = {"kind": "clock", "day": "same", "time": "09:00"}
        self.assertEqual(due_times([at, after, before], start),
                         [(before, datetime(2026, 7, 11, 9, 0))])

    def test_sorted_by_due_time(self):
        start = datetime(2026, 7, 11, 14, 0)
        due = due_times([HALF_HOUR, EVENING], start)
        self.assertEqual([d for _, d in due],
                         [datetime(2026, 7, 10, 20, 0), datetime(2026, 7, 11, 13, 30)])


if __name__ == "__main__":
    unittest.main()
