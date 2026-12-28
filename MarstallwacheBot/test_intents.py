"""Tests for intents: short commands and LLM interpretation (FR15, FR16, FR21-FR25)."""
import unittest
from datetime import date

from intents import Intent, interpret, short_command
from testing_fakes import FakeLlm

FRI = date(2026, 7, 10)
SAT = date(2026, 7, 11)
SUN = date(2026, 7, 12)
FESTIVAL = [FRI, SAT, SUN]


def answer(kind, **fields):
    """A full LLM answer as the strict schema demands (every field present)."""
    base = {"kind": kind, "day": None, "chore": None, "person": None,
            "schedule": [], "language": None, "number": None,
            "other_chore": None, "other_day": None}
    base.update(fields)
    return base


class ShortCommandTest(unittest.TestCase):
    def test_words_in_both_languages(self):
        cases = {
            "hilfe": "help", "help": "help",
            "heute": "today",
            "alle": "all",
            "pause": "pause",
            "weiter": "resume", "resume": "resume",
            "raus": "leave", "leave": "leave",
            "ja": "yes", "yes": "yes",
            "nein": "no", "no": "no",
        }
        for text, kind in cases.items():
            with self.subTest(text=text):
                self.assertEqual(short_command(text, FRI), Intent(kind=kind))

    def test_tomorrow_is_a_day(self):
        self.assertEqual(short_command("morgen", FRI), Intent(kind="day", day=SAT))

    def test_language(self):
        self.assertEqual(short_command("english", FRI), Intent(kind="language", language="en"))
        self.assertEqual(short_command("deutsch", FRI), Intent(kind="language", language="de"))

    def test_bare_number(self):
        self.assertEqual(short_command("3", FRI), Intent(kind="number", number=3))
        self.assertEqual(short_command(" 12 ", FRI), Intent(kind="number", number=12))

    def test_case_spaces_and_end_punctuation_ignored(self):
        self.assertEqual(short_command("  Hilfe! ", FRI), Intent(kind="help"))
        self.assertEqual(short_command("JA.", FRI), Intent(kind="yes"))
        self.assertEqual(short_command("„weiter“", FRI), Intent(kind="resume"))

    def test_sentences_are_not_short_commands(self):
        for text in ("was hab ich heute?", "ja aber nicht morgen", "3 Uhr", "", "  "):
            with self.subTest(text=text):
                self.assertIsNone(short_command(text, FRI))


class InterpretTest(unittest.TestCase):
    def test_short_commands_skip_the_llm(self):
        for text in ("hilfe", "heute", "3", "ja"):
            with self.subTest(text=text):
                llm = FakeLlm(answer("unclear"))
                intent = interpret(text, FRI, FESTIVAL, llm)
                self.assertNotEqual(intent.kind, "unclear")
                self.assertEqual(llm.calls, [])

    def test_fr24_tomorrow_from_free_text(self):
        llm = FakeLlm(answer("day", day="2026-07-11"))
        intent = interpret("wann muss ich morgen ran", FRI, FESTIVAL, llm)
        self.assertEqual(intent, Intent(kind="day", day=SAT))
        self.assertEqual(len(llm.calls), 1)
        messages, schema, name = llm.calls[0]
        self.assertEqual(messages[-1], {"role": "user", "content": "wann muss ich morgen ran"})
        self.assertIn("2026-07-10", messages[0]["content"])  # today is in the prompt
        self.assertIn("2026-07-11", messages[0]["content"])  # festival days too
        self.assertEqual(schema["type"], "object")
        self.assertFalse(schema["additionalProperties"])

    def test_fr24_nonsense_or_failure_is_unclear(self):
        for llm in (FakeLlm(answer("unclear")), FakeLlm(None), FakeLlm(RuntimeError("down")),
                    FakeLlm({"foo": 1}), FakeLlm(answer("dance")), FakeLlm(["day"])):
            with self.subTest(llm=llm.answers):
                self.assertEqual(interpret("blubb fisch", FRI, FESTIVAL, llm), Intent(kind="unclear"))

    def test_fr16_no_valid_rules_is_unclear(self):
        for rules in ([], [{"kind": "before", "minutes": 0, "day": None, "time": None}],
                      [{"kind": "clock", "minutes": None, "day": "before", "time": "25:00"}]):
            with self.subTest(rules=rules):
                llm = FakeLlm(answer("set_schedule", schedule=rules))
                self.assertEqual(interpret("irgendwann", FRI, FESTIVAL, llm), Intent(kind="unclear"))

    def test_fr15_schedule_is_checked_and_cleaned(self):
        llm = FakeLlm(answer("set_schedule", schedule=[
            {"kind": "clock", "minutes": None, "day": "before", "time": "20:00"},
            {"kind": "before", "minutes": 30, "day": None, "time": None},
            {"kind": "before", "minutes": 30, "day": None, "time": None},
        ]))
        intent = interpret("am Abend vorher um 8 und nochmal eine halbe Stunde vorher",
                           FRI, FESTIVAL, llm)
        self.assertEqual(intent, Intent(kind="set_schedule", schedule=(
            {"kind": "clock", "day": "before", "time": "20:00"},
            {"kind": "before", "minutes": 30},
        )))

    def test_date_outside_festival_is_unclear(self):
        llm = FakeLlm(answer("day", day="2026-07-20"))
        self.assertEqual(interpret("was hab ich am 20.?", FRI, FESTIVAL, llm), Intent(kind="unclear"))
        llm = FakeLlm(answer("day", day="Samstag"))
        self.assertEqual(interpret("was hab ich Samstag?", FRI, FESTIVAL, llm), Intent(kind="unclear"))
        llm = FakeLlm(answer("day"))
        self.assertEqual(interpret("was hab ich?", FRI, FESTIVAL, llm), Intent(kind="unclear"))

    def test_fr21_fr23_today_and_all(self):
        llm = FakeLlm(answer("today", day="2026-07-10", person="Ben"), answer("all"))
        self.assertEqual(interpret("was hab ich heute?", FRI, FESTIVAL, llm), Intent(kind="today"))
        self.assertEqual(interpret("alle meine Schichten", FRI, FESTIVAL, llm), Intent(kind="all"))

    def test_fr22_partners(self):
        llm = FakeLlm(answer("partners", chore=" Tor "))
        self.assertEqual(interpret("mit wem mach ich Tor?", FRI, FESTIVAL, llm),
                         Intent(kind="partners", chore="Tor"))
        llm = FakeLlm(answer("partners", chore="Tor", day="2026-07-01"))
        self.assertEqual(interpret("mit wem mach ich Tor am 1.?", FRI, FESTIVAL, llm),
                         Intent(kind="unclear"))

    def test_follow_and_unfollow_need_a_person(self):
        llm = FakeLlm(answer("follow", person="Ben"), answer("unfollow", person=""))
        self.assertEqual(interpret("erinnere mich auch für Ben", FRI, FESTIVAL, llm),
                         Intent(kind="follow", person="Ben"))
        self.assertEqual(interpret("nicht mehr für", FRI, FESTIVAL, llm), Intent(kind="unclear"))

    def test_fr25_swap(self):
        llm = FakeLlm(
            answer("swap", chore="Tor", day="2026-07-11", person="Clara"),
            answer("swap", chore="Tor", day="2026-07-11", person="Clara",
                   other_chore="Schranke", other_day="2026-07-12"),
            answer("swap", chore="Tor", day="2026-07-11", person=None),
            answer("swap", chore="Tor", day="2026-07-11", person="Clara", other_day="2026-08-01"),
        )
        self.assertEqual(interpret("ich will Tor am Samstag mit Clara tauschen", FRI, FESTIVAL, llm),
                         Intent(kind="swap", chore="Tor", day=SAT, person="Clara"))
        self.assertEqual(interpret("… gegen ihre Schranke am Sonntag", FRI, FESTIVAL, llm),
                         Intent(kind="swap", chore="Tor", day=SAT, person="Clara",
                                other_chore="Schranke", other_day=SUN))
        self.assertEqual(interpret("Tor Samstag tauschen", FRI, FESTIVAL, llm), Intent(kind="unclear"))
        self.assertEqual(interpret("Tor tauschen gegen August", FRI, FESTIVAL, llm), Intent(kind="unclear"))

    def test_language_from_free_text(self):
        llm = FakeLlm(answer("language", language="en"), answer("language", language="fr"))
        self.assertEqual(interpret("English please", FRI, FESTIVAL, llm),
                         Intent(kind="language", language="en"))
        self.assertEqual(interpret("en français", FRI, FESTIVAL, llm), Intent(kind="unclear"))

    def test_simple_kinds_from_free_text(self):
        for kind in ("pause", "resume", "help", "leave", "yes", "no"):
            with self.subTest(kind=kind):
                llm = FakeLlm(answer(kind, person="X"))
                self.assertEqual(interpret("irgendwas längeres", FRI, FESTIVAL, llm), Intent(kind=kind))


if __name__ == "__main__":
    unittest.main()
