import copy
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timedelta, timezone

import scope_backup
from scope_backup import Changed, InUse, Refused
from storage import BACKUP, Storage

GROUP_A, GROUP_B, GROUP_NEW = "Z3JvdXAtYQ", "Z3JvdXAtYg", "120363000000000000@g.us"
A, B, NEW = f"group:{GROUP_A}", f"group:{GROUP_B}", f"group:{GROUP_NEW}"
ANNA, BEN, CARLA = "+491700000001", "70a4ae95-d4df-444f-86eb-a9a1dc1416d6", "+491700000003"
WROTE_ONCE, WROTE_DIRECTLY = "+491700000008", "+491700000009"  # in no other row
NOW = datetime(2027, 3, 3, 12, 0)
HERE = os.path.dirname(os.path.abspath(__file__))
FIXTURE = os.path.join(HERE, "backup_fixture_v1.json")
WEEKLY = {"type": "interval", "value": 1, "unit": "weeks"}
NOT_IMPORTED = {
    "pending_chore_adds", "pending_chore_setups", "pending_chore_edits", "pending_member_names",
    "pending_vacation_setups", "pending_vacation_chore_adds", "pending_llm_actions", "reset_requests",
}


def fill(st: Storage, scope: str, group: str, first: str, second: str) -> None:
    st.register_group(group)
    st.register_contact(first)
    st.register_contact(second)
    st.set_language(scope, "de")
    st.set_quiet_hours(scope, 60, 420)
    st.set_auth_reminder_enabled(scope, True)
    st.mark_auth_reminder_sent(scope)
    st.add_admin(scope, first)
    st.set_admin_code(scope, "setup-code")
    st.set_display_name(scope, first, "Anna")
    st.set_display_name(scope, second, "Ben")
    st.add_chore(scope, "Müll", WEEKLY, reminder_at_minutes=1080)
    st.add_chore(scope, "Bad", WEEKLY)
    st.add_chore(scope, "Paket", {"type": "once", "when": "tomorrow"})
    st.mark_done(scope, "Müll", first)
    st.mark_done(scope, "Müll", second)
    st.mark_done(scope, "Paket", second)  # one-shot: the chore goes, its log stays
    st.skip_chore(scope, "Bad")
    st.log_action(scope, first, "add_chore", "Müll", "weekly")
    st.log_llm(scope, second, "Müll ist raus", "{}", "ok", 120, "chores: Müll")
    st.bump_command_usage(scope, first, "help")
    st.add_vacation_chore(scope, "Pflanzen")
    st.add_vacation_chore(scope, "Fenster")
    vacation = st.create_member_vacation(scope, first, timedelta(0), timedelta(days=14))
    st.mark_vacation_prep_done(scope, vacation["id"], "Pflanzen", first)
    st.upsert_pending_chore_add(scope, "Keller", WEEKLY, first)
    st.start_pending_chore_setup(scope, first)
    st.start_pending_chore_edit(scope, first, "Müll")
    st.start_pending_member_name(scope, second, "Müll")
    st.start_pending_vacation_setup(scope, second)
    st.start_pending_vacation_chore_add(scope, first)
    st.start_pending_llm_action(scope, first, "delete_chore", "{}")
    st.upsert_reset_request(scope, first, "token", 10)


class BackupTestCase(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.storage = Storage(os.path.join(folder.name, "c.db"))

    def sql(self, statement: str, params: tuple = ()) -> list[tuple]:
        with closing(sqlite3.connect(self.storage.db_path)) as conn:
            rows = conn.execute(statement, params).fetchall()
            conn.commit()
        return rows

    def dump(self) -> dict[str, list[tuple]]:
        tables = self.sql("SELECT name FROM sqlite_master WHERE type = 'table' AND name != 'sqlite_sequence'")
        return {table: sorted(self.sql(f"SELECT * FROM {table}"), key=repr) for (table,) in tables}

    def assert_no_trace(self, *needles: str) -> None:
        for table, rows in self.dump().items():
            for row in rows:
                for needle in needles:
                    self.assertFalse(any(needle in str(value) for value in row), f"{needle} left in {table}")


class CoverageTests(BackupTestCase):
    def uncovered(self) -> list[str]:
        with closing(sqlite3.connect(self.storage.db_path)) as conn:
            return scope_backup.uncovered(conn, BACKUP)

    def test_every_table_is_scoped_a_child_or_listed(self) -> None:
        self.assertEqual(self.uncovered(), [])

    def test_an_unknown_table_is_reported(self) -> None:
        self.sql("CREATE TABLE notes (author TEXT)")
        self.assertEqual(self.uncovered(), ["notes"])

    def test_the_engine_is_identical_to_the_expense_bots(self) -> None:
        other = os.path.join(HERE, "..", "HouseExpenseTracker", "scope_backup.py")
        if not os.path.exists(other):
            self.skipTest("only this bot's folder is here")
        with open(os.path.join(HERE, "scope_backup.py"), "rb") as mine, open(other, "rb") as theirs:
            self.assertEqual(mine.read(), theirs.read())


class ExportAndDeleteTests(BackupTestCase):
    def test_deleting_a_leaves_no_trace_and_b_identical(self) -> None:
        st = self.storage
        fill(st, B, GROUP_B, BEN, CARLA)
        before = self.dump()
        fill(st, A, GROUP_A, ANNA, BEN)
        for table, rows in self.dump().items():
            self.assertGreater(len(rows), len(before[table]), f"fill {table}")

        part = json.loads(json.dumps(st.backup_export(A, GROUP_A)))
        self.assertEqual(part["version"], 1)
        self.assertEqual(part["counts"], {table: len(rows) for table, rows in part["tables"].items()})
        self.assertEqual([row["number"] for row in part["tables"]["contacts"]], [ANNA])
        self.assertEqual([row["key"] for row in part["tables"]["bot_state"]], [f"last_auth_reminder_at:{A}"])
        self.assertEqual(part["counts"]["vacation_prep_done"], 1)
        st.backup_delete(A, GROUP_A, part["digest"])

        self.assertEqual(self.dump(), before)
        self.assert_no_trace(A, GROUP_A, ANNA)

    def test_ended_and_replaced_vacations_leave_nothing_behind(self) -> None:
        st = self.storage
        fill(st, A, GROUP_A, ANNA, BEN)
        # Replaces, and so cancels, the vacation that has a finished preparation.
        second = st.create_member_vacation(A, ANNA, timedelta(0), timedelta(days=3))
        st.mark_vacation_prep_done(A, second["id"], "Fenster", ANNA)
        st.cancel_member_vacation(A, ANNA)
        third = st.create_member_vacation(A, BEN, timedelta(0), timedelta(days=3))
        st.mark_vacation_prep_done(A, third["id"], "Pflanzen", BEN)
        self.sql("UPDATE member_vacations SET ends_at = datetime('now', '-1 day') WHERE id = ?", (third["id"],))
        st.process_vacation_transitions()
        st.delete_vacation_chore(A, "Pflanzen")
        st.delete_vacation_chore(A, "Fenster")

        part = st.backup_export(A, GROUP_A)
        self.assertEqual(part["counts"]["vacation_prep_done"], 3)
        st.backup_delete(A, GROUP_A, part["digest"])
        self.assertEqual({table: rows for table, rows in self.dump().items() if rows}, {})
        st.backup_import(part, A, NEW, GROUP_NEW, NOW)
        self.assertEqual(st.backup_count(NEW, GROUP_NEW)["vacation_prep_done"], 3)

    def test_a_reset_leaves_no_preparations_behind(self) -> None:
        fill(self.storage, A, GROUP_A, ANNA, BEN)
        self.storage.reset_scope(A)
        self.assertEqual(self.sql("SELECT * FROM vacation_prep_done"), [])

    def test_contacts_that_no_chat_uses_go_too(self) -> None:
        st = self.storage
        fill(st, A, GROUP_A, ANNA, BEN)
        fill(st, B, GROUP_B, BEN, CARLA)
        st.set_language(f"dm:{WROTE_DIRECTLY}", "en")
        for number in (WROTE_ONCE, WROTE_DIRECTLY):
            st.register_contact(number)
        st.backup_delete(A, GROUP_A, st.backup_export(A, GROUP_A)["digest"])
        left = {row[0] for row in self.sql("SELECT number FROM contacts")}
        self.assertEqual(left, {BEN, CARLA, WROTE_DIRECTLY})

    def test_direct_chat(self) -> None:
        st = self.storage
        st.register_contact(ANNA)
        st.set_language(f"dm:{ANNA}", "en")
        st.add_chore(f"dm:{ANNA}", "Bad", WEEKLY)
        st.backup_delete(f"dm:{ANNA}", None, st.backup_export(f"dm:{ANNA}", None)["digest"])
        self.assert_no_trace(ANNA)

    def test_a_change_after_the_export_stops_the_delete(self) -> None:
        st = self.storage
        fill(st, A, GROUP_A, ANNA, BEN)
        vacation = st.get_member_vacation(A, ANNA)["id"]
        for change in (
            lambda: st.mark_done(A, "Müll", ANNA),
            lambda: st.mark_vacation_prep_done(A, vacation, "Fenster", ANNA),
        ):
            digest = st.backup_export(A, GROUP_A)["digest"]
            change()
            before = self.dump()
            with self.assertRaises(Changed):
                st.backup_delete(A, GROUP_A, digest)
            self.assertEqual(self.dump(), before)

    def test_a_chat_without_data(self) -> None:
        self.storage.register_group(GROUP_A)
        counts = self.storage.backup_count(A, GROUP_A)
        self.assertEqual(counts, {"chat_groups": 1})
        self.assertEqual(scope_backup.total(counts), 0)
        self.storage.backup_delete(A, GROUP_A, None)
        self.storage.backup_delete(A, GROUP_A, None)
        self.assertEqual(self.storage.backup_count(A, GROUP_A), {})

    def test_summary_names_amounts_in_both_languages(self) -> None:
        fill(self.storage, A, GROUP_A, ANNA, BEN)
        counts = self.storage.backup_count(A, GROUP_A)
        self.assertEqual(
            scope_backup.summarize(BACKUP, counts, "de"),
            ["2 Mitglieder", "2 Aufgaben", "3 Erledigungen", "1 Urlaube", "1 gespeicherte Nachrichten"],
        )
        self.assertEqual(
            scope_backup.summarize(BACKUP, counts, "en"),
            ["2 members", "2 chores", "3 completions", "1 vacations", "1 stored messages"],
        )


class LoadTests(BackupTestCase):
    def setUp(self) -> None:
        super().setUp()
        # Right after the export: later, after_import moves past missed reminders
        # (test_restore_reminders.py) and the rows would differ from the backup.
        self.now = datetime.now(timezone.utc)
        fill(self.storage, B, GROUP_B, BEN, CARLA)
        fill(self.storage, A, GROUP_A, ANNA, BEN)
        self.content = self.chat_content(A)
        part = self.storage.backup_export(A, GROUP_A)
        self.storage.backup_delete(A, GROUP_A, part["digest"])
        self.part = json.loads(json.dumps(part))
        self.empty = self.dump()

    def chat_content(self, scope: str) -> dict:
        st = self.storage
        vacation = st.get_member_vacation(scope, ANNA)
        content = {
            "chores": [tuple(row) for row in st.list_chores(scope)],
            "history": [tuple(row) for row in st.recent_logs(scope)],
            "totals": st.group_completion_totals(scope),
            "tasks": st.task_stats(scope),
            "names": st.migration_members(scope),
            "admins": st.list_admins(scope),
            "language": st.get_language(scope),
            "quiet": st.get_quiet_hours(scope),
            "vacation": tuple(vacation),
            "vacation_chores": [tuple(row) for row in st.list_vacation_chores(scope)],
            "preparation_left": [tuple(row) for row in st.list_vacation_prep_pending(vacation["id"])],
            "auth": self.sql("SELECT value FROM bot_state WHERE key = ?", (f"last_auth_reminder_at:{scope}",)),
        }
        # Every column of the scoped tables, whether a method shows it or not.
        for table in ("chores", "chore_logs", "action_logs", "llm_log", "member_vacations", "chat_settings", "command_usage"):
            columns = [row[1] for row in self.sql(f"PRAGMA table_info({table})") if row[1] != "scope_id"]
            content[f"rows of {table}"] = self.sql(
                f"SELECT {', '.join(columns)} FROM {table} WHERE scope_id = ? ORDER BY rowid", (scope,)
            )
        return content

    def load(self, part: dict, to: str = NEW, group: str | None = GROUP_NEW, dry_run: bool = False) -> dict:
        return self.storage.backup_import(part, A, to, group, self.now, dry_run)

    def assert_refused(self, part, reason: str) -> None:
        with self.assertRaises(Refused) as caught:
            self.load(part)
        self.assertNotIsInstance(caught.exception, InUse)
        self.assertIn(reason, caught.exception.reason)
        self.assertEqual(self.dump(), self.empty)

    def test_everything_comes_back_in_another_chat(self) -> None:
        self.storage.register_group(GROUP_NEW)  # the target's first message did this
        result = self.load(self.part)
        self.assertEqual(self.chat_content(NEW), self.content)
        self.assertEqual(result["counts"]["chores"], 2)
        self.assertEqual(result["counts"]["vacation_prep_done"], 1)
        self.assertEqual(result["members"], [{"sender": ANNA, "name": "Anna"}, {"sender": BEN, "name": "Ben"}])
        self.assertIn((ANNA,), self.sql("SELECT number FROM contacts"))
        self.assertEqual(self.sql("SELECT COUNT(*) FROM chat_groups WHERE group_id = ?", (GROUP_NEW,)), [(1,)])
        self.assert_no_trace(A, GROUP_A)

    def test_questions_in_progress_are_not_imported(self) -> None:
        self.assertLessEqual(NOT_IMPORTED, set(self.part["tables"]))
        self.load(self.part)
        for table in NOT_IMPORTED:
            self.assertEqual(self.sql(f"SELECT * FROM {table} WHERE scope_id = ?", (NEW,)), [])

    def test_restoring_into_the_same_chat_gives_the_same_export(self) -> None:
        self.load(self.part, A, GROUP_A)
        again = self.storage.backup_export(A, GROUP_A)["tables"]
        self.assertEqual(set(again), set(self.part["tables"]) - NOT_IMPORTED)
        for table in set(again) - {"contacts", "chat_groups"}:  # these get new ids
            self.assertEqual(again[table], self.part["tables"][table])

    def test_dry_run_reports_and_changes_nothing(self) -> None:
        dry = self.load(self.part, dry_run=True)
        self.assertEqual(self.dump(), self.empty)
        self.assertEqual(self.load(self.part), dry)

    def test_a_chat_in_use_is_refused(self) -> None:
        for dry_run in (True, False):
            with self.assertRaises(InUse):
                self.load(self.part, B, GROUP_B, dry_run)
        self.assertEqual(self.dump(), self.empty)

    def test_unusable_parts_are_refused_and_change_nothing(self) -> None:
        self.assert_refused({**self.part, "version": 2}, "version")
        part = copy.deepcopy(self.part)
        part["tables"]["chores"][1]["colour"] = "red"
        self.assert_refused(part, "chores.colour")
        part = copy.deepcopy(self.part)
        part["tables"]["chore_logs"].pop()
        self.assert_refused(part, "chore_logs")
        part = copy.deepcopy(self.part)
        part["tables"]["chores"][0]["id"] = self.sql("SELECT id FROM chores WHERE scope_id = ?", (B,))[0][0]
        self.assert_refused(part, "chores.id")

    def test_a_preparation_of_another_chats_vacation_is_refused(self) -> None:
        part = copy.deepcopy(self.part)
        vacation = self.sql("SELECT id FROM member_vacations WHERE scope_id = ?", (B,))[0][0]
        part["tables"]["vacation_prep_done"][0].update(vacation_id=vacation, vacation_chore_id=999)
        self.assert_refused(part, "vacation_prep_done")

    def test_the_stored_fixture_imports(self) -> None:
        with open(FIXTURE, encoding="utf-8") as handle:
            part = json.load(handle)
        self.storage = st = Storage(os.path.join(os.path.dirname(self.storage.db_path), "fresh.db"))
        self.now = datetime(2026, 12, 31, 14, 0)  # shortly after the fixture was made
        self.load(part)
        self.assertEqual([row["name"] for row in st.list_chores(NEW)], ["Bad", "Müll"])
        self.assertEqual({row["sender"]: row["count"] for row in st.group_completion_totals(NEW)}, {ANNA: 1, BEN: 2})
        self.assertEqual([member["name"] for member in st.migration_members(NEW)], ["Anna", "Ben"])
        self.assertTrue(st.is_admin(NEW, ANNA))
        self.assertEqual(self.sql("SELECT sender, status FROM member_vacations"), [(ANNA, "prep")])
        self.assertEqual(self.sql("SELECT COUNT(*) FROM vacation_prep_done"), [(1,)])
        self.assertEqual(self.sql("SELECT key FROM bot_state"), [(f"last_auth_reminder_at:{NEW}",)])


if __name__ == "__main__":
    unittest.main()
