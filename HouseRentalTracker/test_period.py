"""Spec 011 task 4: periods and lengths read by rules, and the stays of a period."""
import unittest
from datetime import date

from period import Wish, read_lengths, read_wish, stays_for

TODAY = date(2026, 12, 28)


def span(text, today=TODAY):
    wish = read_wish(text, today)
    return None if wish is None else (wish.start, wish.end)


class ReadWishFR2(unittest.TestCase):
    def test_month(self):
        self.assertEqual(span("Oktober"), (date(2027, 10, 1), date(2027, 10, 31)))

    def test_late_month(self):
        self.assertEqual(span("Ende Oktober"), (date(2027, 10, 21), date(2027, 10, 31)))

    def test_several_months(self):
        self.assertEqual(span("September-Oktober"), (date(2027, 9, 1), date(2027, 10, 31)))

    def test_quarter(self):
        self.assertEqual(span("drittes Quartal"), (date(2027, 7, 1), date(2027, 9, 30)))

    def test_rough_wish_is_not_exact_and_has_no_lengths(self):
        self.assertEqual(read_wish("Oktober", TODAY), Wish(date(2027, 10, 1), date(2027, 10, 31), (), False))

    def test_december_on_the_28th_means_next_year(self):
        self.assertEqual(span("Dezember"), (date(2027, 12, 1), date(2027, 12, 31)))
        self.assertEqual(span("Dezember, 7 Nächte"), (date(2027, 12, 1), date(2027, 12, 31)))

    def test_running_month_with_a_stay_left_starts_today(self):
        self.assertEqual(span("Dezember, 2 Nächte"), (date(2026, 12, 28), date(2026, 12, 31)))

    def test_parts_of_a_month(self):
        self.assertEqual(span("Anfang Oktober"), (date(2027, 10, 1), date(2027, 10, 10)))
        self.assertEqual(span("Mitte Oktober"), (date(2027, 10, 11), date(2027, 10, 20)))
        self.assertEqual(span("early October"), (date(2027, 10, 1), date(2027, 10, 10)))
        self.assertEqual(span("mid-October"), (date(2027, 10, 11), date(2027, 10, 20)))
        self.assertEqual(span("late Feb"), (date(2027, 2, 21), date(2027, 2, 28)))
        self.assertEqual(span("Ende Februar 2028"), (date(2028, 2, 21), date(2028, 2, 29)))

    def test_short_forms_and_numbers(self):
        self.assertEqual(span("Okt."), (date(2027, 10, 1), date(2027, 10, 31)))
        self.assertEqual(span("10/2027"), (date(2027, 10, 1), date(2027, 10, 31)))
        self.assertEqual(span("10.2027"), (date(2027, 10, 1), date(2027, 10, 31)))
        self.assertEqual(span("Oktober 2027"), (date(2027, 10, 1), date(2027, 10, 31)))
        self.assertEqual(span("im Oktober"), (date(2027, 10, 1), date(2027, 10, 31)))
        self.assertEqual(span("October"), (date(2027, 10, 1), date(2027, 10, 31)))

    def test_ranges(self):
        self.assertEqual(span("Sept–Okt"), (date(2027, 9, 1), date(2027, 10, 31)))
        self.assertEqual(span("September bis Oktober"), (date(2027, 9, 1), date(2027, 10, 31)))
        self.assertEqual(span("September to October 2027"), (date(2027, 9, 1), date(2027, 10, 31)))
        self.assertEqual(span("Dezember 2027 - Januar"), (date(2027, 12, 1), date(2028, 1, 31)))
        self.assertEqual(span("Nov-Feb"), (date(2026, 12, 28), date(2027, 2, 28)))  # running: what is left

    def test_quarters(self):
        for text in ("Q3", "q3 2027", "3. Quartal", "Quartal 3", "third quarter", "das dritte Quartal"):
            self.assertEqual(span(text), (date(2027, 7, 1), date(2027, 9, 30)), text)
        self.assertEqual(span("Q1"), (date(2027, 1, 1), date(2027, 3, 31)))

    def test_iso_dates_are_exact(self):
        self.assertEqual(read_wish("2027-10-02 bis 2027-10-09", TODAY),
                         Wish(date(2027, 10, 2), date(2027, 10, 9), (7,), True))
        # check-out still to ask, as in spec 007
        self.assertEqual(read_wish("2027-10-02", TODAY), Wish(date(2027, 10, 2), date(2027, 10, 2), (), True))

    def test_lengths_in_the_same_message(self):
        self.assertEqual(read_wish("Oktober, 4 oder 7 Nächte", TODAY),
                         Wish(date(2027, 10, 1), date(2027, 10, 31), (4, 7), False))
        self.assertEqual(read_wish("Anfang Oktober, 14 Nächte", TODAY).lengths, (14,))

    def test_anything_else_is_none(self):
        for text in ("irgendwann im dritten Quartal, ein bis zwei Wochen", "nächsten Sommer", "", "hallo",
                     "Oktober 2025", "13/2027", "Q5", "2027-02-30", "2027-10-09 bis 2027-10-02",
                     "2026-12-01", "Oktober, 31 Nächte"):
            self.assertIsNone(read_wish(text, TODAY), text)


class ReadLengthsFR3(unittest.TestCase):
    def test_several_nights(self):
        self.assertEqual(read_lengths("4 oder 7 Nächte"), (4, 7))

    def test_weeks(self):
        self.assertEqual(read_lengths("ein bis zwei Wochen"), (7, 14))
        self.assertEqual(read_lengths("eine Woche"), (7,))
        self.assertEqual(read_lengths("2 Wochen"), (14,))
        self.assertEqual(read_lengths("one or two weeks"), (7, 14))

    def test_other_forms(self):
        self.assertEqual(read_lengths("7 nights"), (7,))
        self.assertEqual(read_lengths("1 Nacht"), (1,))
        self.assertEqual(read_lengths("7"), (7,))
        self.assertEqual(read_lengths("4, 7 oder 10"), (4, 7, 10))
        self.assertEqual(read_lengths("7 oder 4 Nächte"), (4, 7))
        self.assertEqual(read_lengths("7 Nächte oder 2 Wochen"), (7, 14))

    def test_rejected(self):
        for text in ("0 Nächte", "31 Nächte", "3, 4, 5 oder 7 Nächte", "5 Wochen", "", "lange", "Oktober"):
            self.assertIsNone(read_lengths(text), text)


class StaysForFR7(unittest.TestCase):
    def test_october_seven_nights(self):
        stays = stays_for(date(2027, 10, 1), date(2027, 10, 31), (7,))
        self.assertEqual(len(stays), 24)
        self.assertEqual(stays[0], (date(2027, 10, 1), 7))
        self.assertEqual(stays[-1], (date(2027, 10, 24), 7))

    def test_september_october(self):
        stays = stays_for(date(2027, 9, 1), date(2027, 10, 31), (7,))
        self.assertEqual(len(stays), 54)
        self.assertIn((date(2027, 9, 28), 7), stays)

    def test_nothing_fits(self):
        self.assertEqual(stays_for(date(2027, 10, 1), date(2027, 10, 10), (14,)), [])

    def test_several_lengths(self):
        stays = stays_for(date(2027, 10, 1), date(2027, 10, 31), (4, 7))
        self.assertEqual(len(stays), 27 + 24)
        self.assertEqual(stays, sorted(stays))


if __name__ == "__main__":
    unittest.main()
