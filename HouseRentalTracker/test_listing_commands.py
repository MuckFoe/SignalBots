"""Spec 012 task 13: notes, show-file and questions wired into handle_command."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from datetime import date
from unittest import mock

import listing_facts as lf
import llm_extract
from commands import handle_command
from poller import Poller
from scrape_types import ScrapeResult
from scrapers import ScraperRegistry
from storage import Storage

GROUP = "group-a"
SCOPE = f"group:{GROUP}"
ANNA = "+491700000001"


def _text(result) -> str:
    if isinstance(result, list):
        return "\n".join(str(p) for p in result)
    return str(result or "")


class FakeLlm:
    def __init__(self, answer=None):
        self.answer = answer
        self.calls = 0

    def complete(self, messages):
        self.calls += 1
        return self.answer


class ListingCommandTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.storage = Storage(os.path.join(self.tmp.name, "rentals.db"))
        self.registry = ScraperRegistry()
        self.poller = Poller(self.storage, self.registry)
        env = mock.patch.dict(os.environ, {"BOT_REGISTRY": "", "BOT_INSTANCE_ID": "default"})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(llm_extract.set_client, None)
        self.say("english", scope=SCOPE, group=GROUP, first=True)

    def say(self, message, scope=SCOPE, group=GROUP, first=False):
        if first:
            self.storage.set_language(scope, "en")
            self.storage.add_admin(scope, ANNA)
            self.storage.set_bot_id(scope, "rentals")
            return ""
        return _text(handle_command(self.storage, self.registry, self.poller, message, ANNA, scope, group))

    def add(self, label, scope=SCOPE):
        self.storage.add_listing(
            scope, label, f"https://example.com/{label}", "json_ld",
            date(2027, 7, 1), date(2027, 7, 8), 4, ScrapeResult(available=True, total_price=1200.0), None, None,
        )
        return self.storage._find_listing(scope, label)["id"]

    def file(self, lid, scope=SCOPE):
        conn = self.storage._connect()
        try:
            return lf.get_file(conn, scope, lid)
        finally:
            conn.close()

    # FR3
    def test_note_is_stored_with_author_and_confirmed(self):
        self.add("1"), self.add("2")
        lid = self.add("3")
        reply = self.say("Notiz Haus 3: Kamin ist kaputt")
        notes = [f for f in self.file(lid) if f.mark == "note"]
        self.assertEqual(len(notes), 1)
        self.assertEqual(notes[0].note_text, "Kamin ist kaputt")
        self.assertEqual(notes[0].author_member_id, ANNA)
        self.assertEqual(notes[0].recorded_at, date.today().isoformat())
        self.assertIn("Kamin ist kaputt", reply)

    # FR21
    def test_unknown_message_matched_to_command(self):
        self.add("1")
        llm_extract.set_client(FakeLlm(json.dumps({"actions": [{"kind": "command", "command": "overview"}]})))
        reply = self.say("what are we watching at the moment?")
        self.assertEqual(reply, self.say("overview"))
        self.assertTrue(reply)

    def test_history_command_resolves_listing(self):
        self.add("1"), self.add("2")
        llm_extract.set_client(FakeLlm(json.dumps({"actions": [{"kind": "command", "command": "history", "listing_ref": "2"}]})))
        self.assertEqual(self.say("how did the price of house 2 change?"), self.say("history 2"))

    def test_several_commands_in_one_message(self):
        self.add("1"), self.add("2")
        llm_extract.set_client(FakeLlm(json.dumps({"actions": [
            {"kind": "command", "command": "overview"}, {"kind": "command", "command": "history", "listing_ref": "2"}]})))
        reply = self.say("show me everything and the price history of house 2")
        self.assertIn(self.say("overview"), reply)
        self.assertIn(self.say("history 2"), reply)

    def test_one_invalid_command_voids_all(self):
        self.add("1")
        llm_extract.set_client(FakeLlm(json.dumps({"actions": [
            {"kind": "command", "command": "overview"}, {"kind": "command", "command": "remove"}]})))
        self.assertEqual(self.say("list it and wipe it"), "")

    def test_destructive_or_unknown_command_stays_silent(self):
        self.add("1")
        for cmd in ("remove", "poll all", None):
            llm_extract.set_client(FakeLlm(json.dumps({"actions": [{"kind": "command", "command": cmd}]})))
            self.assertEqual(self.say("get rid of everything"), "")

    # FR5
    def test_remove_note(self):
        self.add("1"), self.add("2")
        lid = self.add("3")
        self.say("note for house 3: fireplace is broken")
        reply = self.say("remove the fireplace note for house 3")
        self.assertEqual([f for f in self.file(lid) if f.mark == "note"], [])
        self.assertTrue(reply)
        again = self.say("remove the fireplace note for house 3")
        self.assertNotEqual(again, reply)
        self.assertTrue(again)

    def test_note_for_unknown_listing_asks_which(self):
        self.add("1"), self.add("2")
        reply = self.say("note for house 9: noisy")
        for lid in (1, 2):
            self.assertEqual(self.file(lid), [])
        self.assertTrue(reply)

    # FR6
    def test_show_file(self):
        self.add("1")
        lid = self.add("3")
        self.say("note for house 3: fireplace is broken")
        reply = self.say("what do you know about house 3?")
        self.assertIn("fireplace is broken", reply)

    # FR8
    def test_ambiguous_question_gets_only_which_question(self):
        self.add("1"), self.add("2")
        llm_extract.set_client(FakeLlm(json.dumps({"kind": "question", "listing_ref": None, "note": None})))
        with mock.patch("listing_questions.answer_question") as aq:
            reply = self.say("how many beds?")
        aq.assert_not_called()
        self.assertTrue(reply)

    def test_question_is_answered_in_chat_language(self):
        self.add("1"), self.add("2")
        self.storage.set_language(SCOPE, "de")
        llm_extract.set_client(FakeLlm(json.dumps({"kind": "question", "listing_ref": "Haus 2", "note": None})))
        with mock.patch("listing_questions.answer_question", return_value="Antwort") as aq:
            reply = self.say("how many beds in house 2?")
        self.assertEqual(reply, "Antwort")
        args = aq.call_args[0]
        self.assertEqual(args[1], SCOPE)
        self.assertEqual(args[2]["label"], "2")
        self.assertEqual(args[3], "how many beds in house 2?")
        self.assertEqual(args[4], "de")

    # FR16
    def test_chatter_is_quiet_in_group(self):
        self.add("1")
        llm_extract.set_client(FakeLlm(json.dumps({"kind": "chatter", "listing_ref": None, "note": None})))
        self.assertEqual(self.say("who's bringing snacks?"), "")

    def test_chatter_in_direct_chat_gets_help(self):
        llm_extract.set_client(FakeLlm(None))
        dm = f"dm:{ANNA}"
        self.assertIn("I don't know that command", self.say("bis spaeter", scope=dm, group=None))

    def test_no_listings_stays_quiet(self):
        llm_extract.set_client(FakeLlm(json.dumps({"kind": "question", "listing_ref": None, "note": None})))
        self.assertEqual(self.say("how many beds?"), "")

    def test_existing_commands_run_first_without_llm(self):
        llm = FakeLlm(None)
        llm_extract.set_client(llm)
        self.add("1")
        self.assertIn("1", self.say("list"))
        self.assertEqual(llm.calls, 0)


if __name__ == "__main__":
    unittest.main()
