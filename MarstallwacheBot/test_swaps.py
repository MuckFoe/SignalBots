"""swaps.py: drafting, requesting, answering and expiring swaps (FR25–FR29, FR13, FR14)."""
from __future__ import annotations

import json
import os
import unittest
from datetime import date, datetime
from zoneinfo import ZoneInfo

import reminders
import swaps
from intents import Intent
from sheets import SheetAuthError, SheetError
from testing_fakes import FakeSheet
from plan_parse import Shift
from storage import Storage

TZ = ZoneInfo("Europe/Berlin")
SAT = date(2027, 7, 10)
SUN = date(2027, 7, 11)
NOW = datetime(2027, 7, 1, 12, 0, tzinfo=TZ)


def shift(sid, chore, day, start, end, names, position=0):
    return Shift(sid, chore, datetime(2027, 7, day, start, tzinfo=TZ),
                 datetime(2027, 7, day, end, tzinfo=TZ), "Plan", position,
                 tuple((n, f"'Plan'!C{position + 2}") for n in names))


SHIFTS = [
    shift("ben_tor_sat", "Tor", 10, 14, 16, ["Ben"], 0),
    shift("ben_bar_sat", "Bar", 10, 18, 20, ["Ben"], 1),
    shift("ben_tor_sun", "Tor", 11, 14, 16, ["Ben"], 2),
    shift("clara_schranke_sun", "Schranke", 11, 10, 12, ["Clara"], 3),
    shift("clara_kasse_sun_a", "Kasse", 11, 12, 13, ["Clara"], 4),
    shift("clara_kasse_sun_b", "Kasse", 11, 17, 18, ["Clara"], 5),
    shift("opa_tor_sun", "Tor", 11, 8, 10, ["Opa"], 6),
    shift("ben_old", "Tor", 1, 8, 9, ["Ben"], 7),       # already over
]


class SwapTestBase(unittest.TestCase):
    def setUp(self):
        self.db = Storage(":memory:")
        self.db.replace_shifts(SHIFTS)
        self.chat("dm:ben", "Ben")
        self.chat("dm:clara", "Clara")

    def tearDown(self):
        self.db.close()

    def chat(self, chat_id, name=None, language="de"):
        self.db.create_chat(chat_id, chat_id[3:], NOW)
        self.db.accept_chat(chat_id)
        self.db.set_language(chat_id, language)
        if name:
            self.db.claim_name(chat_id, name)
            self.db.add_follow(chat_id, name)

    def outbox(self):
        rows = self.db._conn.execute("SELECT target, text FROM outbox ORDER BY id").fetchall()
        return [(r[0], r[1]) for r in rows]

    def swap_count(self):
        return self.db._conn.execute("SELECT COUNT(*) FROM swaps").fetchone()[0]


class DraftTest(SwapTestBase):
    def test_fr25_handover_statement_without_counter_shift(self):
        # "ich will Tor am Samstag mit Clara tauschen"
        r = swaps.draft(self.db, "dm:ben", Intent("swap", day=SAT, chore="Tor", person="Clara"), NOW)
        self.assertEqual(r.kind, "statement")
        self.assertEqual(r.draft, {"from_name": "Ben", "from_shift": "ben_tor_sat",
                                   "to_name": "Clara", "to_shift": None})
        self.assertEqual(r.text, "Du gibst Sa 14:00–16:00 Tor an Clara ab.\n"
                                 "Soll ich Clara fragen? (ja/nein)")
        self.assertEqual(self.swap_count(), 0)
        self.assertEqual(self.outbox(), [])

    def test_fr25_swap_statement_with_counter_shift(self):
        # "… gegen ihre Schranke am Sonntag"
        r = swaps.draft(self.db, "dm:ben", Intent("swap", day=SAT, chore="tor", person="clara",
                                                  other_chore="Schranke", other_day=SUN), NOW)
        self.assertEqual(r.kind, "statement")
        self.assertEqual(r.draft["to_shift"], "clara_schranke_sun")
        self.assertEqual(r.text, "Du gibst Sa 14:00–16:00 Tor an Clara.\n"
                                 "Clara gibt dir So 10:00–12:00 Schranke.\n"
                                 "Soll ich Clara fragen? (ja/nein)")

    def test_fr25_counter_shift_she_does_not_have(self):
        r = swaps.draft(self.db, "dm:ben", Intent("swap", day=SAT, chore="Tor", person="Clara",
                                                  other_chore="Bar"), NOW)
        self.assertEqual(r.kind, "refused")
        self.assertIsNone(r.draft)
        self.assertEqual(r.text, "So eine Schicht hat Clara nicht. Ich habe nichts geändert.")
        self.assertEqual(self.swap_count(), 0)

    def test_english_statement(self):
        self.db.set_language("dm:ben", "en")
        r = swaps.draft(self.db, "dm:ben", Intent("swap", day=SAT, chore="Tor", person="Clara"), NOW)
        self.assertEqual(r.text, "You hand Sat 14:00–16:00 Tor over to Clara.\n"
                                 "Shall I ask Clara? (yes/no)")

    def test_several_own_shifts_numbered_then_chosen(self):
        r = swaps.draft(self.db, "dm:ben", Intent("swap", chore="Tor", person="Clara"), NOW)
        self.assertEqual(r.kind, "choose_own")
        self.assertIsNone(r.draft)
        self.assertEqual(r.text, "Welche deiner Schichten meinst du?\n"
                                 "1. Sa 14:00–16:00 Tor\n2. So 14:00–16:00 Tor\n"
                                 "Antworte mit der Nummer.")
        json.dumps(r.state)                       # storable as a dialogue payload
        r2 = swaps.choose(self.db, "dm:ben", r.state, 2, NOW)
        self.assertEqual(r2.kind, "statement")
        self.assertEqual(r2.draft["from_shift"], "ben_tor_sun")

    def test_past_shifts_are_not_offered(self):
        r = swaps.draft(self.db, "dm:ben", Intent("swap", day=date(2027, 7, 1), person="Clara"),
                        datetime(2027, 7, 1, 8, 30, tzinfo=TZ))
        self.assertEqual(r.kind, "refused")
        self.assertEqual(r.text, "So eine Schicht hast du nicht. Ich habe nichts geändert.")

    def test_no_own_shift(self):
        r = swaps.draft(self.db, "dm:ben", Intent("swap", chore="Schranke", person="Clara"), NOW)
        self.assertEqual(r.kind, "refused")
        self.assertEqual(r.text, "So eine Schicht hast du nicht. Ich habe nichts geändert.")

    def test_several_counter_shifts_numbered_then_chosen(self):
        r = swaps.draft(self.db, "dm:ben", Intent("swap", day=SAT, chore="Tor", person="Clara",
                                                  other_chore="Kasse"), NOW)
        self.assertEqual(r.kind, "choose_other")
        self.assertEqual(r.text, "Welche Schicht von Clara meinst du?\n"
                                 "1. So 12:00–13:00 Kasse\n2. So 17:00–18:00 Kasse\n"
                                 "Antworte mit der Nummer.")
        r2 = swaps.choose(self.db, "dm:ben", json.loads(json.dumps(r.state)), 1, NOW)
        self.assertEqual(r2.draft["to_shift"], "clara_kasse_sun_a")

    def test_invalid_number_keeps_the_choice(self):
        r = swaps.draft(self.db, "dm:ben", Intent("swap", chore="Tor", person="Clara"), NOW)
        r2 = swaps.choose(self.db, "dm:ben", r.state, 5, NOW)
        self.assertEqual(r2.kind, "choose_own")
        self.assertEqual(r2.text, "Bitte antworte mit einer Zahl von 1 bis 2.")
        self.assertEqual(r2.state, r.state)

    def test_unknown_person(self):
        r = swaps.draft(self.db, "dm:ben", Intent("swap", day=SAT, chore="Tor", person="Zorro"), NOW)
        self.assertEqual(r.kind, "refused")
        self.assertIsNone(r.draft)

    def test_ambiguous_person_numbered(self):
        self.db.replace_shifts(SHIFTS + [shift("ma", "Bar", 11, 8, 9, ["Maxi A"], 8),
                                         shift("mb", "Bar", 11, 9, 10, ["Maxi B"], 9)])
        r = swaps.draft(self.db, "dm:ben", Intent("swap", day=SAT, chore="Tor", person="maxi"), NOW)
        self.assertEqual(r.kind, "choose_person")
        self.assertEqual(r.text, "Wen meinst du?\n1. Maxi A\n2. Maxi B\nAntworte mit der Nummer.")
        r2 = swaps.choose(self.db, "dm:ben", r.state, 1, NOW)
        self.assertEqual(r2.kind, "statement")
        self.assertEqual(r2.draft["to_name"], r.state["choices"][0])

    def test_chat_without_name(self):
        self.chat("dm:anna")
        r = swaps.draft(self.db, "dm:anna", Intent("swap", day=SAT, chore="Tor", person="Clara"), NOW)
        self.assertEqual(r.kind, "refused")

    # B1: never put a name twice on one shift
    def with_shift(self, sid, names):
        rows = [shift(x.id, x.chore, x.start.day, x.start.hour, x.end.hour,
                      names if x.id == sid else [n for n, _ in x.names], x.position)
                for x in SHIFTS]
        self.db.replace_shifts(rows)

    def test_b1_handover_to_someone_already_on_the_shift_is_refused(self):
        self.with_shift("ben_tor_sat", ["Ben", "Clara"])
        r = swaps.draft(self.db, "dm:ben", Intent("swap", day=SAT, chore="Tor", person="Clara"), NOW)
        self.assertEqual(r.kind, "refused")
        self.assertEqual(r.text, "Clara ist für diese Schicht schon eingeteilt. "
                                 "Ich habe nichts geändert.")

    def test_b1_counter_shift_already_holding_me_is_not_offered(self):
        self.with_shift("clara_kasse_sun_a", ["Clara", "Ben"])
        r = swaps.draft(self.db, "dm:ben", Intent("swap", day=SAT, chore="Tor", person="Clara",
                                                  other_chore="Kasse"), NOW)
        self.assertEqual(r.kind, "statement")
        self.assertEqual(r.draft["to_shift"], "clara_kasse_sun_b")

    def test_b1_only_counter_shift_already_holds_me(self):
        self.with_shift("clara_schranke_sun", ["Clara", "Ben"])
        r = swaps.draft(self.db, "dm:ben", Intent("swap", day=SAT, chore="Tor", person="Clara",
                                                  other_chore="Schranke"), NOW)
        self.assertEqual(r.kind, "refused")
        self.assertEqual(r.text, "Du bist für diese Schicht von Clara schon eingeteilt. "
                                 "Ich habe nichts geändert.")

    def test_b1_english(self):
        self.db.set_language("dm:ben", "en")
        self.with_shift("ben_tor_sat", ["Ben", "Clara"])
        r = swaps.draft(self.db, "dm:ben", Intent("swap", day=SAT, chore="Tor", person="Clara"), NOW)
        self.assertEqual(r.text, "Clara is already on this shift. I haven't changed anything.")



class RequestTest(SwapTestBase):
    def test_fr26_every_follower_of_clara_gets_a_yes_no_request(self):
        self.chat("dm:dora")
        self.db.add_follow("dm:dora", "Clara")
        self.db.set_language("dm:dora", "en")
        r = swaps.draft(self.db, "dm:ben", Intent("swap", day=SAT, chore="Tor", person="Clara",
                                                  other_chore="Schranke"), NOW)
        swap_id = swaps.request(self.db, "dm:ben", r.draft, NOW)

        row = self.db.get_swap(swap_id)
        self.assertEqual(row["status"], "pending")
        self.assertEqual((row["requester_chat"], row["from_name"], row["from_shift"],
                          row["to_name"], row["to_shift"]),
                         ("dm:ben", "Ben", "ben_tor_sat", "Clara", "clara_schranke_sun"))
        self.assertEqual(row["deadline"], datetime(2027, 7, 10, 14, tzinfo=TZ))
        self.assertEqual(row["snapshot"], {
            "from": {"chore": "Tor", "start": "2027-07-10T14:00:00+02:00",
                     "end": "2027-07-10T16:00:00+02:00", "cell": "'Plan'!C2"},
            "to": {"chore": "Schranke", "start": "2027-07-11T10:00:00+02:00",
                   "end": "2027-07-11T12:00:00+02:00", "cell": "'Plan'!C5"},
        })
        self.assertEqual(self.outbox(), [
            ("clara", "Ben möchte mit dir tauschen:\nDu bekommst Sa 14:00–16:00 Tor.\n"
                      "Du gibst So 10:00–12:00 Schranke ab.\nEinverstanden? (ja/nein)"),
            ("dora", "Ben would like to swap with Clara:\nClara gets Sat 14:00–16:00 Tor.\n"
                     "Clara gives up Sun 10:00–12:00 Schranke.\nDo you agree? (yes/no)"),
        ])

    def test_deadline_is_the_earlier_start(self):
        r = swaps.draft(self.db, "dm:ben", Intent("swap", day=SUN, chore="Tor", person="Clara",
                                                  other_chore="Schranke"), NOW)
        swap_id = swaps.request(self.db, "dm:ben", r.draft, NOW)
        self.assertEqual(self.db.get_swap(swap_id)["deadline"], datetime(2027, 7, 11, 10, tzinfo=TZ))

    def test_handover_request(self):
        r = swaps.draft(self.db, "dm:ben", Intent("swap", day=SAT, chore="Tor", person="Clara"), NOW)
        swap_id = swaps.request(self.db, "dm:ben", r.draft, NOW)
        row = self.db.get_swap(swap_id)
        self.assertIsNone(row["to_shift"])
        self.assertIsNone(row["snapshot"]["to"])
        self.assertEqual(row["deadline"], datetime(2027, 7, 10, 14, tzinfo=TZ))
        self.assertEqual(self.outbox(), [
            ("clara", "Ben möchte dir eine Schicht abgeben: Sa 14:00–16:00 Tor\n"
                      "Übernimmst du sie? (ja/nein)")])

    def test_fr14_unclaimed_name_followers_get_the_request(self):
        self.chat("dm:anna", "Anna")
        self.db.add_follow("dm:anna", "Opa")
        r = swaps.draft(self.db, "dm:ben", Intent("swap", day=SAT, chore="Tor", person="Opa"), NOW)
        swaps.request(self.db, "dm:ben", r.draft, NOW)
        self.assertEqual(self.outbox(), [
            ("anna", "Ben möchte Opa eine Schicht abgeben: Sa 14:00–16:00 Tor\n"
                     "Übernimmt Opa sie? (ja/nein)")])

    def test_shift_gone_since_draft(self):
        r = swaps.draft(self.db, "dm:ben", Intent("swap", day=SAT, chore="Tor", person="Clara"), NOW)
        self.db.replace_shifts([s for s in SHIFTS if s.id != "ben_tor_sat"])
        with self.assertRaises(swaps.SwapGone):
            swaps.request(self.db, "dm:ben", r.draft, NOW)
        self.assertEqual(self.swap_count(), 0)
        self.assertEqual(self.outbox(), [])

    def test_requester_household_following_the_other_name_gets_no_request(self):
        self.db.add_follow("dm:ben", "Clara")         # Ben's chat also follows Clara
        r = swaps.draft(self.db, "dm:ben", Intent("swap", day=SAT, chore="Tor", person="Clara"), NOW)
        swaps.request(self.db, "dm:ben", r.draft, NOW)
        self.assertEqual([target for target, _ in self.outbox()], ["clara"])


PLAN_TABS = {"Plan": [
    ["Schicht", "Zeit", "Name"],
    ["Tor", "Sa 14-16", "Ben / Dora"],     # C2 ben_tor_sat
    ["Bar", "Sa 18-20", "Ben"],            # C3
    ["Tor", "So 14-16", "Ben"],            # C4
    ["Schranke", "So 10-12", "Clara"],     # C5 clara_schranke_sun
    ["Kasse", "So 12-13", "Clara"],        # C6
    ["Kasse", "So 17-18", "Clara"],        # C7
    ["Tor", "So 8-10", "Opa"],             # C8 opa_tor_sun
    ["Tor", "1.7. 8-9", "Ben"],            # C9
]}
LATER = datetime(2027, 7, 2, 9, 0, tzinfo=TZ)


class AnswerTest(SwapTestBase):
    def setUp(self):
        super().setUp()
        self.sheet = FakeSheet(PLAN_TABS)
        self.chat("dm:dora", language="en")
        self.db.add_follow("dm:dora", "Clara")
        self.chat("dm:eva")
        self.db.add_follow("dm:eva", "Ben")

    def ask(self, person="Clara", other_chore="Schranke"):
        r = swaps.draft(self.db, "dm:ben", Intent("swap", day=SAT, chore="Tor", person=person,
                                                  other_chore=other_chore), NOW)
        swap_id = swaps.request(self.db, "dm:ben", r.draft, NOW)
        self.db._conn.execute("DELETE FROM outbox")
        self.db._conn.commit()
        return swap_id

    def names_on(self, shift_id):
        return [n for n, _ in self.db.shift_by_id(shift_id).names]

    def sent(self):
        return dict(self.outbox())

    # FR27
    def test_fr27_accept_swap_writes_both_cells_once_and_tells_everyone(self):
        swap_id = self.ask()
        result = swaps.answer(self.db, self.sheet, "dm:clara", swap_id, True, LATER, operator="op")
        self.assertEqual(result, "applied")
        self.assertEqual(self.sheet.writes, [{"'Plan'!C2": "Clara / Dora", "'Plan'!C5": "Ben"}])
        expected = {"Plan": [list(r) for r in PLAN_TABS["Plan"]]}
        expected["Plan"][1][2] = "Clara / Dora"
        expected["Plan"][4][2] = "Ben"
        self.assertEqual(self.sheet.tabs, expected)
        self.assertEqual(self.names_on("ben_tor_sat"), ["Clara"])
        self.assertEqual(self.names_on("clara_schranke_sun"), ["Ben"])
        self.assertEqual(self.db.get_swap(swap_id)["status"], "accepted")
        self.assertEqual(self.db.get_swap(swap_id)["answered_by"], "dm:clara")
        de = ("Getauscht! Clara hat jetzt Sa 14:00–16:00 Tor.\n"
              "Ben hat jetzt So 10:00–12:00 Schranke.\nDer Plan ist geändert.")
        en = ("Swapped! Clara now has Sat 14:00–16:00 Tor.\n"
              "Ben now has Sun 10:00–12:00 Schranke.\nThe plan has been updated.")
        self.assertEqual(sorted(self.outbox()),
                         sorted([("ben", de), ("clara", de), ("dora", en), ("eva", de)]))

    def test_fr27_accept_handover(self):
        swap_id = self.ask(other_chore=None)
        swaps.answer(self.db, self.sheet, "dm:clara", swap_id, True, LATER, operator="op")
        self.assertEqual(self.sheet.writes, [{"'Plan'!C2": "Clara / Dora"}])
        self.assertEqual(self.names_on("ben_tor_sat"), ["Clara"])
        self.assertEqual(self.names_on("clara_schranke_sun"), ["Clara"])
        self.assertEqual(self.sent()["ben"],
                         "Abgegeben! Clara hat jetzt Sa 14:00–16:00 Tor statt Ben. "
                         "Der Plan ist geändert.")
        self.assertEqual(set(self.sent()), {"ben", "clara", "dora", "eva"})

    def test_household_following_both_names_is_told_once(self):
        swap_id = self.ask()
        self.db.add_follow("dm:dora", "Ben")
        swaps.answer(self.db, self.sheet, "dm:clara", swap_id, True, LATER, operator="op")
        self.assertEqual([t for t, _ in self.outbox()].count("dora"), 1)

    def test_first_answer_wins(self):
        swap_id = self.ask()
        swaps.answer(self.db, self.sheet, "dm:dora", swap_id, False, LATER, operator="op")
        before = self.outbox()
        result = swaps.answer(self.db, self.sheet, "dm:clara", swap_id, True, LATER, operator="op")
        self.assertEqual(result, "gone")
        self.assertEqual(self.sheet.writes, [])
        self.assertEqual(self.db.get_swap(swap_id)["status"], "declined")
        self.assertEqual(self.outbox(), before)

    # FR28
    def test_fr28_decline_tells_requester(self):
        swap_id = self.ask()
        result = swaps.answer(self.db, self.sheet, "dm:clara", swap_id, False, LATER, operator="op")
        self.assertEqual(result, "declined")
        self.assertEqual(self.db.get_swap(swap_id)["status"], "declined")
        self.assertEqual(self.sheet.writes, [])
        self.assertEqual(self.sheet.calls, [])
        self.assertEqual(self.outbox(), [
            ("ben", "Clara möchte nicht tauschen. Es bleibt alles, wie es ist."),
            ("clara", "Okay, ich sage Ben Bescheid. Es bleibt alles, wie es ist."),
        ])

    def test_fr28_unanswered_request_expires_when_earlier_shift_begins(self):
        swap_id = self.ask()
        self.assertEqual(swaps.expire(self.db, datetime(2027, 7, 10, 13, 59, tzinfo=TZ)), 0)
        self.assertEqual(self.outbox(), [])
        self.assertEqual(swaps.expire(self.db, datetime(2027, 7, 10, 14, 0, tzinfo=TZ)), 1)
        self.assertEqual(self.db.get_swap(swap_id)["status"], "expired")
        self.assertEqual(self.outbox(), [
            ("ben", "Clara hat nicht rechtzeitig geantwortet. Die Anfrage ist "
                    "verfallen, es bleibt alles, wie es ist.")])
        self.assertEqual(swaps.expire(self.db, datetime(2027, 7, 10, 15, 0, tzinfo=TZ)), 0)
        self.assertEqual(len(self.outbox()), 1)

    def test_fr28_reminder_loop_expires_swaps(self):
        swap_id = self.ask()
        reminders.run_once(self.db, datetime(2027, 7, 10, 14, 0, tzinfo=TZ))
        self.assertEqual(self.db.get_swap(swap_id)["status"], "expired")
        self.assertIn("nicht rechtzeitig", self.sent()["ben"])

    def test_answer_after_deadline_changes_nothing(self):
        swap_id = self.ask()
        result = swaps.answer(self.db, self.sheet, "dm:clara", swap_id, True,
                              datetime(2027, 7, 10, 14, 0, tzinfo=TZ), operator="op")
        self.assertEqual(result, "gone")
        self.assertEqual(self.sheet.calls, [])

    # FR29
    def assert_failed(self, swap_id, error_part):
        self.assertEqual(self.db.get_swap(swap_id)["status"], "failed")
        self.assertEqual(self.names_on("ben_tor_sat"), ["Ben"])
        self.assertEqual(self.names_on("clara_schranke_sun"), ["Clara"])
        sent = self.sent()
        de = ("Der Tausch zwischen Ben und Clara hat nicht geklappt, weil sich der "
              "Plan geändert hat. Es bleibt alles, wie es im Plan steht.")
        self.assertEqual(sent["ben"], de)
        self.assertEqual(sent["clara"], de)
        self.assertTrue(sent["dora"].startswith("The swap between Ben and Clara didn't work"))
        self.assertTrue(sent["op"].startswith("Tausch fehlgeschlagen zwischen Ben und Clara: "))
        self.assertIn(error_part, sent["op"])
        self.assertTrue(sent["op"].endswith("Im Plan wurde nichts geschrieben."))

    def test_fr29_plan_changed_nothing_written(self):
        swap_id = self.ask()
        self.sheet.tabs["Plan"][1][2] = "Dora"           # Ben no longer on Tor Sat 14–16
        result = swaps.answer(self.db, self.sheet, "dm:clara", swap_id, True, LATER, operator="op")
        self.assertEqual(result, "failed")
        self.assertEqual(self.sheet.writes, [])
        self.assertNotIn("write_cells", self.sheet.calls)
        self.assert_failed(swap_id, "'Plan'!C2")

    def test_fr29_write_fails(self):
        swap_id = self.ask()
        real_write = self.sheet.write_cells

        def boom(values):
            raise SheetError("quota exceeded")
        self.sheet.write_cells = boom
        result = swaps.answer(self.db, self.sheet, "dm:clara", swap_id, True, LATER, operator="op")
        self.sheet.write_cells = real_write
        self.assertEqual(result, "failed")
        self.assert_failed(swap_id, "quota exceeded")

    def test_fr29_read_fails_with_login_needed(self):
        swap_id = self.ask()
        self.sheet.fail_next(1, SheetAuthError("login needed"))
        result = swaps.answer(self.db, self.sheet, "dm:clara", swap_id, True, LATER, operator="op")
        self.assertEqual(result, "failed")
        self.assertEqual(self.sheet.writes, [])
        self.assert_failed(swap_id, "login needed")

    def test_fr29_shift_gone_from_bot_reading(self):
        swap_id = self.ask()
        self.db.replace_shifts([s for s in SHIFTS if s.id != "clara_schranke_sun"])
        result = swaps.answer(self.db, self.sheet, "dm:clara", swap_id, True, LATER, operator="op")
        self.assertEqual(result, "failed")
        self.assertEqual(self.sheet.writes, [])
        self.assertEqual(self.db.get_swap(swap_id)["status"], "failed")
        self.assertIn("op", self.sent())

    def test_fr29_operator_from_env(self):
        swap_id = self.ask()
        self.sheet.tabs["Plan"][4][2] = "Dora"
        old = os.environ.get("OPERATOR_CHAT")
        os.environ["OPERATOR_CHAT"] = "envop"
        try:
            swaps.answer(self.db, self.sheet, "dm:clara", swap_id, True, LATER)
        finally:
            if old is None:
                del os.environ["OPERATOR_CHAT"]
            else:
                os.environ["OPERATOR_CHAT"] = old
        self.assertIn("'Plan'!C5", self.sent()["envop"])

    # FR14
    def test_fr14_anna_accepts_for_opa(self):
        self.chat("dm:anna", "Anna")
        self.db.add_follow("dm:anna", "Opa")
        swap_id = self.ask(person="Opa", other_chore=None)
        result = swaps.answer(self.db, self.sheet, "dm:anna", swap_id, True, LATER, operator="op")
        self.assertEqual(result, "applied")
        self.assertEqual(self.sheet.writes, [{"'Plan'!C2": "Opa / Dora"}])
        self.assertEqual(self.names_on("ben_tor_sat"), ["Opa"])
        self.assertEqual(self.db.get_swap(swap_id)["answered_by"], "dm:anna")
        self.assertEqual(set(self.sent()), {"anna", "ben", "eva"})

    # who may answer
    def test_requester_chat_cannot_answer_its_own_request(self):
        self.db.add_follow("dm:ben", "Clara")         # household following Clara too
        swap_id = self.ask()
        result = swaps.answer(self.db, self.sheet, "dm:ben", swap_id, True, LATER, operator="op")
        self.assertEqual(result, "refused")
        self.assertEqual(self.db.get_swap(swap_id)["status"], "pending")
        self.assertEqual(self.sheet.calls, [])
        self.assertEqual(self.outbox(), [])

    def test_chat_not_following_the_other_name_cannot_answer(self):
        swap_id = self.ask()
        result = swaps.answer(self.db, self.sheet, "dm:eva", swap_id, False, LATER, operator="op")
        self.assertEqual(result, "refused")
        self.assertEqual(self.db.get_swap(swap_id)["status"], "pending")
        self.assertEqual(self.outbox(), [])

    # B1 at answer time: the plan changed after the request
    def test_b1_sheet_cell_already_holds_the_new_name(self):
        swap_id = self.ask(other_chore=None)
        self.sheet.tabs["Plan"][1][2] = "Ben / Clara"
        result = swaps.answer(self.db, self.sheet, "dm:clara", swap_id, True, LATER, operator="op")
        self.assertEqual(result, "failed")
        self.assertEqual(self.sheet.writes, [])
        self.assertEqual(self.db.get_swap(swap_id)["status"], "failed")
        self.assertEqual(self.names_on("ben_tor_sat"), ["Ben"])
        self.assertIn("'Plan'!C2", self.sent()["op"])
        self.assertIn("ben", self.sent())

    def test_b1_bot_reading_already_has_the_new_name_on_the_shift(self):
        swap_id = self.ask(other_chore=None)
        rows = [shift(x.id, x.chore, x.start.day, x.start.hour, x.end.hour,
                      ["Ben", "Clara"] if x.id == "ben_tor_sat" else [n for n, _ in x.names],
                      x.position) for x in SHIFTS]
        self.db.replace_shifts(rows)
        result = swaps.answer(self.db, self.sheet, "dm:clara", swap_id, True, LATER, operator="op")
        self.assertEqual(result, "failed")
        self.assertEqual(self.sheet.writes, [])
        self.assertEqual(self.db.get_swap(swap_id)["status"], "failed")
        self.assertEqual(sorted(self.names_on("ben_tor_sat")), ["Ben", "Clara"])


    def test_unknown_swap(self):
        self.assertEqual(swaps.answer(self.db, self.sheet, "dm:clara", 999, True, LATER,
                                      operator="op"), "gone")


if __name__ == "__main__":
    unittest.main()
