"""Spec 016: delete command, its texts and the router tables behind it."""

from __future__ import annotations

import os
import sqlite3
import string
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

import group_data
from group_data import GroupDataStore

ANNA, BEN = "+491700000001", "+491700000002"
SCOPE, OTHER_SCOPE = "group:wg-chat-id", "group:other-chat-id"
REFERENCE = "G-7K3M9Q"
START = datetime(2027, 3, 3, 10, 15, tzinfo=timezone.utc)


class StoreTestCase(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db_path = os.path.join(folder.name, "router.db")
        self.now = START
        self.store = self.open_store()

    def open_store(self) -> GroupDataStore:
        return GroupDataStore(self.db_path, clock=lambda: self.now)

    def wait(self, **duration: int) -> None:
        self.now += timedelta(**duration)

    def add_job(self, reference: str = REFERENCE, scope_id: str = SCOPE, **changes) -> bool:
        values = {
            "kind": "delete", "state": "confirmed", "group_id": scope_id.removeprefix("group:"),
            "language": "de", "source": "chat", "payload": {"bots": ["chores", "rentals"]},
        }
        return self.store.create_job(reference, scope_id=scope_id, **{**values, **changes})


class CommandTests(unittest.TestCase):
    def test_ask(self) -> None:
        for text in ("admin gruppe löschen", "Admin Gruppe loeschen", " admin delete group ", "ADMIN DELETE GROUP!",
                     "admin gruppe lo\u0308schen"):
            self.assertTrue(group_data.is_ask(text), text)
        for text in ("gruppe löschen", "admin delete", "admin reset group", "admin delete group chores", ""):
            self.assertFalse(group_data.is_ask(text), text)

    def test_ask_language(self) -> None:
        self.assertEqual(group_data.ask_language("admin gruppe löschen"), "de")
        self.assertEqual(group_data.ask_language("admin delete group"), "en")

    def test_confirmation_needs_two_words(self) -> None:
        for text in ("ja löschen", "Ja, löschen!", "ja loeschen", "yes delete", "Yes, delete."):
            self.assertTrue(group_data.is_confirm(text), text)
        for text in ("ja", "yes", "ok", "löschen", "delete", "ja löschen wir das"):
            self.assertFalse(group_data.is_confirm(text), text)

    def test_cancel(self) -> None:
        for text in ("nein", "Abbrechen", "no", "cancel."):
            self.assertTrue(group_data.is_cancel(text), text)
        for text in ("ja löschen", "nein danke, später", "note"):
            self.assertFalse(group_data.is_cancel(text), text)


class TextTests(unittest.TestCase):
    def test_both_languages_have_the_same_keys_and_placeholders(self) -> None:
        def placeholders(table: dict) -> dict:
            return {key: {field for _, field, _, _ in string.Formatter().parse(value) if field}
                    for key, value in table.items()}

        self.assertEqual(placeholders(group_data.TEXT["de"]), placeholders(group_data.TEXT["en"]))

    def test_question_names_the_data_the_leaving_and_the_90_days(self) -> None:
        german = group_data.question_text("de", ["12 Aufgaben", "3 Unterkünfte"], is_group=True)
        for part in ("- 12 Aufgaben\n- 3 Unterkünfte", "verlasse ich die Gruppe", "90 Tage", "10 Minuten", "ja löschen", "abbrechen"):
            self.assertIn(part, german)
        english = group_data.question_text("en", ["12 chores"], is_group=True)
        for part in ("- 12 chores", "leave the group", "90 days", "10 minutes", "yes delete", "cancel"):
            self.assertIn(part, english)

    def test_question_in_a_direct_chat_does_not_speak_of_leaving_a_group(self) -> None:
        for language, word in (("de", "Gruppe"), ("en", "group")):
            self.assertNotIn(word, group_data.question_text(language, [], is_group=False))

    def test_goodbye_has_the_reference_and_the_date_in_german_time(self) -> None:
        # 22:30 UTC is already the next day in Germany, in summer and (23:30) in winter.
        german = group_data.goodbye_text("de", REFERENCE, "2027-05-31T22:30:00Z", is_group=True)
        self.assertIn(REFERENCE, german)
        self.assertIn("1. Juni 2027", german)
        english = group_data.goodbye_text("en", REFERENCE, "2027-12-31T23:30:00Z", is_group=True)
        self.assertIn(REFERENCE, english)
        self.assertIn("1 January 2028", english)
        self.assertNotIn("Gruppe", group_data.goodbye_text("de", REFERENCE, "2027-05-31T22:30:00Z", is_group=False))

    def test_restored_names_the_deletion_date(self) -> None:
        self.assertIn("3 March 2027", group_data.restored_text("en", "2027-03-03T10:15:00Z"))
        self.assertIn("3. März 2027", group_data.restored_text("de", "2027-03-03T10:15:00Z"))

    def test_unknown_language_falls_back_to_english(self) -> None:
        for language in (None, "fr"):
            self.assertEqual(group_data.text(language, "cancelled"), group_data.TEXT["en"]["cancelled"])


class RequestTests(StoreTestCase):
    def test_valid_after_9_minutes(self) -> None:
        self.store.ask(SCOPE, ANNA, "de")
        self.wait(minutes=9)
        request = self.store.take_request(SCOPE, ANNA)
        self.assertEqual((request["requested_by"], request["language"]), (ANNA, "de"))
        self.assertIsNone(self.store.take_request(SCOPE, ANNA))  # counts only once

    def test_gone_after_11_minutes(self) -> None:
        self.store.ask(SCOPE, ANNA, "de")
        self.wait(minutes=11)
        self.assertIsNone(self.store.take_request(SCOPE, ANNA))
        self.assertIsNone(self.store.get_request(SCOPE))

    def test_not_valid_for_someone_else_and_stays_open(self) -> None:
        self.store.ask(SCOPE, ANNA, "de")
        self.assertIsNone(self.store.take_request(SCOPE, BEN))
        self.assertIsNone(self.store.take_request(OTHER_SCOPE, ANNA))
        self.assertEqual(self.store.get_request(SCOPE)["requested_by"], ANNA)

    def test_asking_again_starts_the_time_anew(self) -> None:
        self.store.ask(SCOPE, ANNA, "de")
        self.wait(minutes=9)
        self.store.ask(SCOPE, ANNA, "de")
        self.wait(minutes=9)
        self.assertIsNotNone(self.store.take_request(SCOPE, ANNA))


class JobTests(StoreTestCase):
    def test_job_survives_a_restart(self) -> None:
        self.assertTrue(self.add_job())
        job = self.open_store().job_for(SCOPE)
        self.assertEqual(job, self.store.get_job(REFERENCE))
        self.assertEqual((job.reference, job.kind, job.state, job.scope_id, job.group_id, job.language, job.source),
                         (REFERENCE, "delete", "confirmed", SCOPE, "wg-chat-id", "de", "chat"))
        self.assertEqual(job.payload, {"bots": ["chores", "rentals"]})
        self.assertEqual(job.created_at, "2027-03-03T10:15:00Z")
        self.assertFalse(job.operator_told)

    def test_one_job_per_chat_and_per_backup(self) -> None:
        self.assertTrue(self.add_job())
        self.assertFalse(self.add_job("G-222222"))
        self.assertFalse(self.add_job(scope_id=OTHER_SCOPE))
        self.assertEqual([job.scope_id for job in self.store.jobs()], [SCOPE])

    def test_a_new_job_drops_the_open_request(self) -> None:
        self.store.ask(SCOPE, ANNA, "de")
        self.store.ask(OTHER_SCOPE, BEN, "de")
        self.add_job(source="operator")
        self.assertIsNone(self.store.get_request(SCOPE))
        self.assertIsNotNone(self.store.get_request(OTHER_SCOPE))

    def test_state_and_payload(self) -> None:
        self.add_job()
        self.store.set_state(REFERENCE, "removing", {"bots": ["rentals"]})
        self.assertEqual((self.store.get_job(REFERENCE).state, self.store.get_job(REFERENCE).payload),
                         ("removing", {"bots": ["rentals"]}))
        self.store.set_state(REFERENCE, "goodbye")
        self.assertEqual((self.store.get_job(REFERENCE).state, self.store.get_job(REFERENCE).payload),
                         ("goodbye", {"bots": ["rentals"]}))

    def test_operator_is_told_once(self) -> None:
        self.add_job()
        self.assertTrue(self.store.mark_operator_told(REFERENCE))
        self.assertFalse(self.open_store().mark_operator_told(REFERENCE))
        self.assertTrue(self.store.get_job(REFERENCE).operator_told)

    def test_jobs_are_listed_oldest_first_until_they_end(self) -> None:
        self.add_job("G-ZZZZZZ")
        self.wait(seconds=1)
        self.add_job("G-222222", OTHER_SCOPE)
        self.assertEqual([job.reference for job in self.store.jobs()], ["G-ZZZZZZ", "G-222222"])
        self.store.end_job("G-ZZZZZZ")
        self.assertEqual([job.reference for job in self.store.jobs()], ["G-222222"])
        self.assertIsNone(self.store.job_for(SCOPE))
        self.assertIsNone(self.store.get_job("G-ZZZZZZ"))


class SilenceTests(StoreTestCase):
    def test_silence_until_it_is_ended(self) -> None:
        self.assertFalse(self.store.is_silenced(SCOPE))
        self.store.silence(SCOPE, "leave_failed")
        self.assertTrue(self.open_store().is_silenced(SCOPE))
        self.assertFalse(self.store.is_silenced(OTHER_SCOPE))
        self.assertEqual(self.store.silenced("leave_failed"), [SCOPE])
        self.store.end_silence(SCOPE)
        self.assertFalse(self.store.is_silenced(SCOPE))

    def test_only_left_entries_end_after_a_minute(self) -> None:
        self.store.silence(SCOPE, "left")
        self.store.silence(OTHER_SCOPE, "leave_failed")
        self.wait(seconds=59)
        self.store.end_left()
        self.assertTrue(self.store.is_silenced(SCOPE))
        self.wait(seconds=1)
        self.store.end_left()
        self.assertFalse(self.store.is_silenced(SCOPE))
        self.assertTrue(self.store.is_silenced(OTHER_SCOPE))


class EventTests(StoreTestCase):
    def test_events_hold_time_kind_and_reference_only(self) -> None:
        self.add_job()
        self.store.add_event("deleted", REFERENCE, "chores, rentals")
        self.wait(days=90)
        self.store.add_event("expired", REFERENCE)
        self.assertEqual(self.store.events(), [
            {"at": "2027-03-03T10:15:00Z", "event": "deleted", "reference": REFERENCE, "detail": "chores, rentals"},
            {"at": "2027-06-01T10:15:00Z", "event": "expired", "reference": REFERENCE, "detail": ""},
        ])
        with sqlite3.connect(self.db_path) as conn:
            columns = [row[1] for row in conn.execute("PRAGMA table_info(group_data_events)")]
        self.assertEqual(columns, ["id", "at", "event", "reference", "detail"])

    def test_a_detail_that_could_name_a_chat_is_not_stored(self) -> None:
        for detail in (SCOPE, "dm:+491700000001", "49170@c.us", "WG Sonnenallee", "timeout for group:abc="):
            self.store.add_event("delete_failed", REFERENCE, detail)
        self.assertEqual({event["detail"] for event in self.store.events()}, {"(left out)"})


if __name__ == "__main__":
    unittest.main()
