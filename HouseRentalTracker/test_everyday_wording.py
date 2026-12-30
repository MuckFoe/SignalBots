"""Everyday wording the LLM chat tests found (user_tests/BUGS.md 14-22), pinned without the LLM."""
from __future__ import annotations

import unittest
from datetime import date
from unittest import mock

import action_plan
import listing_questions as q
from free_text import Intent
from listing_facts import Fact
from stay_text import stay_from_text
from utils import yes_no

TODAY = date(2026, 12, 30)


class StayFromTextTest(unittest.TestCase):
    def test_forms(self):
        cases = {
            "für 10 Leute vom 5.6. bis 19.6.2027": (date(2027, 6, 5), date(2027, 6, 19), 10),
            "7. bis 21. August 2027, 8 Personen": (date(2027, 8, 7), date(2027, 8, 21), 8),
            "Feb 13 to Feb 20 2027, 6 of us": (date(2027, 2, 13), date(2027, 2, 20), 6),
            "from August 7th to August 21st, 4 adults": (date(2027, 8, 7), date(2027, 8, 21), 4),
            "2027-08-07 to 2027-08-21": (date(2027, 8, 7), date(2027, 8, 21), None),
            "28.12. bis 4.1.": (date(2027, 12, 28), date(2028, 1, 4), None),
        }
        for text, want in cases.items():
            self.assertEqual(stay_from_text(text, TODAY), want, text)

    def test_no_stay(self):
        for text in ("https://x.de/p?chkin=2027-06-05&chkout=2027-06-19 schaut mal", "am 3.4. treffen wir uns",
                     "vom 21.8.2027 bis 7.8.2027", "für 99 Leute"):
            start, end, guests = stay_from_text(text, TODAY)
            self.assertIsNone(start, text)
            self.assertIsNone(guests if "99" in text else None)


class YesNoTest(unittest.TestCase):
    def test_everyday_words(self):
        for text in ("ja", "Ja!", "passt", "ok", "klar", "👍", "sure", "go ahead", "ja bitte"):
            self.assertIs(yes_no(text), True, text)
        for text in ("nein", "nö", "lieber nicht", "nope", "abbrechen"):
            self.assertIs(yes_no(text), False, text)
        for text in ("der Vermieter hat geschrieben, Hunde sind ok", "ja, aber 9 Gäste", "vielleicht"):
            self.assertIsNone(yes_no(text), text)


class RoomNotesTest(unittest.TestCase):
    def test_correction_names_the_right_count(self):
        self.assertEqual(q._rooms_answer("laut Vermieterin sind es nur 3 Schlafzimmer, nicht 4"), ("bedrooms", "3"))
        self.assertEqual(q._rooms_answer("it has 2 bathrooms, not 3"), ("bathrooms", "2"))

    def test_two_things_stay_a_free_note(self):
        self.assertIsNone(q._rooms_answer("3 Schlafzimmer für 8 Personen"))
        self.assertIsNone(q._rooms_answer("3 Schlafzimmer, 2 Bäder"))
        self.assertIsNone(q._rooms_answer("Kamin kaputt"))


def note(i, text):
    return Fact(i, "s", 1, "note", f"note:{i}", text, text, "m", None, [], "2026-12-30")


class NoteByWordTest(unittest.TestCase):
    FILE = [note(1, "es gibt keinen Fernseher"), note(2, "Hunde sind ok")]

    def test_remove_by_a_telling_word(self):
        self.assertEqual(q._find_note(self.FILE, "mit Fernseher").note_text, "es gibt keinen Fernseher")

    def test_question_finds_the_note(self):
        self.assertEqual(q._find_note(self.FILE, "dürfen wir den Hund mitnehmen?").note_text, "Hunde sind ok")

    def test_plain_words_find_nothing(self):
        self.assertIsNone(q._find_note(self.FILE, "gibt es dort einen Pool?"))
        self.assertIsNone(q._find_note(self.FILE, "was hat das Haus?"))


class PlanTest(unittest.TestCase):
    def test_trips_named_in_the_message(self):
        self.assertEqual(action_plan._trips_named("here's one for the ski trip https://x.de/ski-trip", ["ski trip", "summer"]),
                         ("ski trip",))
        self.assertEqual(action_plan._trips_named("https://x.de/summer", ["summer"]), ())

    def test_stay_from_the_text_when_the_model_leaves_it_out(self):
        step = Intent("add_listing", url="https://x.de/1")
        with mock.patch("action_plan.date") as d:
            d.today.return_value = TODAY
            self.assertEqual(action_plan._stay(step, "für 8 Leute vom 7.8. bis 21.8.2027", TODAY),
                             " 2027-08-07 2027-08-21 8")

    def test_removing_always_asks(self):
        self.assertTrue(action_plan.needs_confirmation([Intent("remove_listing", listing_ref="Haus 1")], False))
        self.assertFalse(action_plan.needs_confirmation([Intent("question", listing_ref="Haus 1")], False))


if __name__ == "__main__":
    unittest.main()
