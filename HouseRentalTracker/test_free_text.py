from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from unittest import mock

import llm_extract
import free_text
import trip_store
from commands import handle_command
from free_text import Intent, classify, classify_plan
from poller import Poller
from scrapers import ScraperRegistry
from storage import Storage


class FakeLlm:
    def __init__(self, answer):
        self.answer = answer
        self.calls = 0

    def complete(self, messages):
        self.calls += 1
        return self.answer


class ClassifyTests(unittest.TestCase):
    def tearDown(self):
        llm_extract.set_client(None)

    def fake(self, answer):
        llm = FakeLlm(answer)
        llm_extract.set_client(llm)
        return llm

    def test_explicit_note_de_without_llm(self):
        llm = self.fake(None)
        i = classify("Notiz Haus 3: Kamin ist kaputt", "de")
        self.assertEqual(i, Intent("add_note", "Haus 3", "Kamin ist kaputt", explicit=True))
        self.assertEqual(llm.calls, 0)

    def test_explicit_note_en(self):
        llm = self.fake(None)
        i = classify("note for house 3: fireplace broken", "en")
        self.assertEqual((i.kind, i.listing_ref, i.note), ("add_note", "house 3", "fireplace broken"))
        self.assertEqual(llm.calls, 0)

    def test_remove_note_explicit(self):
        llm = self.fake(None)
        i = classify("remove the fireplace note for house 3", "en")
        self.assertEqual((i.kind, i.listing_ref, i.note), ("remove_note", "house 3", "fireplace"))
        self.assertEqual(llm.calls, 0)

    def test_show_file_explicit(self):
        llm = self.fake(None)
        for text, ref in (("was weißt du über Haus 3?", "Haus 3"), ("what do you know about house 3", "house 3")):
            i = classify(text, "de")
            self.assertEqual((i.kind, i.listing_ref), ("show_file", ref))
        self.assertEqual(llm.calls, 0)

    def test_question_from_llm(self):
        self.fake(json.dumps({"kind": "question", "listing_ref": "Haus 3", "note": None}))
        i = classify("für wie viele Personen ist Haus 3?", "de")
        self.assertEqual((i.kind, i.listing_ref), ("question", "Haus 3"))

    def test_chatter_cases(self):
        self.fake(json.dumps({"kind": "chatter", "listing_ref": None, "note": None}))
        self.assertEqual(classify("who's bringing snacks?", "en").kind, "chatter")
        self.fake("not json")
        self.assertEqual(classify("who's bringing snacks?", "en").kind, "chatter")
        self.fake(json.dumps({"kind": "dance", "listing_ref": None}))
        self.assertEqual(classify("hello", "en").kind, "chatter")
        self.fake(None)
        self.assertEqual(classify("hello", "en").kind, "chatter")
        llm_extract.set_client(None)
        self.assertEqual(classify("hello", "en").kind, "chatter")

    def test_kinds_table_extensible(self):
        self.assertIn("question", free_text.KINDS)
        free_text.KINDS["trip_x"] = "x"
        try:
            self.fake(json.dumps({"kind": "trip_x"}))
            self.assertEqual(classify("hi", "en").kind, "trip_x")
        finally:
            del free_text.KINDS["trip_x"]

    # spec 016 FR4
    def test_delete_group_alone_is_kept_and_ignored_beside_other_actions(self):
        self.fake(plan({"kind": "delete_group"}))
        self.assertEqual([i.kind for i in classify_plan("delete everything", "en")], ["delete_group"])
        self.fake(plan({"kind": "delete_group"}, {"kind": "remove_listing", "listing_ref": "Chalet"}))
        self.assertEqual([i.kind for i in classify_plan("x", "en")], ["remove_listing"])
        self.fake(plan({"kind": "command", "command": "overview"}, {"kind": "delete_group"}))
        self.assertEqual([i.kind for i in classify_plan("x", "en")], ["command"])

    def test_delete_group_is_no_correction_of_a_pending_plan(self):
        self.fake(plan({"kind": "delete_group"}))
        context = free_text.Context(previous_plan="1. delete trip")
        self.assertEqual(classify_plan("delete everything", "en", context), [])


def plan(*actions) -> str:
    return json.dumps({"actions": list(actions)})


class DeleteGroupCommandTest(unittest.TestCase):
    """Spec 016 FR4: the bot only passes the request on; the router asks and deletes."""

    ANNA = "+491700000001"
    GROUP = "g1"
    SCOPE = "group:g1"
    ACTION = {"action": "delete_group"}

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = os.path.join(tmp.name, "r.db")
        env = mock.patch.dict(os.environ, {"BOT_REGISTRY": "", "BOT_INSTANCE_ID": "default"})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(llm_extract.set_client, None)
        self.storage = Storage(self.path)
        self.registry = ScraperRegistry()
        self.poller = Poller(self.storage, self.registry)
        self.storage.set_language(self.SCOPE, "en")
        self.storage.add_admin(self.SCOPE, self.ANNA)
        self.storage.set_bot_id(self.SCOPE, "default")
        with closing(sqlite3.connect(self.path)) as conn:
            conn.row_factory = sqlite3.Row
            trip_store.ensure_schema(conn)
            for scope in (self.SCOPE, f"dm:{self.ANNA}"):
                trip_store.create_trip(conn, scope, "Skiing")
            conn.commit()

    def say(self, text, *actions, group=True):
        llm_extract.set_client(FakeLlm(plan(*actions)))
        scope, group_id = (self.SCOPE, self.GROUP) if group else (f"dm:{self.ANNA}", None)
        return handle_command(self.storage, self.registry, self.poller, text, self.ANNA, scope, group_id)

    def rows(self):
        with closing(sqlite3.connect(self.path)) as conn:
            return [line for line in conn.iterdump() if line.startswith("INSERT")]

    def test_only_the_action_is_returned_and_nothing_changes(self):
        before = self.rows()
        for text in ("we don't need you any more, delete everything", "wir brauchen dich nicht mehr, lösch alles",
                     "admin please delete everything"):
            for group in (True, False):
                self.assertEqual(self.say(text, {"kind": "delete_group"}, group=group), self.ACTION, text)
        self.assertEqual(self.rows(), before)

    def test_ignored_inside_a_longer_plan(self):
        reply = self.say("which trips are there? and delete everything", {"kind": "trip_show"}, {"kind": "delete_group"})
        self.assertIn("Skiing", str(reply))
        self.assertNotIn("delete_group", str(reply))

    def test_trip_delete_still_asks_about_the_trip(self):
        reply = self.say("the skiing holiday can go", {"kind": "trip_delete", "trip": "Skiing"})
        self.assertIsInstance(reply, str)
        self.assertIn("Skiing", reply)

    def test_remove_listing_is_still_remove_listing(self):
        llm_extract.set_client(FakeLlm(plan({"kind": "remove_listing", "listing_ref": "Chalet"})))
        self.assertEqual([(i.kind, i.listing_ref) for i in classify_plan("Schmeiß das Chalet raus", "de")],
                         [("remove_listing", "Chalet")])

    def test_while_a_plan_waits_for_yes(self):
        self.say("delete skiing and make a summer trip", {"kind": "trip_delete", "trip": "Skiing"},
                 {"kind": "trip_new", "trip": "Summer"})
        before = self.rows()
        self.assertIn("pending_plan", "".join(before))
        self.assertEqual(self.say("just delete everything and go", {"kind": "delete_group"}), self.ACTION)
        self.assertEqual(self.rows(), before)

    def test_admin_help_names_the_exact_command(self):
        self.assertIn("admin delete group", self.say("admin help"))
        self.storage.set_language(self.SCOPE, "de")
        self.assertIn("admin gruppe löschen", self.say("admin hilfe"))


if __name__ == "__main__":
    unittest.main()
