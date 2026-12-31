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


class FakeLlm:
    def __init__(self, reply):
        self.reply, self.calls = reply, []

    def complete(self, messages):
        self.calls.append(messages)
        return self.reply


def model(**fields):
    import json
    base = {"understood": True, "year": None, "month_from": None, "month_to": None, "part": None,
            "lengths": [], "check_in": None, "check_out": None}
    return json.dumps({**base, **fields})


class FreeTextTest(unittest.TestCase):
    """Spec 011 task 8: free text through the local LLM (fake); Python works out the dates."""

    def test_fr4_quarter_with_one_to_two_weeks(self):
        llm = FakeLlm(model(month_from=7, month_to=9, lengths=[7, 14]))
        wish = read_wish("irgendwann im dritten Quartal, ein bis zwei Wochen", TODAY, llm)
        self.assertEqual(wish, Wish(date(2027, 7, 1), date(2027, 9, 30), (7, 14), False))
        self.assertEqual(len(llm.calls), 1)
        self.assertIn(TODAY.isoformat(), llm.calls[0][0]["content"])

    def test_fr1_exact_date_for_a_week(self):
        llm = FakeLlm(model(check_in="2027-10-02", lengths=[7]))
        self.assertEqual(read_wish("2. Oktober für eine Woche", TODAY, llm),
                         Wish(date(2027, 10, 2), date(2027, 10, 9), (7,), True))

    def test_part_of_a_month_and_the_next_time_round(self):
        llm = FakeLlm(model(month_from=10, month_to=10, part="late"))
        self.assertEqual(read_wish("so gegen Ende Oktober vielleicht", TODAY, llm),
                         Wish(date(2027, 10, 21), date(2027, 10, 31), (), False))

    def test_months_across_the_new_year(self):
        llm = FakeLlm(model(month_from=12, month_to=1, lengths=[7]))
        wish = read_wish("über den Jahreswechsel, eine Woche", TODAY, llm)
        self.assertEqual((wish.start, wish.end), (date(2026, 12, 28), date(2027, 1, 31)))  # running: from today

    def test_fr6_invalid_answers_give_none(self):
        for reply in (None, "", "{not json", model(understood=False, month_from=10, month_to=10),
                      model(month_from=13, month_to=13), model(month_from=10, month_to=10, lengths=[45]),
                      model(month_from=10, month_to=10, year=TODAY.year - 1),
                      model(check_in="2026-01-01", lengths=[7]), model(check_in="2027-10-02", check_out="2027-12-02"),
                      model(month_from=9, month_to=10, part="late"), model(month_from=10, month_to=10, lengths=["7"]),
                      model(month_from=10, month_to=10, lengths=[1, 2, 3, 4]), "[1, 2]"):
            self.assertIsNone(read_wish("irgendwann mal im Herbst halt", TODAY, FakeLlm(reply)), reply)

    def test_rules_text_never_calls_the_model(self):
        llm = FakeLlm(model(month_from=1, month_to=1))
        self.assertEqual(read_wish("Oktober", TODAY, llm), Wish(date(2027, 10, 1), date(2027, 10, 31), (), False))
        self.assertEqual(read_lengths("4 oder 7 Nächte", llm), (4, 7))
        self.assertEqual(llm.calls, [])

    def test_without_a_client_free_text_gives_none(self):
        self.assertIsNone(read_wish("irgendwann im dritten Quartal", TODAY))

    def test_lengths_alone_through_the_model(self):
        self.assertEqual(read_lengths("so ein bis zwei Wochen", FakeLlm(model(lengths=[14, 7])), TODAY), (7, 14))
        self.assertIsNone(read_lengths("keine Ahnung", FakeLlm(model(understood=False)), TODAY))

    def test_wake_model_ignores_fakes_and_never_blocks(self):
        import period
        period.wake_model(FakeLlm("x"))  # not an LlmClient: nothing happens

    def test_real_client_gets_the_schema_no_thinking_and_20_seconds(self):
        import llm_extract
        from unittest import mock
        client = llm_extract.LlmClient("http://mini:11434/v1", "m", 90)
        with mock.patch.object(client, "complete", return_value=model(month_from=7, month_to=9)) as call:
            read_wish("irgendwann im dritten Quartal", TODAY, client)
        kwargs = call.call_args.kwargs
        self.assertEqual((kwargs["name"], kwargs["timeout"], kwargs["reasoning"]), ("stay_wish", 20, "none"))
        self.assertEqual(kwargs["schema"]["required"][0], "understood")
