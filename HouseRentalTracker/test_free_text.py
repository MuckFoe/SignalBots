from __future__ import annotations

import json
import unittest

import llm_extract
import free_text
from free_text import Intent, classify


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


if __name__ == "__main__":
    unittest.main()
