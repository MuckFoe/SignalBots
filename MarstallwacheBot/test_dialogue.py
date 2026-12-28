"""Tests for dialogue.py, joining and claiming a name (task 22): FR5-FR10, FR17."""
from __future__ import annotations

import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

import dialogue
from plan_parse import Shift
from storage import Storage
from testing_fakes import FakeLlm, FakeSheet
from texts import t

TZ = ZoneInfo("Europe/Berlin")
NOW = datetime(2027, 7, 1, 12, 0, tzinfo=TZ)


def shift(sid, chore, day, start_h, end_h, names, position=0):
    start = datetime(2027, 7, day, start_h, 0, tzinfo=TZ)
    end = datetime(2027, 7, day, end_h, 0, tzinfo=TZ)
    return Shift(sid, chore, start, end, "Plan", position,
                 tuple((n, f"'Plan'!E{position + 2}") for n in names))


SHIFTS = [
    shift("s1", "Tor", 10, 14, 16, ["Anna Müller", "Clara"], position=0),
    shift("s2", "Bar", 11, 16, 18, ["Anna Müller"], position=1),
    shift("s3", "Bar", 10, 18, 20, ["Anna Schmidt", "Ben"], position=2),
]

A = "dm:+491111"
B = "dm:+492222"


class DialogueTestBase(unittest.TestCase):
    def setUp(self):
        self.db = Storage(":memory:")
        self.db.replace_shifts(SHIFTS)
        self.sheet = FakeSheet()
        self.llm = FakeLlm()

    def tearDown(self):
        self.db.close()

    def say(self, chat_id, text):
        return dialogue.handle_message(self.db, self.sheet, self.llm, chat_id, text, NOW)

    def accepted(self, chat_id):
        self.say(chat_id, "Marstallwache")
        return self.db.get_chat(chat_id)

    def claimed(self, chat_id, name):
        self.accepted(chat_id)
        self.say(chat_id, name)
        self.say(chat_id, "ja")
        self.assertEqual(self.db.get_chat(chat_id)["plan_name"], name)


class JoiningTest(DialogueTestBase):
    def test_fr5_keyword_first_message_accepts_and_asks_name(self):
        reply = self.say(A, "Hallo Marstallwache")
        chat = self.db.get_chat(A)
        self.assertTrue(chat["accepted"])
        self.assertEqual(chat["target"], "+491111")
        self.assertEqual(reply, [t("accepted", "de")])
        self.assertEqual(self.db.get_dialogue(A)["kind"], "await_name")

    def test_fr6_language_command_greets_and_asks_keyword(self):
        reply = self.say(A, "sprache deutsch")
        self.assertEqual(reply, [t("greeting", "de")])
        chat = self.db.get_chat(A)
        self.assertFalse(chat["accepted"])
        self.assertEqual(chat["language"], "de")

    def test_fr6_language_en_sets_language(self):
        reply = self.say(A, "language en")
        self.assertEqual(reply, [t("greeting", "en")])
        self.assertEqual(self.db.get_chat(A)["language"], "en")
        self.assertFalse(self.db.get_chat(A)["accepted"])
        # The next texts are in English.
        self.assertEqual(self.say(A, "Hallo"), [t("keyword_wrong", "en")])
        self.assertEqual(self.say(A, "marstallwache"), [t("accepted", "en")])

    def test_fr7_keyword_with_spaces_hyphen_case(self):
        self.say(A, "sprache deutsch")
        reply = self.say(A, " marstall-wache")
        self.assertTrue(self.db.get_chat(A)["accepted"])
        self.assertEqual(reply, [t("accepted", "de")])

    def test_fr7_wrong_word_is_refused_kindly(self):
        self.say(A, "sprache deutsch")
        reply = self.say(A, "Hallo")
        self.assertEqual(reply, [t("keyword_wrong", "de")])
        self.assertFalse(self.db.get_chat(A)["accepted"])
        # They can try again.
        self.say(A, "MARSTALL WACHE")
        self.assertTrue(self.db.get_chat(A)["accepted"])

    def test_keyword_can_be_configured(self):
        reply = dialogue.handle_message(self.db, self.sheet, self.llm, A, "sesam öffne dich", NOW,
                                        keyword="Sesam-Öffne")
        self.assertEqual(reply, [t("accepted", "de")])


class NameTest(DialogueTestBase):
    def test_fr8_first_name_offers_numbered_candidates(self):
        self.accepted(A)
        reply = self.say(A, "anna")
        self.assertEqual(len(reply), 1)
        self.assertIn("1. Anna Müller", reply[0])
        self.assertIn("2. Anna Schmidt", reply[0])
        self.assertEqual(self.db.get_dialogue(A)["kind"], "choose_name")
        self.assertIsNone(self.db.get_chat(A)["plan_name"])

    def test_fr8_typo_asks_bist_du(self):
        self.accepted(A)
        reply = self.say(A, "Ana Mueller")
        self.assertEqual(reply, [t("confirm_name", "de", name="Anna Müller")])
        self.assertIn("Bist du Anna Müller?", reply[0])
        self.assertIsNone(self.db.get_chat(A)["plan_name"])

    def test_unknown_name_says_so_and_keeps_asking(self):
        self.accepted(A)
        reply = self.say(A, "Zacharias")
        self.assertEqual(reply, [t("name_not_found", "de", name="Zacharias")])
        self.assertEqual(self.db.get_dialogue(A)["kind"], "await_name")

    def test_choose_by_number_claims(self):
        self.accepted(A)
        self.say(A, "anna")
        reply = self.say(A, "2")
        self.assertEqual(self.db.get_chat(A)["plan_name"], "Anna Schmidt")
        self.assertIn("Anna Schmidt", reply[0])

    def test_choose_out_of_range_number(self):
        self.accepted(A)
        self.say(A, "anna")
        reply = self.say(A, "5")
        self.assertEqual(reply, [t("choice_invalid", "de", max=2)])
        self.assertEqual(self.db.get_dialogue(A)["kind"], "choose_name")

    def test_choose_answered_with_a_name(self):
        self.accepted(A)
        self.say(A, "anna")
        reply = self.say(A, "Anna Schmitt")
        self.assertEqual(reply, [t("confirm_name", "de", name="Anna Schmidt")])

    def test_fr9_confirm_claims_follows_and_lists_shifts(self):
        self.accepted(A)
        self.say(A, "Ana Mueller")
        reply = self.say(A, "ja")
        chat = self.db.get_chat(A)
        self.assertEqual(chat["plan_name"], "Anna Müller")
        self.assertEqual(self.db.follows(A), ["Anna Müller"])
        # FR9/FR15: the bot now waits for a reminder schedule.
        self.assertEqual(self.db.get_dialogue(A),
                         {**self.db.get_dialogue(A), "kind": "confirm_schedule",
                          "payload": {"rules": None}})
        self.assertEqual(len(reply), 1)
        text = reply[0]
        self.assertIn("Sa 14:00–16:00 Tor, mit Clara", text)
        self.assertIn("So 16:00–18:00 Bar, allein", text)
        self.assertNotIn("Anna Schmidt", text)
        self.assertLess(text.index("Tor"), text.index("Bar"))
        # FR17: the reminder question names the 60-minute default.
        self.assertIn("60 Minuten", text)
        self.assertEqual(text, t("claimed", "de", name="Anna Müller", shifts=(
            "Sa 14:00–16:00 Tor, mit Clara\nSo 16:00–18:00 Bar, allein")))

    def test_confirm_no_asks_again(self):
        self.accepted(A)
        self.say(A, "Ana Mueller")
        self.assertEqual(self.say(A, "nein"), [t("ask_name_again", "de")])
        self.assertIsNone(self.db.get_chat(A)["plan_name"])
        self.assertEqual(self.db.get_dialogue(A)["kind"], "await_name")
        self.say(A, "Anna Schmidt")
        self.say(A, "ja")
        self.assertEqual(self.db.get_chat(A)["plan_name"], "Anna Schmidt")

    def test_fr10_taken_name_offers_follow(self):
        self.claimed(A, "Ben")
        self.accepted(B)
        self.say(B, "Ben")
        reply = self.say(B, "ja")
        self.assertEqual(reply, [t("name_taken", "de", name="Ben")])
        self.assertEqual(self.db.claimant("Ben"), A)
        self.assertIsNone(self.db.get_chat(B)["plan_name"])
        self.assertEqual(self.db.get_dialogue(B)["kind"], "confirm_follow")
        reply = self.say(B, "ja")
        self.assertEqual(reply, [t("follow_done", "de", name="Ben")])
        self.assertEqual(self.db.follows(B), ["Ben"])
        self.assertEqual(self.db.claimant("Ben"), A)

    def test_fr10_taken_name_follow_declined(self):
        self.claimed(A, "Ben")
        self.accepted(B)
        self.say(B, "Ben")
        self.say(B, "ja")
        reply = self.say(B, "nein")
        self.assertEqual(reply, [t("cancelled", "de")])
        self.assertEqual(self.db.follows(B), [])

    def test_unrelated_answer_drops_dialogue(self):
        self.accepted(A)
        self.say(A, "Ana Mueller")
        # Not yes/no and no plan name: the confirm is dropped, the text read anew.
        reply = self.say(A, "Zacharias")
        self.assertEqual(reply, [t("name_not_found", "de", name="Zacharias")])
        self.assertIsNone(self.db.get_chat(A)["plan_name"])


class HouseholdTest(DialogueTestBase):
    """Task 27: follow / unfollow (FR11, FR12)."""

    def test_fr11_follow_after_confirm(self):
        self.claimed(A, "Anna Müller")
        self.llm.add({"kind": "follow", "person": "Ben"})
        reply = self.say(A, "erinnere mich auch für Ben")
        self.assertEqual(reply, [t("confirm_follow", "de", name="Ben")])
        self.assertEqual(self.db.follows(A), ["Anna Müller"])
        reply = self.say(A, "ja")
        self.assertEqual(reply, [t("follow_done", "de", name="Ben")])
        self.assertEqual(self.db.follows(A), ["Anna Müller", "Ben"])
        self.assertIsNone(self.db.get_dialogue(A))

    def test_follow_declined_changes_nothing(self):
        self.claimed(A, "Ben")
        self.llm.add({"kind": "follow", "person": "Clara"})
        self.say(A, "erinnere mich auch für Clara")
        self.assertEqual(self.say(A, "nein"), [t("cancelled", "de")])
        self.assertEqual(self.db.follows(A), ["Ben"])

    def test_follow_several_candidates_numbered_choice(self):
        self.claimed(A, "Ben")
        self.llm.add({"kind": "follow", "person": "Anna"})
        reply = self.say(A, "erinnere mich auch für Anna")
        self.assertEqual(len(reply), 1)
        self.assertIn("1. Anna Müller", reply[0])
        self.assertIn("2. Anna Schmidt", reply[0])
        self.assertEqual(self.db.get_dialogue(A)["kind"], "choose_follow")
        self.assertEqual(self.say(A, "3"), [t("choice_invalid", "de", max=2)])
        reply = self.say(A, "2")
        self.assertEqual(reply, [t("follow_done", "de", name="Anna Schmidt")])
        self.assertEqual(self.db.follows(A), ["Anna Schmidt", "Ben"])
        self.assertIsNone(self.db.get_dialogue(A))

    def test_follow_unknown_name(self):
        self.claimed(A, "Ben")
        self.llm.add({"kind": "follow", "person": "Zacharias"})
        reply = self.say(A, "erinnere mich auch für Zacharias")
        self.assertEqual(reply, [t("person_not_found", "de", name="Zacharias")])
        self.assertEqual(self.db.follows(A), ["Ben"])
        self.assertIsNone(self.db.get_dialogue(A))

    def test_fr12_unfollow_removes(self):
        self.claimed(A, "Anna Müller")
        self.db.add_follow(A, "Ben")
        self.llm.add({"kind": "unfollow", "person": "Ben"})
        reply = self.say(A, "nicht mehr für Ben")
        self.assertEqual(reply, [t("unfollow_done", "de", name="Ben")])
        self.assertEqual(self.db.follows(A), ["Anna Müller"])
        self.assertEqual(self.db.followers("Ben"), [])

    def test_fr12_unfollow_own_name_refused(self):
        self.claimed(A, "Anna Müller")
        self.db.add_follow(A, "Ben")
        self.llm.add({"kind": "unfollow", "person": "Anna"})
        reply = self.say(A, "nicht mehr für Anna")
        self.assertEqual(reply, [t("unfollow_own", "de", name="Anna Müller")])
        self.assertEqual(self.db.follows(A), ["Anna Müller", "Ben"])

    def test_unfollow_name_not_followed(self):
        self.claimed(A, "Anna Müller")
        self.llm.add({"kind": "unfollow", "person": "Clara"})
        reply = self.say(A, "nicht mehr für Clara")
        self.assertEqual(reply, [t("not_following", "de", name="Clara")])
        self.assertEqual(self.db.follows(A), ["Anna Müller"])

    def test_unknown_intent_kind_is_unclear(self):
        self.claimed(A, "Ben")
        self.db.clear_dialogue(A)   # no schedule question open
        self.llm.add(None)
        self.assertEqual(self.say(A, "blablub"), [t("unclear", "de")])

    def test_open_follow_choice_dropped_by_new_request(self):
        self.claimed(A, "Ben")
        self.llm.add({"kind": "follow", "person": "Anna"},
                     {"kind": "follow", "person": "Clara"})
        self.say(A, "erinnere mich auch für Anna")
        reply = self.say(A, "erinnere mich auch für Clara")
        self.assertEqual(reply, [t("confirm_follow", "de", name="Clara")])
        self.assertEqual(self.db.get_dialogue(A)["kind"], "confirm_follow")


def rules_answer(*rules):
    """An LLM answer for set_schedule with the unused fields null."""
    full = [{"kind": r["kind"], "minutes": r.get("minutes"), "day": r.get("day"),
             "time": r.get("time")} for r in rules]
    return {"kind": "set_schedule", "schedule": full}


EVENING_AND_HALF_HOUR = rules_answer({"kind": "clock", "day": "before", "time": "20:00"},
                                     {"kind": "before", "minutes": 30})


class ScheduleTest(DialogueTestBase):
    """Task 29: reminder schedules, pause, resume (FR15, FR16, FR19, FR20)."""

    def test_fr15_answer_to_claim_question_is_repeated_and_stored_on_yes(self):
        self.claimed(A, "Ben")
        self.llm.add(EVENING_AND_HALF_HOUR)
        reply = self.say(A, "am Abend vorher um 8 und nochmal eine halbe Stunde vorher")
        self.assertEqual(reply, [t("schedule_confirm", "de",
                                   schedule="20:00 am Abend vorher und 30 Minuten vorher")])
        self.assertIsNone(self.db.get_chat(A)["schedule"])
        self.assertEqual(self.db.get_dialogue(A)["kind"], "confirm_schedule")
        reply = self.say(A, "ja")
        self.assertEqual(reply, [t("schedule_stored", "de",
                                   schedule="20:00 am Abend vorher und 30 Minuten vorher")])
        self.assertEqual(self.db.get_chat(A)["schedule"],
                         [{"kind": "clock", "day": "before", "time": "20:00"},
                          {"kind": "before", "minutes": 30}])
        self.assertIsNone(self.db.get_dialogue(A))
        self.assertEqual(len(self.llm.calls), 1)

    def test_fr15_english_plain_words(self):
        self.say(A, "language en")
        self.claimed(A, "Ben")
        self.llm.add(EVENING_AND_HALF_HOUR)
        reply = self.say(A, "the evening before at 8 and again half an hour before")
        self.assertEqual(reply, [t("schedule_confirm", "en",
                                   schedule="20:00 the evening before and 30 minutes before")])
        self.say(A, "yes")
        self.assertEqual(len(self.db.get_chat(A)["schedule"]), 2)

    def test_schedule_declined_changes_nothing(self):
        self.claimed(A, "Ben")
        self.db.set_schedule(A, [{"kind": "before", "minutes": 30}])
        self.llm.add(rules_answer({"kind": "before", "minutes": 60}))
        self.say(A, "erinner mich eine Stunde vorher")
        self.assertEqual(self.say(A, "nein"), [t("cancelled", "de")])
        self.assertEqual(self.db.get_chat(A)["schedule"], [{"kind": "before", "minutes": 30}])
        self.assertIsNone(self.db.get_dialogue(A))

    def test_fr16_unreadable_answer_to_claim_question_asks_again(self):
        self.claimed(A, "Ben")
        self.llm.add({"kind": "set_schedule", "schedule": []})
        reply = self.say(A, "irgendwann")
        self.assertEqual(reply, [t("schedule_unclear", "de")])
        self.assertIsNone(self.db.get_chat(A)["schedule"])
        # Still waiting: the next try is read as a schedule.
        self.llm.add(rules_answer({"kind": "before", "minutes": 45}))
        reply = self.say(A, "45 Minuten vorher")
        self.assertEqual(reply, [t("schedule_confirm", "de", schedule="45 Minuten vorher")])

    def test_fr16_unreadable_answer_to_confirm_keeps_schedule(self):
        self.claimed(A, "Ben")
        self.db.set_schedule(A, [{"kind": "before", "minutes": 30}])
        self.llm.add(rules_answer({"kind": "before", "minutes": 60}), None)
        self.say(A, "erinner mich lieber eine Stunde vorher")
        reply = self.say(A, "irgendwann")
        self.assertEqual(reply, [t("schedule_unclear", "de")])
        self.assertEqual(self.db.get_chat(A)["schedule"], [{"kind": "before", "minutes": 30}])

    def test_correction_while_confirming_asks_again(self):
        self.claimed(A, "Ben")
        self.llm.add(rules_answer({"kind": "before", "minutes": 60}),
                     rules_answer({"kind": "before", "minutes": 45}))
        self.say(A, "eine Stunde vorher")
        reply = self.say(A, "lieber 45 Minuten vorher")
        self.assertEqual(reply, [t("schedule_confirm", "de", schedule="45 Minuten vorher")])
        self.say(A, "ja")
        self.assertEqual(self.db.get_chat(A)["schedule"], [{"kind": "before", "minutes": 45}])

    def test_fr19_change_replaces_old_schedule(self):
        self.claimed(A, "Ben")
        self.db.clear_dialogue(A)
        self.db.set_schedule(A, [{"kind": "before", "minutes": 30}])
        self.llm.add(rules_answer({"kind": "before", "minutes": 60}))
        reply = self.say(A, "erinner mich lieber eine Stunde vorher")
        self.assertEqual(reply, [t("schedule_confirm", "de", schedule="60 Minuten vorher")])
        self.say(A, "ja")
        self.assertEqual(self.db.get_chat(A)["schedule"], [{"kind": "before", "minutes": 60}])

    def test_other_request_after_claim_question_is_handled_once(self):
        self.claimed(A, "Ben")
        self.llm.add({"kind": "follow", "person": "Clara"})
        reply = self.say(A, "erinnere mich auch für Clara")
        self.assertEqual(reply, [t("confirm_follow", "de", name="Clara")])
        self.assertEqual(len(self.llm.calls), 1)

    def test_fr20_pause_and_resume(self):
        self.claimed(A, "Ben")
        self.assertEqual(self.say(A, "pause"), [t("pause_done", "de")])
        self.assertTrue(self.db.get_chat(A)["paused"])
        self.assertEqual(self.say(A, "weiter"), [t("resume_done", "de")])
        self.assertFalse(self.db.get_chat(A)["paused"])
        self.say(A, "Pause!")
        self.assertEqual(self.say(A, "resume"), [t("resume_done", "de")])
        self.assertFalse(self.db.get_chat(A)["paused"])
        self.assertEqual(self.llm.calls, [])

    def test_fr20_pause_from_free_text(self):
        self.claimed(A, "Ben")
        self.db.clear_dialogue(A)
        self.llm.add({"kind": "pause"})
        self.assertEqual(self.say(A, "bitte keine Erinnerungen mehr bis Sonntag"),
                         [t("pause_done", "de")])
        self.assertTrue(self.db.get_chat(A)["paused"])


FRI_NOON = datetime(2027, 7, 9, 12, 0, tzinfo=TZ)
SAT_MORNING = datetime(2027, 7, 10, 8, 0, tzinfo=TZ)

QUESTION_SHIFTS = [
    shift("q1", "Schranke", 9, 18, 20, ["Ben"], position=0),
    shift("q2", "Kasse", 10, 12, 14, ["Anna Müller", "Clara"], position=1),
    shift("q3", "Tor", 10, 14, 16, ["Ben", "Clara", "Dora"], position=2),
    shift("q4", "Tor", 11, 10, 12, ["Ben", "Emil"], position=3),
    shift("q5", "Bar", 10, 9, 11, ["Ben"], position=4),
]


class QuestionTest(DialogueTestBase):
    """Task 30: today, day, all, partners, unclear (FR21-FR24)."""

    def setUp(self):
        super().setUp()
        self.db.replace_shifts(QUESTION_SHIFTS)

    def ready(self, chat_id, name):
        self.claimed(chat_id, name)
        self.db.clear_dialogue(chat_id)   # no schedule question open

    def say_at(self, chat_id, text, now):
        return dialogue.handle_message(self.db, self.sheet, self.llm, chat_id, text, now)

    def test_fr21_today_lists_own_and_followed_in_time_order(self):
        self.ready(A, "Anna Müller")
        self.db.add_follow(A, "Ben")
        self.llm.add({"kind": "today"})
        reply = self.say_at(A, "was hab ich heute?", SAT_MORNING)
        self.assertEqual(reply, [t("list_today", "de", lines="\n".join([
            "Ben: Sa 09:00–11:00 Bar, allein",
            "Sa 12:00–14:00 Kasse, mit Clara",
            "Ben: Sa 14:00–16:00 Tor, mit Clara, Dora",
        ]))])
        self.assertIsNone(self.db.get_dialogue(A))

    def test_fr21_today_short_command_english(self):
        self.say(A, "language en")
        self.ready(A, "Anna Müller")
        reply = self.say_at(A, "heute", SAT_MORNING)
        self.assertEqual(reply, [t("list_today", "en",
                                   lines="Sat 12:00–14:00 Kasse, with Clara")])
        self.assertEqual(self.llm.calls, [])

    def test_fr21_no_shifts_today(self):
        self.ready(A, "Anna Müller")
        self.assertEqual(self.say_at(A, "heute", FRI_NOON), [t("no_shifts_today", "de")])

    def test_fr21_no_overview_unasked(self):
        self.ready(A, "Anna Müller")
        self.say_at(A, "heute", SAT_MORNING)
        self.assertIsNone(self.db.next_outbox())   # answers are replies, nothing is queued

    def test_fr23_day(self):
        self.ready(B, "Ben")
        self.llm.add({"kind": "day", "day": "2027-07-11"})
        reply = self.say_at(B, "was hab ich am Sonntag?", FRI_NOON)
        self.assertEqual(reply, [t("list_day", "de", day="Sonntag",
                                   lines="So 10:00–12:00 Tor, mit Emil")])

    def test_fr24_morgen_free_text_gives_tomorrow(self):
        self.ready(B, "Ben")
        self.llm.add({"kind": "day", "day": "2027-07-10"})
        reply = self.say_at(B, "wann muss ich morgen ran", FRI_NOON)
        self.assertEqual(reply, [t("list_day", "de", day="Samstag", lines="\n".join([
            "Sa 09:00–11:00 Bar, allein",
            "Sa 14:00–16:00 Tor, mit Clara, Dora",
        ]))])

    def test_day_without_shifts_is_no_shifts_day_not_unclear(self):
        self.ready(A, "Anna Müller")
        # "morgen" before the festival: a day with no shifts at all.
        reply = self.say(A, "morgen")
        self.assertEqual(reply, [t("no_shifts_day", "de", day="Freitag")])
        # A festival day without own shifts.
        reply = self.say_at(A, "morgen", SAT_MORNING)
        self.assertEqual(reply, [t("no_shifts_day", "de", day="Sonntag")])

    def test_fr23_all_shifts_in_date_and_time_order(self):
        self.ready(B, "Ben")
        self.llm.add({"kind": "all"})
        reply = self.say_at(B, "alle meine Schichten", FRI_NOON)
        self.assertEqual(reply, [t("list_all", "de", lines="\n".join([
            "Fr 18:00–20:00 Schranke, allein",
            "Sa 09:00–11:00 Bar, allein",
            "Sa 14:00–16:00 Tor, mit Clara, Dora",
            "So 10:00–12:00 Tor, mit Emil",
        ]))])

    def test_all_without_shifts(self):
        self.ready(A, "Anna Müller")
        self.db.replace_shifts([q for q in QUESTION_SHIFTS if q.id != "q2"])
        self.assertEqual(self.say_at(A, "alle", FRI_NOON), [t("no_shifts", "de")])

    def test_fr22_partners_next_upcoming_says_which_day(self):
        self.ready(B, "Ben")
        self.llm.add({"kind": "partners", "chore": "Tor"})
        reply = self.say_at(B, "mit wem mach ich Tor?", FRI_NOON)
        self.assertEqual(reply, [t("partners", "de", day="Samstag", chore="Tor",
                                   start="14:00", end="16:00", names="Clara, Dora")])

    def test_partners_given_day(self):
        self.ready(B, "Ben")
        self.llm.add({"kind": "partners", "chore": "tor", "day": "2027-07-11"})
        reply = self.say_at(B, "mit wem mach ich am Sonntag Tor?", FRI_NOON)
        self.assertEqual(reply, [t("partners", "de", day="Sonntag", chore="Tor",
                                   start="10:00", end="12:00", names="Emil")])

    def test_partners_skips_past_shift(self):
        self.ready(B, "Ben")
        self.llm.add({"kind": "partners", "chore": "Tor"})
        reply = self.say_at(B, "mit wem mach ich Tor?", datetime(2027, 7, 10, 17, 0, tzinfo=TZ))
        self.assertEqual(reply, [t("partners", "de", day="Sonntag", chore="Tor",
                                   start="10:00", end="12:00", names="Emil")])

    def test_partners_alone_and_not_found(self):
        self.ready(B, "Ben")
        self.llm.add({"kind": "partners", "chore": "Schranke"},
                     {"kind": "partners", "chore": "Küche"})
        self.assertEqual(self.say_at(B, "mit wem mach ich Schranke?", FRI_NOON),
                         [t("partners_alone", "de", day="Freitag", chore="Schranke",
                            start="18:00", end="20:00")])
        self.assertEqual(self.say_at(B, "mit wem mach ich Küche?", FRI_NOON),
                         [t("partners_not_found", "de", chore="Küche")])

    def test_partners_without_chore_is_next_shift(self):
        self.ready(B, "Ben")
        self.llm.add({"kind": "partners"})
        reply = self.say_at(B, "mit wem bin ich als nächstes?", SAT_MORNING)
        self.assertEqual(reply, [t("partners_alone", "de", day="Samstag", chore="Bar",
                                   start="09:00", end="11:00")])

    def test_fr24_unclear_asks_back_and_changes_nothing(self):
        self.ready(B, "Ben")
        self.llm.add({"kind": "unclear"})
        before = self.db.get_chat(B)
        self.assertEqual(self.say_at(B, "hmm äh", FRI_NOON), [t("unclear", "de")])
        self.assertEqual(self.db.get_chat(B), before)
        self.assertEqual(self.db.follows(B), ["Ben"])
        self.assertIsNone(self.db.get_dialogue(B))


class HelpLanguageLeaveTest(DialogueTestBase):
    """Task 31: help, language, leave (FR30-FR32) and small dialogue fixes."""

    def ready(self, chat_id, name):
        self.claimed(chat_id, name)
        self.db.clear_dialogue(chat_id)   # no schedule question open

    def test_fr31_hilfe_gives_short_help(self):
        self.ready(A, "Ben")
        reply = self.say(A, "hilfe")
        self.assertEqual(reply, [t("help", "de")])
        self.assertLessEqual(len(reply[0].splitlines()), 8)
        self.assertEqual(self.llm.calls, [])

    def test_fr31_help_from_free_text(self):
        self.ready(A, "Ben")
        self.llm.add({"kind": "help"})
        self.assertEqual(self.say(A, "was kann ich dich fragen?"), [t("help", "de")])

    def test_fr31_help_while_joining_keeps_name_flow(self):
        self.accepted(A)
        self.assertEqual(self.say(A, "hilfe"), [t("help", "de")])
        self.assertEqual(self.db.get_dialogue(A)["kind"], "await_name")
        self.say(A, "Ana Mueller")
        self.assertEqual(self.say(A, "help"), [t("help", "de")])
        self.assertEqual(self.db.get_dialogue(A)["kind"], "confirm_name")
        self.say(A, "ja")
        self.assertEqual(self.db.get_chat(A)["plan_name"], "Anna Müller")

    def test_fr30_english_please_then_answers_in_english(self):
        self.ready(A, "Anna Müller")
        reply = self.say(A, "English please")
        self.assertEqual(reply, [t("language_switched", "en")])
        self.assertEqual(self.db.get_chat(A)["language"], "en")
        self.llm.add(None)
        self.assertEqual(self.say(A, "blablub"), [t("unclear", "en")])
        self.assertEqual(self.say(A, "hilfe"), [t("help", "en")])

    def test_fr30_language_from_free_text_and_back(self):
        self.ready(A, "Ben")
        self.llm.add({"kind": "language", "language": "en"})
        self.assertEqual(self.say(A, "can you write in english?"),
                         [t("language_switched", "en")])
        self.assertEqual(self.say(A, "deutsch"), [t("language_switched", "de")])
        self.assertEqual(self.db.get_chat(A)["language"], "de")

    def test_fr30_language_while_joining(self):
        self.accepted(A)
        self.assertEqual(self.say(A, "english"), [t("language_switched", "en")])
        self.assertEqual(self.db.get_dialogue(A)["kind"], "await_name")
        self.assertEqual(self.say(A, "Ana Mueller"),
                         [t("confirm_name", "en", name="Anna Müller")])
        self.assertEqual(self.say(A, "English please"), [t("language_switched", "en")])
        self.assertEqual(self.db.get_dialogue(A)["kind"], "confirm_name")
        self.assertEqual(self.llm.calls, [])

    def test_fr32_leave_confirmed_releases_name_and_stops_everything(self):
        self.ready(A, "Ben")
        self.db.add_follow(A, "Clara")
        self.db.set_schedule(A, [{"kind": "before", "minutes": 30}])
        reply = self.say(A, "raus")
        self.assertEqual(reply, [t("confirm_leave", "de", name="Ben")])
        self.assertEqual(self.db.get_chat(A)["plan_name"], "Ben")   # nothing yet
        self.assertEqual(self.say(A, "ja"), [t("leave_done", "de")])
        chat = self.db.get_chat(A)
        self.assertIsNone(chat["plan_name"])
        self.assertFalse(chat["accepted"])
        self.assertIsNone(chat["schedule"])
        self.assertEqual(self.db.follows(A), [])
        self.assertIsNone(self.db.get_dialogue(A))
        self.assertNotIn(A, [c["chat_id"] for c in self.db.list_chats(accepted_only=True)])
        self.assertEqual(self.db.followers("Ben"), [])
        self.assertEqual(self.db.followers("Clara"), [])
        # "Ben" can now be claimed by another chat.
        self.claimed(B, "Ben")
        self.assertEqual(self.db.claimant("Ben"), B)

    def test_fr32_leave_from_free_text(self):
        self.ready(A, "Ben")
        self.llm.add({"kind": "leave"})
        self.assertEqual(self.say(A, "ich will raus"), [t("confirm_leave", "de", name="Ben")])
        self.say(A, "ja")
        self.assertIsNone(self.db.claimant("Ben"))

    def test_fr32_leave_declined_changes_nothing(self):
        self.ready(A, "Ben")
        self.say(A, "raus")
        self.assertEqual(self.say(A, "nein"), [t("cancelled", "de")])
        chat = self.db.get_chat(A)
        self.assertEqual(chat["plan_name"], "Ben")
        self.assertTrue(chat["accepted"])
        self.assertEqual(self.db.follows(A), ["Ben"])
        self.assertIsNone(self.db.get_dialogue(A))

    def test_choose_name_no_asks_name_again(self):
        self.accepted(A)
        self.say(A, "anna")
        self.assertEqual(self.say(A, "nein"), [t("ask_name_again", "de")])
        self.assertEqual(self.db.get_dialogue(A)["kind"], "await_name")

    def test_yes_to_claim_question_keeps_default(self):
        self.claimed(A, "Ben")
        self.assertEqual(self.say(A, "ja"), [t("schedule_default_kept", "de")])
        self.assertIsNone(self.db.get_chat(A)["schedule"])
        self.assertIsNone(self.db.get_dialogue(A))
        self.assertEqual(self.llm.calls, [])

    def test_ok_and_no_to_claim_question_keep_default(self):
        for chat_id, name, answer in ((A, "Ben", "ok"), (B, "Clara", "nein")):
            self.claimed(chat_id, name)
            self.assertEqual(self.say(chat_id, answer), [t("schedule_default_kept", "de")])
            self.assertIsNone(self.db.get_chat(chat_id)["schedule"])
            self.assertIsNone(self.db.get_dialogue(chat_id))

    def test_yes_after_unreadable_change_keeps_own_schedule(self):
        self.claimed(A, "Ben")
        self.db.set_schedule(A, [{"kind": "before", "minutes": 30}])
        self.llm.add(rules_answer({"kind": "before", "minutes": 60}), None)
        self.say(A, "erinner mich lieber eine Stunde vorher")
        self.say(A, "irgendwann")
        self.assertEqual(self.say(A, "ja"), [t("cancelled", "de")])
        self.assertEqual(self.db.get_chat(A)["schedule"], [{"kind": "before", "minutes": 30}])



# --- task 32: swap flow and answering requests (FR25-FR28, FR14) ------------------------

SWAP_SHIFTS = [
    shift("ben_tor", "Tor", 10, 14, 16, ["Ben"], position=0),            # E2
    shift("clara_schranke", "Schranke", 11, 10, 12, ["Clara"], position=1),  # E3
    shift("opa_bar", "Bar", 11, 18, 20, ["Opa"], position=2),            # E4
    shift("ben_bar", "Bar", 10, 18, 20, ["Ben"], position=3),            # E5
    shift("anna_kasse", "Kasse", 11, 8, 10, ["Anna"], position=4),       # E6
    shift("clara_kasse", "Kasse", 11, 13, 14, ["Clara"], position=5),    # E7
    shift("eva_tor", "Tor", 11, 8, 10, ["Eva Berg"], position=6),        # E8
    shift("eva2_tor", "Tor", 11, 10, 12, ["Eva Ott"], position=7),       # E9
]
SWAP_TABS = {"Plan": [["Tag", "Zeit", "", "", "Name"]]
             + [["", "", "", "", s.names[0][0]] for s in SWAP_SHIFTS]}

BEN, CLARA, ANNA, HOUSE = "dm:+49100", "dm:+49200", "dm:+49300", "dm:+49400"


def swap_answer(person, chore=None, day=None, other_chore=None, other_day=None):
    return {"kind": "swap", "person": person, "chore": chore, "day": day,
            "other_chore": other_chore, "other_day": other_day, "schedule": None,
            "language": None, "number": None}


TOR_SAT_WITH_CLARA = swap_answer("Clara", chore="Tor", day="2027-07-10")


class SwapDialogueTest(DialogueTestBase):
    """Task 32: swap intent, numbered choices, confirm, and answering (FR25-FR28, FR14)."""

    def setUp(self):
        super().setUp()
        self.db.replace_shifts(SWAP_SHIFTS)
        self.sheet = FakeSheet(SWAP_TABS)
        for chat_id, name in ((BEN, "Ben"), (CLARA, "Clara"), (ANNA, "Anna")):
            self.member(chat_id, name)
        self.member(HOUSE)
        self.db.add_follow(HOUSE, "Clara")   # Clara's household chat
        self.db.add_follow(ANNA, "Opa")      # Opa has no phone (FR14)

    def member(self, chat_id, name=None):
        self.db.create_chat(chat_id, chat_id[3:], NOW)
        self.db.accept_chat(chat_id)
        if name:
            self.db.claim_name(chat_id, name)

    def outbox(self):
        rows = self.db._conn.execute("SELECT target, text FROM outbox ORDER BY id").fetchall()
        return [(r[0], r[1]) for r in rows]

    def swaps(self):
        return [dict(r) for r in self.db._conn.execute(
            "SELECT id, from_shift, to_name, to_shift, status FROM swaps ORDER BY id")]

    def request(self, answer=TOR_SAT_WITH_CLARA):
        self.llm.add(answer)
        self.say(BEN, "ich will tauschen")
        return self.say(BEN, "ja")

    def test_fr25_statement_and_confirm(self):
        self.llm.add(TOR_SAT_WITH_CLARA)
        reply = self.say(BEN, "ich will Tor am Samstag mit Clara tauschen")
        self.assertEqual(reply, ["Du gibst Sa 14:00–16:00 Tor an Clara ab.\n"
                                 "Soll ich Clara fragen? (ja/nein)"])
        self.assertEqual(self.db.get_dialogue(BEN)["kind"], "confirm_swap")
        self.assertEqual(self.swaps(), [])
        self.assertEqual(self.outbox(), [])

    def test_fr26_yes_asks_every_chat_following_clara(self):
        reply = self.request()
        self.assertEqual(reply, [t("swap_sent", "de", other="Clara")])
        self.assertIsNone(self.db.get_dialogue(BEN))
        self.assertEqual([s["status"] for s in self.swaps()], ["pending"])
        targets = [target for target, _ in self.outbox()]
        self.assertEqual(sorted(targets), ["+49200", "+49400"])
        self.assertTrue(all("(ja/nein)" in text for _, text in self.outbox()))

    def test_confirm_swap_no_cancels(self):
        self.llm.add(TOR_SAT_WITH_CLARA)
        self.say(BEN, "ich will tauschen")
        self.assertEqual(self.say(BEN, "nein"), [t("cancelled", "de")])
        self.assertIsNone(self.db.get_dialogue(BEN))
        self.assertEqual(self.swaps(), [])

    def test_choose_shift_numbered_then_statement(self):
        self.llm.add(swap_answer("Clara"))
        reply = self.say(BEN, "ich will mit Clara tauschen")
        self.assertIn("1. Sa 14:00–16:00 Tor", reply[0])
        self.assertIn("2. Sa 18:00–20:00 Bar", reply[0])
        self.assertEqual(self.db.get_dialogue(BEN)["kind"], "choose_shift")
        self.assertEqual(self.say(BEN, "7"), [t("choice_invalid", "de", max=2)])
        self.assertEqual(self.db.get_dialogue(BEN)["kind"], "choose_shift")
        reply = self.say(BEN, "2")
        self.assertIn("Sa 18:00–20:00 Bar an Clara ab", reply[0])
        self.assertEqual(self.db.get_dialogue(BEN)["kind"], "confirm_swap")
        self.say(BEN, "ja")
        self.assertEqual(self.swaps()[0]["from_shift"], "ben_bar")

    def test_choose_swap_target_person_then_other_shift(self):
        self.llm.add(swap_answer("Eva", chore="Tor", day="2027-07-10"))
        reply = self.say(BEN, "Tor am Samstag an Eva abgeben")
        self.assertIn("1. Eva Berg", reply[0])
        self.assertEqual(self.db.get_dialogue(BEN)["kind"], "choose_swap_target")
        reply = self.say(BEN, "2")
        self.assertIn("an Eva Ott ab", reply[0])
        self.assertEqual(self.db.get_dialogue(BEN)["kind"], "confirm_swap")

        self.llm.add(swap_answer("Clara", chore="Tor", day="2027-07-10",
                                 other_day="2027-07-11"))
        reply = self.say(BEN, "Tor am Samstag gegen eine Sonntagsschicht von Clara")
        self.assertIn("1. So 10:00–12:00 Schranke", reply[0])
        self.assertEqual(self.db.get_dialogue(BEN)["kind"], "choose_swap_target")
        reply = self.say(BEN, "2")
        self.assertIn("Clara gibt dir So 13:00–14:00 Kasse", reply[0])
        self.say(BEN, "ja")
        self.assertEqual(self.swaps()[0]["to_shift"], "clara_kasse")

    def test_choose_no_cancels(self):
        self.llm.add(swap_answer("Clara"))
        self.say(BEN, "ich will mit Clara tauschen")
        self.assertEqual(self.say(BEN, "nein"), [t("cancelled", "de")])
        self.assertIsNone(self.db.get_dialogue(BEN))

    def test_refused_draft_opens_no_dialogue(self):
        self.llm.add(swap_answer("Zacharias", chore="Tor"))
        reply = self.say(BEN, "Tor mit Zacharias tauschen")
        self.assertEqual(reply, [t("person_not_found", "de", name="Zacharias")])
        self.assertIsNone(self.db.get_dialogue(BEN))

    def test_shift_gone_before_confirm_sends_nothing(self):
        self.llm.add(TOR_SAT_WITH_CLARA)
        self.say(BEN, "ich will tauschen")
        self.db.replace_shifts([s for s in SWAP_SHIFTS if s.id != "ben_tor"])
        reply = self.say(BEN, "ja")
        self.assertEqual(reply, [t("swap_failed", "de", a="Ben", b="Clara")])
        self.assertEqual(self.swaps(), [])
        self.assertEqual(self.outbox(), [])
        self.assertIsNone(self.db.get_dialogue(BEN))

    def test_fr27_clara_yes_applies_swap(self):
        self.request()
        self.db._conn.execute("DELETE FROM outbox")
        reply = self.say(CLARA, "ja")
        self.assertEqual(reply, [])   # the notices go through the outbox
        self.assertEqual(self.sheet.writes, [{"'Plan'!E2": "Clara"}])
        self.assertEqual([n for n, _ in self.db.shift_by_id("ben_tor").names], ["Clara"])
        self.assertEqual(self.swaps()[0]["status"], "accepted")
        self.assertIn("+49100", [target for target, _ in self.outbox()])

    def test_fr28_clara_no_tells_ben(self):
        self.request()
        self.db._conn.execute("DELETE FROM outbox")
        self.assertEqual(self.say(CLARA, "nein"), [])
        self.assertEqual(self.swaps()[0]["status"], "declined")
        self.assertIn(("+49100", t("swap_declined", "de", other="Clara")), self.outbox())
        self.assertEqual(self.sheet.writes, [])

    def test_fr14_anna_answers_for_unclaimed_opa(self):
        self.request(swap_answer("Opa", chore="Tor", day="2027-07-10"))
        self.assertEqual([target for target, _ in self.outbox()], ["+49300"])
        self.assertEqual(self.say(ANNA, "ja"), [])
        self.assertEqual(self.sheet.writes, [{"'Plan'!E2": "Opa"}])
        self.assertEqual(self.swaps()[0]["status"], "accepted")

    def test_two_open_requests_get_a_numbered_list_first(self):
        self.request()
        self.request(swap_answer("Clara", chore="Bar", day="2027-07-10"))
        reply = self.say(CLARA, "ja")
        self.assertEqual(len(reply), 1)
        self.assertIn("1. ", reply[0])
        self.assertIn("2. ", reply[0])
        self.assertIn("Sa 14:00–16:00 Tor", reply[0])
        self.assertIn("Sa 18:00–20:00 Bar", reply[0])
        self.assertEqual(self.db.get_dialogue(CLARA)["kind"], "choose_swap_answer")
        self.assertEqual(self.sheet.writes, [])
        self.assertEqual(self.say(CLARA, "3"), [t("choice_invalid", "de", max=2)])
        self.assertEqual(self.say(CLARA, "2"), [])
        self.assertEqual([s["status"] for s in self.swaps()], ["pending", "accepted"])
        self.assertEqual(self.sheet.writes, [{"'Plan'!E5": "Clara"}])
        self.assertIsNone(self.db.get_dialogue(CLARA))
        # One left: the next "nein" answers it at once.
        self.assertEqual(self.say(CLARA, "nein"), [])
        self.assertEqual([s["status"] for s in self.swaps()], ["declined", "accepted"])

    def test_request_answered_meanwhile_is_gone(self):
        self.request()
        self.request(swap_answer("Clara", chore="Bar", day="2027-07-10"))
        self.say(CLARA, "ja")
        self.db.set_swap_status(self.swaps()[0]["id"], "declined", HOUSE)
        self.assertEqual(self.say(CLARA, "1"), [t("swap_gone", "de")])
        self.assertIsNone(self.db.get_dialogue(CLARA))

    def test_yes_without_open_request_is_unclear(self):
        self.assertEqual(self.say(CLARA, "ja"), [t("unclear", "de")])

    def test_requester_cannot_answer_own_request(self):
        self.db.add_follow(BEN, "Clara")
        self.request()
        self.assertEqual(self.say(BEN, "ja"), [t("unclear", "de")])
        self.assertEqual(self.swaps()[0]["status"], "pending")

    def test_request_question_supersedes_open_claim_question(self):
        self.db.release_name(CLARA)
        self.db.unaccept_chat(CLARA)
        self.claimed(CLARA, "Clara")          # leaves the FR9 schedule question open
        self.request()
        self.assertEqual(self.say(CLARA, "ja"), [])
        self.assertEqual(self.swaps()[0]["status"], "accepted")

    def test_open_swap_question_survives_help(self):
        self.llm.add(TOR_SAT_WITH_CLARA)
        self.say(BEN, "ich will tauschen")
        self.assertEqual(self.say(BEN, "hilfe"), [t("help", "de")])
        self.assertEqual(self.say(BEN, "ja"), [t("swap_sent", "de", other="Clara")])

    def test_fr32_leaving_drops_own_pending_requests(self):
        self.request()
        self.say(BEN, "raus")
        self.say(BEN, "ja")
        self.assertEqual(self.swaps()[0]["status"], "expired")
        self.assertEqual(self.say(CLARA, "ja"), [t("unclear", "de")])


if __name__ == "__main__":
    unittest.main()
