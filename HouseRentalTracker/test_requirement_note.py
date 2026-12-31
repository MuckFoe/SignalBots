"""Spec 014 task 19 (FR10): a group note answers an unknown requirement.

"Haus 2 hat eine Sauna" is stored as a group note under the requirement's fact
key (``amenity:sauna`` = yes), the house is re-decided for its trips and the
changed result line is added to the reply. A note that answers no requirement
replies exactly as before.
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from datetime import date
from unittest import mock

import listing_facts as lf
import listing_questions as lq
import listing_render
import llm_extract
import lookups
import requirement_check as rc
import requirement_render as rr
import requirement_store as rs
import trip_store as ts
from free_text import Intent
from requirement_parse import parse_condition
from storage import Storage

SCOPE = "group:g"
TODAY = date(2026, 12, 29)


class NoLlm:
    def __init__(self):
        self.calls = []

    def complete(self, messages):
        self.calls.append(messages)
        return json.dumps({"verdict": "not_stated", "quote": None})


class NoteAnswersRequirementTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.storage = Storage(os.path.join(self.tmp.name, "r.db"))
        self.llm = NoLlm()
        llm_extract.set_client(self.llm)
        self.addCleanup(llm_extract.set_client, None)
        mock.patch("requests.get", side_effect=AssertionError("network")).start()
        mock.patch("requests.post", side_effect=AssertionError("network")).start()
        mock.patch.object(lookups, "geocode", return_value=None).start()
        mock.patch.object(lookups, "drive", return_value=None).start()
        self.addCleanup(mock.patch.stopall)

    def conn(self):
        c = self.storage._connect()
        self.addCleanup(c.close)
        return c

    def trip(self, name="Skiing"):
        return ts.create_trip(self.conn(), SCOPE, name, date(2027, 2, 1), date(2027, 2, 8))

    def house(self, label, trips, facts=None):
        c = self.conn()
        cur = c.execute(
            "INSERT INTO listings (scope_id, label, url, adapter_id, check_in, check_out, guests) "
            "VALUES (?, ?, ?, 'json_ld', '2027-02-01', '2027-02-08', 4)",
            (SCOPE, label, f"https://x/{label}"))
        lid = cur.lastrowid
        lf.replace_page_facts(c, SCOPE, lid, [lf.PageFact(k, v) for k, v in (facts or {}).items()], TODAY)
        c.commit()
        if trips:
            ts.add_to_trips(c, SCOPE, lid, [t.id for t in trips])
        return c.execute("SELECT * FROM listings WHERE id = ?", (lid,)).fetchone()

    def need(self, trip, name, condition=None, lang="en"):
        return rs.put(self.conn(), SCOPE, trip.id, name, parse_condition(name, condition, lang))[0]

    def note(self, text, ref, kind="add_note", lang="de"):
        intent = Intent(kind=kind, listing_ref=ref, note=text)
        return lq.handle_free_text(self.storage, SCOPE, "+49111", text, lang, TODAY, intent=intent)

    def notes(self, row):
        return {f.fact_key: f for f in lf.get_file(self.conn(), SCOPE, row["id"]) if f.mark == "note"}

    def status(self, trip, row, req):
        c = self.conn()
        out = rc.check_house(self.storage, c, SCOPE, ts._get(c, SCOPE, trip.id), row, lookups_ok=False)
        return next(res for r, res in out if r.id == req.id)

    # FR10 acceptance -----------------------------------------------------------

    def test_fr10_note_answers_unknown_sauna(self):
        t = self.trip()
        sauna = self.need(t, "sauna")
        self.house("Haus 1", [t], {"amenity:sauna": "yes"})
        h2 = self.house("Haus 2", [t])
        self.assertEqual(self.status(t, h2, sauna).status, rc.UNKNOWN)

        reply = self.note("Haus 2 hat eine Sauna", "Haus 2")

        note = self.notes(h2)["amenity:sauna"]
        self.assertEqual(note.value, "yes")
        self.assertEqual(note.note_text, "Haus 2 hat eine Sauna")
        self.assertTrue(reply.startswith(listing_render.note_saved_text(
            "amenity:sauna", "Haus 2 hat eine Sauna", "de")))
        met = self.status(t, h2, sauna)
        self.assertIn(rr.result_line(sauna, met, "de"), reply)
        self.assertIn("Skiing", reply)
        # From then on: a later check stays met, and the stored result says met.
        self.assertEqual(met.status, rc.MET)
        self.assertEqual(met.source, "note")
        self.assertEqual(rs.get_results(self.conn(), SCOPE, t.id, h2["id"])[f"req:{sauna.id}"][0], rc.MET)
        self.assertEqual(self.status(t, h2, sauna).status, rc.MET)

    def test_negative_note_stores_no(self):
        t = self.trip()
        pets = self.need(t, "pets allowed")
        h = self.house("Haus 1", [t])
        reply = self.note("Haustiere sind verboten", "Haus 1")
        self.assertEqual(self.notes(h)["rule:pets"].value, "no")
        self.assertEqual(self.status(t, h, pets).status, rc.NOT_MET)
        self.assertIn("✗", reply)

    def test_free_text_requirement_note(self):
        t = self.trip()
        lake = self.need(t, "lake view")
        self.assertEqual(lake.cond.kind, "text")
        h = self.house("Haus 1", [t])
        self.note("Haus 1 has a lake view", "Haus 1", lang="en")
        self.assertEqual(self.notes(h)[rc.text_note_key(lake.cond)].value, "yes")
        self.assertEqual(self.status(t, h, lake).status, rc.MET)

    def test_requirement_of_every_trip_of_the_house(self):
        a, b = self.trip("Skiing"), self.trip("Summer")
        self.need(a, "sauna")
        self.need(b, "sauna: yes")
        h = self.house("Haus 1", [a, b])
        reply = self.note("Haus 1 hat eine Sauna", "Haus 1")
        self.assertIn("Skiing", reply)
        self.assertIn("Summer", reply)
        self.assertIn("amenity:sauna", self.notes(h))

    def test_no_llm_call_and_no_lookup(self):
        t = self.trip()
        self.need(t, "sauna")
        self.house("Haus 1", [t])
        self.note("Haus 1 hat eine Sauna", "Haus 1")
        self.assertEqual(self.llm.calls, [])

    def test_combined_counts_are_separate_facts_and_decide(self):
        t = self.trip()
        beds = self.need(t, "bedrooms", "at least 5")
        h = self.house("Haus 1", [t], {"bedrooms": "4"})
        self.assertEqual(self.status(t, h, beds).status, rc.NOT_MET)
        reply = self.note("Haus 1 hat 5 Schlafzimmer, 2 Badezimmer und 3 Toiletten", "Haus 1")
        notes = self.notes(h)
        self.assertEqual({k: n.value for k, n in notes.items()},
                         {"bedrooms": "5", "bathrooms": "2", "note:toiletten": "3 Toiletten"})
        self.assertEqual(self.status(t, h, beds).status, rc.MET)
        self.assertIn("✓", reply)
        self.note("Haus 1 hat 5 Schlafzimmer und 4 Toiletten", "Haus 1")  # a new count replaces the old
        self.assertEqual(self.notes(h)["note:toiletten"].value, "4 Toiletten")

    def test_counts_that_belong_together_stay_one_note(self):
        for text in ("5 Schlafzimmer, davon 2 mit Balkon", "nur 3 Schlafzimmer, nicht 4", "Sauna und Pool",
                     "2 Hunde und 3 Katzen erlaubt"):
            self.assertEqual(lq._count_parts(text), [text])

    def test_llm_reads_a_note_for_a_free_text_count(self):
        import requirement_llm
        t = self.trip()
        need = self.need(t, "toilets", "at least 2")
        h = self.house("Haus 1", [t])
        asked = []

        def fake(text, name, cond, source="Page text"):
            asked.append((source, text))
            return requirement_llm.PageAnswer("has", "3 Toiletten")

        real, requirement_llm._ask = requirement_llm._ask, fake
        self.addCleanup(setattr, requirement_llm, "_ask", real)
        reply = self.note("Haus 1 hat 5 Schlafzimmer und 3 Toiletten", "Haus 1")
        self.assertIn("✓", reply)
        res = self.status(t, h, need)
        self.assertEqual((res.status, res.source, res.value), (rc.MET, "note", "3 Toiletten"))
        self.assertEqual(asked, [("Notes", "3 Toiletten")])  # asked once, then kept

    def test_a_word_in_a_note_does_not_decide_a_count(self):
        t = self.trip()
        need = self.need(t, "toilets", "at least 2")
        h = self.house("Haus 1", [t])
        self.note("only 1 toilets", "Haus 1", lang="en")
        self.assertNotIn(rc.text_note_key(need.cond), self.notes(h))

    # Unchanged behaviour -------------------------------------------------------

    def test_unrelated_note_replies_as_before(self):
        t = self.trip()
        self.need(t, "sauna")
        h = self.house("Haus 1", [t])
        reply = self.note("Der Schlüssel liegt beim Nachbarn", "Haus 1")
        key = lq._note_key("Der Schlüssel liegt beim Nachbarn")
        self.assertEqual(reply, listing_render.note_saved_text(key, "Der Schlüssel liegt beim Nachbarn", "de"))
        self.assertEqual(self.notes(h)[key].value, "Der Schlüssel liegt beim Nachbarn")

    def test_house_without_trip_requirements_replies_as_before(self):
        t = self.trip()
        h = self.house("Haus 1", [t])
        reply = self.note("Haus 1 hat eine Sauna", "Haus 1")
        key = lq._note_key("Haus 1 hat eine Sauna")
        self.assertTrue(key.startswith("note:"))
        self.assertEqual(reply, listing_render.note_saved_text(key, "Haus 1 hat eine Sauna", "de"))
        self.assertIn(key, self.notes(h))

    def test_already_met_requirement_adds_no_line(self):
        t = self.trip()
        self.need(t, "sauna")
        h = self.house("Haus 1", [t], {"amenity:sauna": "yes"})
        rc.check_house(self.storage, self.conn(), SCOPE, t, h, lookups_ok=False)
        reply = self.note("Haus 1 hat eine Sauna", "Haus 1")
        self.assertEqual(reply, listing_render.note_saved_text("amenity:sauna", "Haus 1 hat eine Sauna", "de"))

    def test_two_requirements_in_one_note_fall_back(self):
        t = self.trip()
        self.need(t, "sauna")
        self.need(t, "pool")
        h = self.house("Haus 1", [t])
        self.note("Haus 1 hat eine Sauna und einen Pool", "Haus 1")
        self.assertFalse({"amenity:sauna", "amenity:pool"} & set(self.notes(h)))

    def test_negation_belongs_to_subject(self):
        sauna = rs.Requirement(1, 1, "sauna", parse_condition("sauna", None, "en"))
        pool = rs.Requirement(2, 1, "pool", parse_condition("pool", None, "en"))
        pets = rs.Requirement(3, 1, "pets allowed", parse_condition("pets allowed", None, "en"))
        cases = [
            ("Haus 2 hat keine Sauna", sauna, ("amenity:sauna", "no")),
            ("no sauna", sauna, ("amenity:sauna", "no")),
            ("kein eigener Pool", pool, ("amenity:pool", "no")),
            ("Haustiere verboten", pets, ("rule:pets", "no")),
            ("Haustiere sind verboten", pets, ("rule:pets", "no")),
            ("Haustiere nicht erlaubt", pets, ("rule:pets", "no")),
            ("pets not allowed", pets, ("rule:pets", "no")),
            ("Pool: nein", pool, ("amenity:pool", "no")),
            ("Haus 2 hat eine Sauna", sauna, ("amenity:sauna", "yes")),
            ("kein Problem, hat Sauna", sauna, ("amenity:sauna", "yes")),
            ("Pool vorhanden, kein Garten", pool, ("amenity:pool", "yes")),
            ("pets allowed", pets, ("rule:pets", "yes")),
        ]
        for note, req, want in cases:
            with self.subTest(note=note):
                self.assertEqual(lq._requirement_answer(note, [req]), want)

    def test_unclear_negation_falls_back(self):
        sauna = rs.Requirement(1, 1, "sauna", parse_condition("sauna", None, "en"))
        for note in ("Die Sauna gibt es nicht", "Sauna? Leider nein, die ist kaputt nicht"):
            with self.subTest(note=note):
                self.assertIsNone(lq._requirement_answer(note, [sauna]))
                self.assertTrue(lq._note_key(note, [sauna]).startswith("note:"))

    def test_unclear_negation_stores_note_as_before(self):
        t = self.trip()
        self.need(t, "sauna")
        h = self.house("Haus 1", [t])
        reply = self.note("Die Sauna gibt es nicht", "Haus 1")
        key = lq._note_key("Die Sauna gibt es nicht")
        self.assertEqual(reply, listing_render.note_saved_text(key, "Die Sauna gibt es nicht", "de"))
        self.assertNotIn("amenity:sauna", self.notes(h))

    def test_kein_problem_note_is_met(self):
        t = self.trip()
        sauna = self.need(t, "sauna")
        h = self.house("Haus 1", [t])
        self.note("kein Problem, hat Sauna", "Haus 1")
        self.assertEqual(self.notes(h)["amenity:sauna"].value, "yes")
        self.assertEqual(self.status(t, h, sauna).status, rc.MET)

    def test_note_key_helper(self):
        sauna = rs.Requirement(1, 1, "sauna", parse_condition("sauna", None, "en"))
        self.assertEqual(lq._note_key("Haus 2 hat eine Sauna", [sauna.name]), "amenity:sauna")
        self.assertEqual(lq._note_key("Haus 2 hat eine Sauna", []), lq._note_key("Haus 2 hat eine Sauna"))


if __name__ == "__main__":
    unittest.main()
