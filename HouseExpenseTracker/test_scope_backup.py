import copy
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from datetime import datetime
from unittest import mock

import scope_backup
import storage as storage_module
from scope_backup import Changed, InUse, Refused
from storage import BACKUP, Storage

GROUP_A, GROUP_B, GROUP_NEW = "Z3JvdXAtYQ", "Z3JvdXAtYg", "120363000000000000@g.us"
A, B, NEW = f"group:{GROUP_A}", f"group:{GROUP_B}", f"group:{GROUP_NEW}"
ANNA, BEN, CARLA = "+491700000001", "70a4ae95-d4df-444f-86eb-a9a1dc1416d6", "+491700000003"
WROTE_ONCE, WROTE_DIRECTLY = "+491700000008", "+491700000009"  # in no other row
NOW = datetime(2027, 3, 3, 12, 0)
FIXTURE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "backup_fixture_v1.json")


def fill(st: Storage, scope: str, group: str, first: str, second: str) -> None:
    st.register_group(group)
    st.register_contact(first)
    st.register_contact(second)
    st.set_language(scope, "de")
    st.set_currency(scope, "CHF")
    st.add_admin(scope, first)
    st.set_display_name(scope, first, "Anna")
    st.set_display_name(scope, second, "Ben")
    st.add_expense(scope, "Einkauf", 9001, "CHF", first, [first, second], first)
    st.add_expense(scope, "Miete", 5000, "CHF", second, [first, second], second, multipliers={first: 0.3})
    st.add_settlement(scope, second, first, 1000, "CHF", second, "bar")
    st.bump_command_usage(scope, first, "help")
    st.start_pending_expense(scope, first)
    st.start_pending_member_name(scope, second)


class BackupTestCase(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.storage = Storage(os.path.join(folder.name, "e.db"))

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

    def test_a_new_scoped_table_needs_no_change_to_the_spec(self) -> None:
        fill(self.storage, A, GROUP_A, ANNA, BEN)
        self.sql("CREATE TABLE later (scope_id TEXT NOT NULL, note TEXT)")
        self.sql("INSERT INTO later VALUES (?, 'x'), (?, 'y')", (A, B))
        self.assertEqual(self.uncovered(), [])

        part = self.storage.backup_export(A, GROUP_A)
        self.assertEqual(part["tables"]["later"], [{"scope_id": A, "note": "x"}])
        self.storage.backup_delete(A, GROUP_A, part["digest"])
        self.assertEqual(self.sql("SELECT * FROM later"), [(B, "y")])


class ExportAndDeleteTests(BackupTestCase):
    def test_deleting_a_leaves_no_trace_and_b_identical(self) -> None:
        st = self.storage
        fill(st, B, GROUP_B, BEN, CARLA)
        before = self.dump()
        fill(st, A, GROUP_A, ANNA, BEN)
        self.assertTrue(all(len(rows) > len(before[table]) for table, rows in self.dump().items()), "fill every table")

        part = json.loads(json.dumps(st.backup_export(A, GROUP_A)))
        self.assertEqual(part["version"], 1)
        self.assertEqual(part["counts"], {table: len(rows) for table, rows in part["tables"].items()})
        self.assertEqual([row["number"] for row in part["tables"]["contacts"]], [ANNA])
        st.backup_delete(A, GROUP_A, part["digest"])

        self.assertEqual(self.dump(), before)
        self.assert_no_trace(A, GROUP_A, ANNA)

    def test_a_deleted_expense_leaves_no_splits_or_contact_behind(self) -> None:
        fill(self.storage, A, GROUP_A, ANNA, BEN)
        self.storage.delete_expense(A, 1)
        self.storage.backup_delete(A, GROUP_A, self.storage.backup_export(A, GROUP_A)["digest"])
        self.assertEqual({table: rows for table, rows in self.dump().items() if rows}, {})

    def test_a_contact_known_only_from_another_chats_splits_stays(self) -> None:
        st = self.storage
        fill(st, A, GROUP_A, ANNA, BEN)
        st.set_display_name(B, CARLA, "Carla")
        st.add_expense(B, "Taxi", 1000, "EUR", CARLA, [CARLA, ANNA], CARLA)
        st.backup_delete(A, GROUP_A, None)
        self.assertEqual(self.sql("SELECT number FROM contacts"), [(ANNA,)])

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
        st.backup_delete(f"dm:{ANNA}", None, st.backup_export(f"dm:{ANNA}", None)["digest"])
        self.assert_no_trace(ANNA)

    def test_a_row_added_after_the_export_stops_the_delete(self) -> None:
        st = self.storage
        fill(st, A, GROUP_A, ANNA, BEN)
        digest = st.backup_export(A, GROUP_A)["digest"]
        st.add_expense(A, "Brot", 300, "CHF", ANNA, [ANNA, BEN], ANNA)
        before = self.dump()
        with self.assertRaises(Changed):
            st.backup_delete(A, GROUP_A, digest)
        self.assertEqual(self.dump(), before)

    def test_a_changed_child_row_stops_the_delete(self) -> None:
        st = self.storage
        fill(st, A, GROUP_A, ANNA, BEN)
        digest = st.backup_export(A, GROUP_A)["digest"]
        self.sql("UPDATE expense_splits SET share_cents = share_cents + 1 WHERE expense_id = 1")
        with self.assertRaises(Changed):
            st.backup_delete(A, GROUP_A, digest)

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
        self.assertEqual(scope_backup.summarize(BACKUP, counts, "de"), ["2 Mitglieder", "2 Ausgaben", "1 Rückzahlungen"])
        self.assertEqual(scope_backup.summarize(BACKUP, counts, "en"), ["2 members", "2 expenses", "1 settlements"])
        self.assertEqual(scope_backup.summarize(BACKUP, {}, "en"), [])


class LoadTests(BackupTestCase):
    def setUp(self) -> None:
        super().setUp()
        fill(self.storage, B, GROUP_B, BEN, CARLA)
        fill(self.storage, A, GROUP_A, ANNA, BEN)
        self.content = self.chat_content(A)
        part = self.storage.backup_export(A, GROUP_A)
        self.storage.backup_delete(A, GROUP_A, part["digest"])
        self.part = json.loads(json.dumps(part))
        self.empty = self.dump()

    def chat_content(self, scope: str) -> dict:
        st = self.storage
        expenses = [tuple(row) for row in st.list_expenses(scope)]
        return {
            "balances": st.compute_balances(scope),
            "members": [tuple(row) for row in st.list_members(scope)],
            "expenses": expenses,
            "splits": [[tuple(row) for row in st.list_expense_splits(expense[0])] for expense in expenses],
            "settlements": [tuple(row) for row in st.list_settlements(scope)],
            "settings": self.sql("SELECT language, currency, bot_id, updated_at FROM chat_settings WHERE scope_id = ?", (scope,)),
            "admins": self.sql("SELECT id, sender, created_at FROM chat_admins WHERE scope_id = ?", (scope,)),
            "usage": self.sql("SELECT sender, command_key, usage_count FROM command_usage WHERE scope_id = ?", (scope,)),
        }

    def load(self, part: dict, to: str = NEW, group: str | None = GROUP_NEW, dry_run: bool = False) -> dict:
        return self.storage.backup_import(part, A, to, group, NOW, dry_run)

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
        self.assertEqual(result["counts"]["expenses"], 2)
        self.assertEqual(result["counts"]["expense_splits"], 4)
        self.assertEqual(result["members"], [{"sender": ANNA, "name": "Anna"}, {"sender": BEN, "name": "Ben"}])
        self.assertIn((ANNA,), self.sql("SELECT number FROM contacts"))
        self.assertEqual(self.sql("SELECT COUNT(*) FROM chat_groups WHERE group_id = ?", (GROUP_NEW,)), [(1,)])
        self.assert_no_trace(A, GROUP_A)

    def test_questions_in_progress_are_not_imported(self) -> None:
        self.assertIn("pending_expense_adds", self.part["tables"])
        self.load(self.part)
        for table in ("pending_expense_adds", "pending_member_names"):
            self.assertEqual(self.sql(f"SELECT * FROM {table} WHERE scope_id = ?", (NEW,)), [])

    def test_restoring_into_the_same_chat_gives_the_same_export(self) -> None:
        self.load(self.part, A, GROUP_A)
        again = self.storage.backup_export(A, GROUP_A)["tables"]
        for table in set(self.part["tables"]) - {"pending_expense_adds", "pending_member_names", "contacts", "chat_groups"}:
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

    def test_unknown_version(self) -> None:
        for version in (2, 0, None, "1"):
            self.assert_refused({**self.part, "version": version}, "version")

    def test_unknown_column_and_table(self) -> None:
        part = copy.deepcopy(self.part)
        part["tables"]["expenses"][1]["colour"] = "red"
        self.assert_refused(part, "expenses.colour")
        part = copy.deepcopy(self.part)
        part["tables"]["gone"], part["counts"]["gone"] = [{"scope_id": A}], 1
        self.assert_refused(part, "gone")

    def test_wrong_count(self) -> None:
        part = copy.deepcopy(self.part)
        part["tables"]["expenses"].pop()
        self.assert_refused(part, "expenses")
        part = copy.deepcopy(self.part)
        del part["tables"]["settlements"]
        self.assert_refused(part, "settlements")

    def test_id_already_in_use(self) -> None:
        part = copy.deepcopy(self.part)
        taken = self.sql("SELECT id FROM settlements WHERE scope_id = ?", (B,))[0][0]
        part["tables"]["settlements"][0]["id"] = taken
        self.assert_refused(part, "settlements.id")

    def test_rows_of_other_chats_are_refused(self) -> None:
        part = copy.deepcopy(self.part)
        part["tables"]["expenses"][0]["scope_id"] = B
        self.assert_refused(part, "expenses")
        part = copy.deepcopy(self.part)
        part["tables"]["expense_splits"][0].update(expense_id=1, member_sender="stranger")  # an expense of B
        self.assert_refused(part, "expense_splits")

    def test_damaged_parts(self) -> None:
        for part in (None, [], {"version": 1}, {"version": 1, "tables": [], "counts": {}},
                     {"version": 1, "tables": {"expenses": ["x"]}, "counts": {"expenses": 1}},
                     {"version": 1, "tables": {"expenses": [{"scope_id": A, "id": [1]}]}, "counts": {"expenses": 1}}):
            self.assert_refused(part, "")

    def test_a_column_added_since_gets_its_default(self) -> None:
        self.sql("ALTER TABLE expenses ADD COLUMN category TEXT NOT NULL DEFAULT 'other'")
        self.load(self.part)
        self.assertEqual(self.sql("SELECT DISTINCT category FROM expenses WHERE scope_id = ?", (NEW,)), [("other",)])

    def test_the_stored_fixture_imports(self) -> None:
        with open(FIXTURE, encoding="utf-8") as handle:
            part = json.load(handle)
        st = self.storage = Storage(os.path.join(os.path.dirname(self.storage.db_path), "fresh.db"))
        self.load(part)
        self.assertEqual(self.chat_content(NEW)["balances"], {ANNA: 2750, BEN: -2750})
        self.assertEqual([row["display_name"] for row in st.list_members(NEW)], ["Anna", "Ben"])


class GenericSpecTests(BackupTestCase):
    """Parts of the engine that the expense bot does not use, but its siblings do."""

    def use(self, **changes) -> None:
        spec = replace(BACKUP, **changes)
        patcher = mock.patch.object(storage_module, "BACKUP", spec)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_state_keys_hooks_and_skipped_tables(self) -> None:
        st = self.storage
        calls = []
        self.sql("CREATE TABLE bot_state (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        self.sql("INSERT INTO bot_state VALUES (?, '1'), (?, '2'), ('global', '3')", (f"seen:{A}", f"seen:{B}"))
        self.sql("CREATE TABLE reset_requests (scope_id TEXT PRIMARY KEY)")
        self.sql("INSERT INTO reset_requests VALUES (?)", (A,))
        fill(st, A, GROUP_A, ANNA, BEN)
        self.use(
            migration=replace(storage_module.MIGRATION, scoped_state_keys=("seen",)),
            children=BACKUP.children + (("made_on_first_use", "expense_id = ?"),),
            skip_on_import=("reset_requests",),
            cleanup=lambda conn, scope: calls.append(
                ("cleanup", scope, conn.execute("SELECT COUNT(*) FROM expenses WHERE scope_id = ?", (scope,)).fetchone()[0])),
            after_import=lambda conn, scope, now: calls.append(("after", scope, now)),
        )
        part = st.backup_export(A, GROUP_A)
        st.backup_delete(A, GROUP_A, part["digest"])
        self.assertEqual(self.sql("SELECT key FROM bot_state ORDER BY key"), [("global",), (f"seen:{B}",)])
        self.assertEqual(self.sql("SELECT * FROM reset_requests"), [])

        self.sql("DROP TABLE reset_requests")
        st.backup_import(part, A, NEW, GROUP_NEW, NOW)
        self.assertEqual(self.sql("SELECT value FROM bot_state WHERE key = ?", (f"seen:{NEW}",)), [("1",)])
        self.assertEqual(calls, [("cleanup", A, 2), ("after", NEW, NOW)])

    def test_an_old_version_is_upgraded_step_by_step(self) -> None:
        def rename(part: dict) -> dict:
            for row in part["tables"]["expenses"]:
                row["description"] = row.pop("title")
            return part

        fill(self.storage, A, GROUP_A, ANNA, BEN)
        part = self.storage.backup_export(A, GROUP_A)
        self.storage.backup_delete(A, GROUP_A, None)
        for row in part["tables"]["expenses"]:
            row["title"] = row.pop("description")
        original = copy.deepcopy(part)

        self.use(version=3, upgrades={1: rename})
        with self.assertRaises(Refused):
            self.storage.backup_import(part, A, NEW, GROUP_NEW, NOW)
        self.assertEqual(part, original)
        self.use(version=3, upgrades={1: rename, 2: lambda part: part})
        self.storage.backup_import(part, A, NEW, GROUP_NEW, NOW)
        self.assertEqual({row["description"] for row in self.storage.list_expenses(NEW)}, {"Einkauf", "Miete"})


if __name__ == "__main__":
    unittest.main()
