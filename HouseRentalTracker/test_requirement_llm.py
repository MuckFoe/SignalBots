"""Spec 014 FR22: the local LLM answers a requirement from the kept page text."""
import json
import os
import shutil
import sqlite3
import tempfile
import unittest

import llm_extract
import page_store as ps
import requirement_llm as rl
from requirement_parse import parse_condition
from storage import Storage

A = "chatA"
AT = "2026-12-29T10:00:00"


class FakeLlm:
    def __init__(self, reply):
        self.reply = reply
        self.calls = []

    def complete(self, messages):
        self.calls.append(messages)
        return self.reply


def _verdict(verdict, quote=None):
    return json.dumps({"verdict": verdict, "quote": quote})


def _listing(conn, scope, label="Haus 1"):
    cur = conn.execute(
        "INSERT INTO listings (scope_id, label, url, adapter_id, check_in, check_out) "
        "VALUES (?, ?, 'http://x', 'a', '2027-01-01', '2027-01-08')",
        (scope, label),
    )
    conn.commit()
    return cur.lastrowid


LAKE = parse_condition("lake view", None, "en")
SKI = parse_condition("ski room", "yes", "en")

HOUSE1 = "Schönes Ferienhaus mit Sauna.\nPanoramablick auf den See und Kamin."
HOUSE2 = "Gemütliche Hütte im Wald, 3 Schlafzimmer, Sauna."
HOUSE3 = "Ferienwohnung mit Balkon. Leider kein Skikeller vorhanden."


class RequirementLlmTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "t.db")
        Storage(self.path)
        self.conn = sqlite3.connect(self.path)
        ps.ensure_schema(self.conn)
        rl.ensure_schema(self.conn)
        rl.ensure_schema(self.conn)  # idempotent
        self.addCleanup(llm_extract.set_client, None)

    def tearDown(self):
        self.conn.close()
        shutil.rmtree(self.dir, ignore_errors=True)

    def house(self, text, label="Haus 1"):
        lid = _listing(self.conn, A, label)
        ps.keep(self.conn, A, lid, text, AT)
        return lid

    def ask(self, lid, name, cond, reply, ask_ok=True):
        fake = FakeLlm(reply)
        llm_extract.set_client(fake)
        return rl.answer(self.conn, A, lid, name, cond, ask_ok=ask_ok), fake

    def test_lake_view_met_with_quote(self):
        lid = self.house(HOUSE1)
        got, fake = self.ask(lid, "lake view", LAKE, _verdict("has", "Panoramablick auf den See"))
        self.assertEqual(got, rl.PageAnswer("has", "Panoramablick auf den See"))
        self.assertEqual(len(fake.calls), 1)
        prompt = json.dumps(fake.calls[0], ensure_ascii=False)
        self.assertIn("lake view", prompt)
        self.assertIn("Panoramablick auf den See", prompt)

    def test_nothing_about_a_lake_is_not_stated(self):
        lid = self.house(HOUSE2, "Haus 2")
        got, _ = self.ask(lid, "lake view", LAKE, _verdict("not_stated"))
        self.assertEqual(got, rl.PageAnswer("not_stated", None))

    def test_kein_skikeller_has_not(self):
        lid = self.house(HOUSE3, "Haus 3")
        got, _ = self.ask(lid, "ski room", SKI, _verdict("has_not", "kein Skikeller"))
        self.assertEqual(got, rl.PageAnswer("has_not", "kein Skikeller"))

    def test_quote_matches_despite_case_and_spacing(self):
        lid = self.house(HOUSE1)
        got, _ = self.ask(lid, "lake view", LAKE, _verdict("has", "panoramablick  auf den\nsee"))
        self.assertEqual(got.verdict, "has")

    def test_quote_not_in_text_is_not_stated(self):
        lid = self.house(HOUSE2, "Haus 2")
        got, _ = self.ask(lid, "lake view", LAKE, _verdict("has", "direkt am See"))
        self.assertEqual(got, rl.PageAnswer("not_stated", None))

    def test_verdict_without_quote_is_not_stated(self):
        lid = self.house(HOUSE1)
        got, _ = self.ask(lid, "lake view", LAKE, _verdict("has"))
        self.assertEqual(got, rl.PageAnswer("not_stated", None))

    def test_llm_unreachable_gives_none_for_all_three(self):
        for text, name, cond in ((HOUSE1, "lake view", LAKE), (HOUSE2, "lake view", LAKE),
                                 (HOUSE3, "ski room", SKI)):
            lid = self.house(text, text[:10])
            got, fake = self.ask(lid, name, cond, None)
            self.assertIsNone(got)
            self.assertEqual(len(fake.calls), 1)
        # nothing cached: a later reachable LLM is asked
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM requirement_page_answer").fetchone()[0], 0)

    def test_llm_off_gives_none(self):
        lid = self.house(HOUSE1)
        llm_extract.set_client(None)
        os.environ.pop("RENTAL_LLM_ENABLED", None)
        self.assertIsNone(rl.answer(self.conn, A, lid, "lake view", LAKE, ask_ok=True))

    def test_garbage_reply_gives_none(self):
        lid = self.house(HOUSE1)
        got, _ = self.ask(lid, "lake view", LAKE, "no json here")
        self.assertIsNone(got)
        got, _ = self.ask(lid, "lake view", LAKE, json.dumps({"verdict": "maybe", "quote": "x"}))
        self.assertIsNone(got)

    def test_no_kept_text_gives_none_and_asks_nothing(self):
        lid = _listing(self.conn, A)
        got, fake = self.ask(lid, "lake view", LAKE, _verdict("has", "x"))
        self.assertIsNone(got)
        self.assertEqual(fake.calls, [])

    def test_ask_not_ok_without_fresh_answer_gives_none(self):
        lid = self.house(HOUSE1)
        got, fake = self.ask(lid, "lake view", LAKE, _verdict("has", "Panoramablick auf den See"), ask_ok=False)
        self.assertIsNone(got)
        self.assertEqual(fake.calls, [])

    def test_same_text_asks_nothing_new_text_asks_once(self):
        lid = self.house(HOUSE1)
        self.ask(lid, "lake view", LAKE, _verdict("has", "Panoramablick auf den See"))
        got, fake = self.ask(lid, "lake view", LAKE, _verdict("has_not", "x"))
        self.assertEqual(got, rl.PageAnswer("has", "Panoramablick auf den See"))
        self.assertEqual(len(fake.calls), 0)
        got, fake = self.ask(lid, "lake view", LAKE, _verdict("has", "x"), ask_ok=False)
        self.assertEqual(got.verdict, "has")  # cached answer still served with ask_ok=False
        self.assertEqual(len(fake.calls), 0)

        ps.keep(self.conn, A, lid, "Haus ohne Seeblick, aber mit Sauna.", "2026-12-30T03:00:00")
        got, fake = self.ask(lid, "lake view", LAKE, _verdict("has", "x"), ask_ok=False)
        self.assertIsNone(got)  # stale answer is not served
        got, fake = self.ask(lid, "lake view", LAKE, _verdict("has_not", "ohne Seeblick"))
        self.assertEqual(got, rl.PageAnswer("has_not", "ohne Seeblick"))
        self.assertEqual(len(fake.calls), 1)
        got, fake = self.ask(lid, "lake view", LAKE, _verdict("has", "x"))
        self.assertEqual(len(fake.calls), 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM requirement_page_answer").fetchone()[0], 1)

    def test_question_key_shared_across_trips(self):
        self.assertEqual(rl.question_key("lake view", LAKE),
                         rl.question_key("Lake  View", parse_condition("Lake  View", None, "en")))
        self.assertEqual(rl.question_key("ski room", SKI),
                         rl.question_key("Skikeller", parse_condition("Skikeller", "ja", "de")))
        self.assertNotEqual(rl.question_key("lake view", LAKE), rl.question_key("ski room", SKI))
        # a second trip asking the same thing reuses the answer
        lid = self.house(HOUSE1)
        self.ask(lid, "lake view", LAKE, _verdict("has", "Panoramablick auf den See"))
        got, fake = self.ask(lid, "Lake View", parse_condition("Lake View", None, "en"), _verdict("has_not", "x"))
        self.assertEqual(got.verdict, "has")
        self.assertEqual(fake.calls, [])

    def test_other_scope_sees_nothing(self):
        lid = self.house(HOUSE1)
        self.ask(lid, "lake view", LAKE, _verdict("has", "Panoramablick auf den See"))
        fake = FakeLlm(_verdict("has", "x"))
        llm_extract.set_client(fake)
        self.assertIsNone(rl.answer(self.conn, "chatB", lid, "lake view", LAKE, ask_ok=True))
        self.assertEqual(fake.calls, [])

    def test_rows_go_with_the_listing(self):
        lid = self.house(HOUSE1)
        self.ask(lid, "lake view", LAKE, _verdict("has", "Panoramablick auf den See"))
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.execute("DELETE FROM listings WHERE id = ?", (lid,))
        self.conn.commit()
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM requirement_page_answer").fetchone()[0], 0)

    def test_leftover_row_without_foreign_keys_is_not_served(self):
        lid = self.house(HOUSE1)
        self.ask(lid, "lake view", LAKE, _verdict("has", "Panoramablick auf den See"))
        self.conn.execute("PRAGMA foreign_keys = OFF")
        self.conn.execute("DELETE FROM listing_page WHERE listing_id = ?", (lid,))
        self.conn.commit()
        got, fake = self.ask(lid, "lake view", LAKE, _verdict("has", "x"))
        self.assertIsNone(got)  # no kept text: the leftover answer is ignored
        self.assertEqual(fake.calls, [])


if __name__ == "__main__":
    unittest.main()
