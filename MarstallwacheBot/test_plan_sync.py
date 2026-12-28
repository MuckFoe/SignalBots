"""Tests for plan_sync.py: reading, diff, change and operator notices. FR1-FR4, FR13."""
import copy
import json
import os
import threading
import unittest
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import plan_sync
from plan_parse import Shift
from plan_sync import Change, diff, run_once
from sheets import SheetAuthError, SheetError
from storage import Storage
from testing_fakes import FakeLlm, FakeSheet

TZ = ZoneInfo("Europe/Berlin")
FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")
NOW = datetime(2027, 7, 1, 12, 0, tzinfo=TZ)
OP = "+4900000000"


def load(name):
    with open(os.path.join(FIXTURES, name + ".json"), encoding="utf-8") as f:
        return json.load(f)


def shift(chore, day, start, end, names, sid=None):
    s = datetime(2027, 7, day, start, 0, tzinfo=TZ)
    e = datetime(2027, 7, day, end, 0, tzinfo=TZ)
    return Shift(sid or f"{chore}{day}{start}", chore, s, e, "Plan", 0,
                 tuple((n, "'Plan'!E2") for n in names))


class Base(unittest.TestCase):
    def setUp(self):
        self.fx = load("rows_one_tab")
        self.db = Storage(":memory:")

    def tearDown(self):
        self.db.close()

    def outbox(self, target=None):
        rows = [dict(r) for r in self.db._all("SELECT * FROM outbox ORDER BY id")]
        return [r for r in rows if target is None or r["target"] == target]

    def run_sync(self, sheet, llm=None):
        # row 2 is in the fingerprint: a change there asks the LLM again
        llm = llm if llm is not None else FakeLlm(*[self.fx["layout"]] * 3)
        run_once(self.db, sheet, llm, NOW, operator=OP)
        return llm

    def chat(self, chat_id, name=None, follows=(), language="de"):
        target = chat_id[3:]
        self.db.create_chat(chat_id, target, NOW)
        self.db.accept_chat(chat_id)
        self.db.set_language(chat_id, language)
        if name:
            self.db.claim_name(chat_id, name)
        for other in follows:
            self.db.add_follow(chat_id, other)
        return target


class ReadingTest(Base):
    def test_first_reading_stores_expected_shifts_in_order(self):
        """FR1: each shift once, ordered by date and start time."""
        self.run_sync(FakeSheet(self.fx["values"]))
        got = [{"chore": s.chore, "start": s.start.isoformat(), "end": s.end.isoformat(),
                "tab": s.tab, "names": [list(p) for p in s.names]}
               for s in self.db.all_shifts()]
        self.assertEqual(self.fx["shifts"], got)
        starts = [s.start for s in self.db.all_shifts()]
        self.assertEqual(sorted(starts), starts)

    def test_layout_reused_when_fingerprint_matches(self):
        sheet = FakeSheet(self.fx["values"])
        llm = self.run_sync(sheet)
        run_once(self.db, sheet, llm, NOW, operator=OP)
        self.assertEqual(1, len(llm.calls))

    def test_layout_detected_again_when_fingerprint_changes(self):
        sheet = FakeSheet(self.fx["values"])
        llm = self.run_sync(sheet)
        values = copy.deepcopy(self.fx["values"])
        values["Plan"][0][0] = "Schicht"
        sheet.set_tabs(values)
        llm.add(self.fx["layout"])
        run_once(self.db, sheet, llm, NOW, operator=OP)
        self.assertEqual(2, len(llm.calls))

    def test_unreadable_row_reported_once(self):
        """FR2: the row with no time (Plan row 11) is named once; the rest is stored."""
        sheet = FakeSheet(self.fx["values"])
        llm = self.run_sync(sheet)
        self.assertEqual(len(self.fx["shifts"]), len(self.db.all_shifts()))
        ops = self.outbox(OP)
        self.assertEqual(1, len(ops))
        self.assertIn("Plan", ops[0]["text"])
        self.assertIn("11", ops[0]["text"])
        run_once(self.db, sheet, llm, NOW, operator=OP)
        self.assertEqual(1, len(self.outbox(OP)))

    def test_new_unreadable_set_reported_again(self):
        sheet = FakeSheet(self.fx["values"])
        llm = self.run_sync(sheet)
        values = copy.deepcopy(self.fx["values"])
        values["Plan"][12][2] = ""          # row 13 loses its start time
        sheet.set_tabs(values)
        run_once(self.db, sheet, llm, NOW, operator=OP)
        ops = self.outbox(OP)
        self.assertEqual(2, len(ops))
        self.assertIn("13", ops[1]["text"])


class FailureTest(Base):
    def test_unreachable_six_times_one_notice(self):
        """FR4: shifts unchanged, exactly one operator notice."""
        values = copy.deepcopy(self.fx["values"])
        values["Plan"][10][4] = ""          # no unreadable row: no FR2 notice
        sheet = FakeSheet(values)
        llm = self.run_sync(sheet)
        before = self.db.all_shifts()
        self.assertEqual([], self.outbox(OP))
        sheet.fail_next(6)
        for _ in range(6):
            run_once(self.db, sheet, llm, NOW, operator=OP)
        self.assertEqual(before, self.db.all_shifts())
        self.assertEqual(1, len(self.outbox(OP)))
        self.assertEqual("1", self.db.get_meta("plan_unreachable_notified"))

    def test_flag_resets_after_good_reading(self):
        sheet = FakeSheet(self.fx["values"])
        llm = self.run_sync(sheet)
        n = len(self.outbox(OP))
        sheet.fail_next(2)
        run_once(self.db, sheet, llm, NOW, operator=OP)
        run_once(self.db, sheet, llm, NOW, operator=OP)
        run_once(self.db, sheet, llm, NOW, operator=OP)       # good again
        self.assertEqual("0", self.db.get_meta("plan_unreachable_notified"))
        sheet.fail_next(1)
        run_once(self.db, sheet, llm, NOW, operator=OP)
        self.assertEqual(n + 2, len(self.outbox(OP)))

    def test_auth_error_says_google_login(self):
        sheet = FakeSheet(self.fx["values"])
        sheet.fail_next(1, SheetAuthError("invalid_grant"))
        self.run_sync(sheet)
        ops = self.outbox(OP)
        self.assertEqual(1, len(ops))
        self.assertIn("google_login.py", ops[0]["text"])

    def test_rejected_layout_keeps_shifts_and_notifies(self):
        sheet = FakeSheet(self.fx["values"])
        llm = self.run_sync(sheet, FakeLlm(self.fx["layout"]))
        before = self.db.all_shifts()
        n = len(self.outbox(OP))
        values = copy.deepcopy(self.fx["values"])
        values["Plan"][0][0] = "Schicht"                       # new fingerprint
        sheet.set_tabs(values)
        bad = copy.deepcopy(self.fx["layout"])
        bad["tabs"][0]["kind"] = "nonsense"
        llm.add(bad)
        run_once(self.db, sheet, llm, NOW, operator=OP)
        self.assertEqual(before, self.db.all_shifts())
        self.assertEqual(n + 1, len(self.outbox(OP)))
        self.assertEqual("1", self.db.get_meta("plan_unreachable_notified"))

    def test_no_layout_from_llm_is_a_failed_reading(self):
        sheet = FakeSheet(self.fx["values"])
        run_once(self.db, sheet, FakeLlm(), NOW, operator=OP)
        self.assertEqual([], self.db.all_shifts())
        self.assertEqual(1, len(self.outbox(OP)))

    def test_lock_is_held_during_reading(self):
        seen = []

        class Probe(FakeSheet):
            def read_all(inner):
                seen.append(plan_sync.plan_lock.locked())
                return FakeSheet.read_all(inner)

        self.assertFalse(plan_sync.plan_lock.locked())
        self.run_sync(Probe(self.fx["values"]))
        self.assertEqual([True], seen)
        self.assertFalse(plan_sync.plan_lock.locked())


class ChangeNoticeTest(Base):
    def setUp(self):
        super().setUp()
        self.base = copy.deepcopy(self.fx["values"])
        self.base["Plan"][1][5] = ""         # Anna alone on Tor 10.07. 14-16
        self.base["Plan"][10][4] = ""        # no unreadable row

    def test_moved_shift_tells_anna_and_her_followers_only(self):
        """FR3/FR13: one message to Anna and to every chat following Anna, nobody else."""
        anna = self.chat("dm:+491", "Anna Müller")
        ben = self.chat("dm:+492", "Ben", follows=["Anna Müller"], language="en")
        clara = self.chat("dm:+493", "Clara")
        sheet = FakeSheet(self.base)
        llm = self.run_sync(sheet)
        self.assertEqual([], self.outbox())
        moved = copy.deepcopy(self.base)
        moved["Plan"][1][2] = "16:00"
        moved["Plan"][1][3] = "18:00"
        sheet.set_tabs(moved)
        run_once(self.db, sheet, llm, NOW, operator=OP)
        to_anna, to_ben = self.outbox(anna), self.outbox(ben)
        self.assertEqual(1, len(to_anna))
        self.assertEqual(1, len(to_ben))
        self.assertEqual([], self.outbox(clara))
        self.assertEqual(2, len(self.outbox()))
        self.assertIn("Deine Schicht", to_anna[0]["text"])
        self.assertIn("14:00", to_anna[0]["text"])
        self.assertIn("16:00–18:00", to_anna[0]["text"])
        self.assertIn("Anna Müller", to_ben[0]["text"])
        self.assertIn("moved", to_ben[0]["text"])
        # stored shifts follow the new reading
        tor = [s for s in self.db.shifts_for_name("Anna Müller") if s.chore == "Tor"]
        self.assertIn(16, [s.start.hour for s in tor])

    def test_same_reading_again_sends_nothing(self):
        self.chat("dm:+491", "Anna Müller")
        sheet = FakeSheet(self.base)
        llm = self.run_sync(sheet)
        run_once(self.db, sheet, llm, NOW, operator=OP)
        self.assertEqual([], self.outbox())

    def test_added_and_removed_name(self):
        anna = self.chat("dm:+491", "Anna Müller")
        finn = self.chat("dm:+494", "Finn")
        sheet = FakeSheet(self.base)
        llm = self.run_sync(sheet)
        changed = copy.deepcopy(self.base)
        changed["Plan"][1][4] = "Finn"       # Tor 10.07. 14-16: Anna out, Finn in
        sheet.set_tabs(changed)
        run_once(self.db, sheet, llm, NOW, operator=OP)
        self.assertEqual(1, len(self.outbox(anna)))
        self.assertIn("Nicht mehr im Plan für dich", self.outbox(anna)[0]["text"])
        self.assertEqual(1, len(self.outbox(finn)))
        self.assertIn("Neu im Plan für dich", self.outbox(finn)[0]["text"])

    def test_first_reading_sends_no_change_notices(self):
        anna = self.chat("dm:+491", "Anna Müller")
        self.run_sync(FakeSheet(self.base))
        self.assertEqual([], self.outbox(anna))


class DiffTest(unittest.TestCase):
    def test_equal_gives_nothing(self):
        a = [shift("Tor", 10, 14, 16, ["Anna"])]
        self.assertEqual([], diff(a, list(a)))

    def test_same_chore_same_date_is_move(self):
        old = [shift("Tor", 10, 14, 16, ["Anna", "Ben"])]
        new = [shift("Tor", 10, 16, 18, ["Anna"]), shift("Tor", 10, 14, 16, ["Ben"], "x")]
        changes = diff(old, new)
        self.assertEqual(1, len(changes))
        c = changes[0]
        self.assertEqual(("Anna", "moved"), (c.plan_name, c.kind))
        self.assertEqual(14, c.old.start.hour)
        self.assertEqual(16, c.new.start.hour)

    def test_other_date_or_chore_is_remove_plus_add(self):
        old = [shift("Tor", 10, 14, 16, ["Anna"]), shift("Bar", 10, 18, 20, ["Anna"])]
        new = [shift("Tor", 11, 14, 16, ["Anna"]), shift("Kasse", 10, 18, 20, ["Anna"])]
        kinds = sorted(c.kind for c in diff(old, new))
        self.assertEqual(["added", "added", "removed", "removed"], kinds)
        self.assertTrue(all(isinstance(c, Change) for c in diff(old, new)))

    def test_new_id_same_content_is_no_change(self):
        old = [shift("Tor", 10, 14, 16, ["Anna"], "a")]
        new = [shift("Tor", 10, 14, 16, ["Anna"], "b")]
        self.assertEqual([], diff(old, new))


if __name__ == "__main__":
    unittest.main()


class FestivalEndTest(Base):
    """FR33: 7 days after the last shift everything is deleted, the sheet stays."""
    # Last shift in rows_one_tab ends Sun 11.07.2027 14:00.
    END = datetime(2027, 7, 11, 14, 0, tzinfo=TZ)

    def fill(self):
        sheet = FakeSheet(self.fx["values"])
        self.run_sync(sheet)
        anna = self.chat("dm:+491111", name="Anna Müller", follows=("Ben",))
        self.db.set_dialogue("dm:+491111", "await_name", {}, NOW)
        self.db.enqueue(anna, "hallo", NOW)
        return sheet

    def count(self, table):
        return self.db._one(f"SELECT COUNT(*) FROM {table}")[0]

    def test_before_seven_days_nothing_happens(self):
        self.fill()
        before = datetime(2027, 7, 18, 13, 59, tzinfo=TZ)
        self.assertFalse(plan_sync.purge_if_over(self.db, before, operator=OP))
        self.assertTrue(self.db.all_shifts())
        self.assertIsNotNone(self.db.get_chat("dm:+491111"))

    def test_no_plan_nothing_happens(self):
        self.assertFalse(plan_sync.purge_if_over(self.db, NOW, operator=OP))
        self.assertEqual([], self.outbox())

    def test_purge_deletes_everything_and_tells_operator_once(self):
        sheet = self.fill()
        self.chat("dm:" + OP, language="en")
        at = self.END + timedelta(days=7)
        self.assertTrue(plan_sync.purge_if_over(self.db, at, operator=OP))
        for table in ("shifts", "shift_assignments", "chats", "follows", "dialogue",
                      "swaps", "reminders_sent"):
            self.assertEqual(0, self.count(table), table)
        meta = {r[0]: r[1] for r in self.db._all("SELECT key, value FROM meta")}
        self.assertEqual({"purged_for": self.END.isoformat()}, meta)
        out = self.outbox()
        self.assertEqual(1, len(out))
        self.assertEqual(OP, out[0]["target"])
        self.assertIn("11.07. 14:00", out[0]["text"])
        self.assertIn("The festival ended", out[0]["text"])  # operator's language kept
        self.assertEqual([], sheet.writes)
        self.assertNotIn("write_cells", sheet.calls)
        # nothing left to purge: no second notice
        self.assertFalse(plan_sync.purge_if_over(self.db, at + timedelta(hours=1), operator=OP))
        self.assertEqual(1, len(self.outbox()))

    def test_operator_from_env(self):
        self.fill()
        os.environ["OPERATOR_CHAT"] = "+4977777"
        try:
            plan_sync.purge_if_over(self.db, self.END + timedelta(days=8))
        finally:
            del os.environ["OPERATOR_CHAT"]
        self.assertEqual(["+4977777"], [r["target"] for r in self.outbox()])

    def test_next_reading_of_same_sheet_stores_nothing(self):
        sheet = self.fill()
        at = self.END + timedelta(days=7, minutes=15)
        plan_sync.purge_if_over(self.db, at, operator=OP)
        self.db.mark_outbox_sent(self.outbox()[0]["id"])
        before = len(self.outbox())
        run_once(self.db, sheet, FakeLlm(self.fx["layout"]), at, operator=OP)
        self.assertEqual([], self.db.all_shifts())
        self.assertEqual(before, len(self.outbox()))
        self.assertEqual([], sheet.writes)

    def test_old_reading_is_not_stored_even_without_purge(self):
        sheet = FakeSheet(self.fx["values"])
        at = self.END + timedelta(days=7, seconds=1)
        run_once(self.db, sheet, FakeLlm(self.fx["layout"]), at, operator=OP)
        self.assertEqual([], self.db.all_shifts())

    def test_chat_writing_afterwards_is_asked_for_keyword(self):
        import dialogue
        from texts import t
        self.fill()
        plan_sync.purge_if_over(self.db, self.END + timedelta(days=7), operator=OP)
        reply = dialogue.handle_message(self.db, FakeSheet(), FakeLlm(), "dm:+491111",
                                        "Wann ist meine Schicht?", NOW, keyword="Marstallwache")
        self.assertEqual([t("keyword_wrong", "de")], reply)
        self.assertFalse(self.db.get_chat("dm:+491111")["accepted"])
