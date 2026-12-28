"""Tests for texts.py: every user-facing text, de and en (spec 010, task 2)."""

import string
import unittest

import texts


def placeholders(template):
    return {name for _, name, _, _ in string.Formatter().parse(template) if name}


# Keys every flow in the plan needs (tasks.md, task 2).
REQUIRED_KEYS = {
    # joining
    "greeting", "keyword_wrong", "accepted",
    "name_not_found", "name_candidates", "confirm_name", "ask_name_again", "name_taken",
    "claimed",
    # households
    "confirm_follow", "follow_candidates", "follow_done", "person_not_found",
    "unfollow_done", "unfollow_own", "not_following",
    # reminders
    "schedule_confirm", "schedule_unclear", "schedule_stored", "schedule_default_kept",
    "pause_done", "resume_done",
    "reminder_own", "reminder_other",
    # change notices
    "change_added_own", "change_added_other",
    "change_removed_own", "change_removed_other",
    "change_moved_own", "change_moved_other",
    # questions
    "shift_line", "shift_line_other", "others_with", "others_none",
    "list_today", "list_day", "list_all",
    "no_shifts_today", "no_shifts_day", "no_shifts",
    "partners", "partners_alone", "partners_not_found",
    # dialogue helpers
    "numbered_line", "choice_invalid", "cancelled", "unclear", "help",
    "language_switched", "confirm_leave", "leave_done",
    # swaps
    "swap_choose_own", "swap_choose_other", "swap_other_not_found",
    "swap_no_own_shift", "swap_already_on", "swap_you_already_on",
    "swap_statement", "swap_statement_handover", "swap_sent", "swap_gone", "swap_refused",
    "swap_request_own", "swap_request_other",
    "swap_request_handover_own", "swap_request_handover_other",
    "swap_open_list", "swap_applied", "swap_applied_handover",
    "swap_declined", "swap_declined_ack", "swap_expired", "swap_failed",
    # operator notices
    "op_unreadable_rows", "op_plan_unreachable", "op_google_login",
    "op_swap_failed", "op_purged",
}


class TextsTest(unittest.TestCase):
    def test_both_languages_exist(self):
        self.assertEqual(set(texts.TEXTS), {"de", "en"})

    def test_required_keys_present(self):
        for language in ("de", "en"):
            missing = REQUIRED_KEYS - set(texts.TEXTS[language])
            self.assertFalse(missing, f"{language} misses {sorted(missing)}")

    def test_fr30_same_keys_and_placeholders_in_both_languages(self):
        de, en = texts.TEXTS["de"], texts.TEXTS["en"]
        self.assertEqual(set(de), set(en))
        for key in de:
            self.assertEqual(placeholders(de[key]), placeholders(en[key]), key)

    def test_no_empty_texts(self):
        for language, table in texts.TEXTS.items():
            for key, value in table.items():
                self.assertTrue(value.strip(), f"{language}.{key} is empty")

    def test_fr31_help_is_short_with_one_example_per_line(self):
        for language in ("de", "en"):
            lines = [l for l in texts.t("help", language).splitlines() if l.strip()]
            self.assertLessEqual(len(lines), 8, language)
            for line in lines:
                self.assertTrue(
                    any(q in line for q in ('"', "„", "“")),
                    f"{language} help line without an example: {line!r}",
                )

    def test_privacy_no_phone_target_or_chat_placeholders(self):
        forbidden = ("phone", "number", "target", "chat", "sender", "recipient", "telefon")
        for language, table in texts.TEXTS.items():
            for key, value in table.items():
                for name in placeholders(value):
                    self.assertFalse(
                        any(word in name.lower() for word in forbidden),
                        f"{language}.{key} has placeholder {name!r}",
                    )

    def test_t_fills_fields(self):
        self.assertEqual(texts.t("confirm_name", "de", name="Anna Müller"),
                         "Bist du Anna Müller? (ja/nein)")
        self.assertIn("Anna Müller", texts.t("confirm_name", "en", name="Anna Müller"))

    def test_t_unknown_language_falls_back_to_german(self):
        self.assertEqual(texts.t("unclear", "fr"), texts.t("unclear", "de"))
        self.assertEqual(texts.t("unclear", None), texts.t("unclear", "de"))

    def test_t_unknown_key_raises(self):
        with self.assertRaises(KeyError):
            texts.t("no_such_key", "de")

    def test_claimed_mentions_60_minute_default(self):
        self.assertIn("60 Minuten", texts.t("claimed", "de", name="Ben", shifts="-"))
        self.assertIn("60 minutes", texts.t("claimed", "en", name="Ben", shifts="-"))

    def test_reminder_other_says_whose_shift(self):
        fields = dict(name="Ben", shift="Sa 14:00–16:00 Tor, mit Clara")
        self.assertIn("Ben", texts.t("reminder_other", "de", **fields))
        self.assertIn("Ben", texts.t("reminder_other", "en", **fields))

    def test_language_switched_is_in_target_language(self):
        self.assertIn("English", texts.t("language_switched", "en"))
        self.assertIn("Deutsch", texts.t("language_switched", "de"))

    def test_weekdays(self):
        self.assertEqual(texts.weekday(5, "de"), "Sa")
        self.assertEqual(texts.weekday(5, "en"), "Sat")
        self.assertEqual(texts.weekday(6, "de", long=True), "Sonntag")
        self.assertEqual(texts.weekday(0, "en", long=True), "Monday")
        self.assertEqual(texts.weekday(0, "xx"), "Mo")


if __name__ == "__main__":
    unittest.main()
