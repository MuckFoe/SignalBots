"""Spec 016: the router's own rows of a chat (FR5, FR7, FR12, FR16)."""

from __future__ import annotations

import copy
import json
import os
import sqlite3
import tempfile
import unittest

from group_router import GroupRouter
from identity import IdentityStore
from job_switch import SwitchStore
from migrations import MigrationStore
from router_data import SCOPE_COLUMNS, Changed, Refused, RouterData

A, B, C, OLD = "group:a", "group:b", "group:c@g.us", "group:old"
ANNA, BEN, CARL = "+491700000001", "+491700000002", "+491700000003"
ANNA_UUID, BEN_LID, CARL_UUID = "uuid-anna", "222@lid", "uuid-carl"
NAMELESS = "999@lid"


class RouterDataTests(unittest.TestCase):
    def setUp(self) -> None:
        self.path = os.path.join(tempfile.mkdtemp(), "router.db")
        self.router = GroupRouter(self.path, "", "", "")
        self.identity = IdentityStore(self.path, lambda _: None)
        self.switches = SwitchStore(self.path)
        self.moves = MigrationStore(self.path)
        self.data = RouterData(self.path)

        code = self.moves.create_code(OLD, "old", "chores", "signal", ANNA, "de")
        self.moves.finish_move(code, OLD, A, "chores", [{"sender": NAMELESS, "name": "Dora"}], "de")
        self.router.set_job(B, "rentals")
        for scope in (A, B):
            self.switches.start(scope, BEN, "chores", "de")
            self.moves.hint_once(scope, BEN)
            self.moves.create_code(scope, scope, "chores", "whatsapp", BEN, "de")
        # Anna is only in A, Ben in A and B, Carl only in B.
        for raw_id, number in ((ANNA_UUID, ANNA), (BEN_LID, BEN), (CARL_UUID, CARL)):
            self.identity.remember(raw_id, number)
        self.identity.mark_merged(A, ANNA_UUID, ANNA)
        self.identity.mark_merged(A, BEN_LID, BEN)
        self.identity.mark_merged(B, BEN_LID, BEN)
        self.identity.mark_merged(B, CARL_UUID, CARL)

    def dump(self) -> dict[str, list[tuple]]:
        with sqlite3.connect(self.path) as conn:
            names = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")]
            return {name: sorted(conn.execute(f"SELECT * FROM {name}"), key=repr) for name in names}

    def rows_with(self, scope: str) -> dict[str, list[tuple]]:
        return {name: [row for row in rows if scope in row] for name, rows in self.dump().items()}

    def known(self) -> set[str]:
        return {row[0] for row in self.dump()["known_numbers"]}

    def run_sql(self, sql: str, *args: object) -> None:
        with sqlite3.connect(self.path) as conn:
            conn.execute(sql, args)

    def test_every_table_with_a_chat_is_covered(self) -> None:
        with sqlite3.connect(self.path) as conn:
            for name in self.dump():
                columns = {row[1] for row in conn.execute(f"PRAGMA table_info({name})")}
                if columns & {"scope_id", "from_scope"}:
                    self.assertIn(name, SCOPE_COLUMNS)

    # FR5

    def test_export_holds_every_row_of_the_chat_and_changes_nothing(self) -> None:
        before = self.dump()
        part = json.loads(json.dumps(self.data.export(A)))
        self.assertEqual(self.dump(), before)
        self.assertEqual(
            part["counts"],
            {
                "group_jobs": 1, "job_switches": 1, "merged_aliases": 2, "migration_claims": 1,
                "migration_hints": 1, "migration_codes": 1, "known_numbers": 2,
            },
        )
        self.assertEqual({name: len(rows) for name, rows in part["tables"].items()}, part["counts"])
        self.assertEqual(part["tables"]["group_jobs"][0]["job"], "chores")
        self.assertEqual({row["raw_id"] for row in part["tables"]["known_numbers"]}, {ANNA_UUID, BEN_LID})
        self.assertEqual(self.data.count(A), part["counts"])
        self.assertEqual(self.data.count("group:unknown"), {})

    def test_changed_rows_are_not_deleted(self) -> None:
        digest = self.data.export(A)["digest"]
        self.router.set_job(A, "rentals")
        before = self.dump()
        with self.assertRaises(Changed):
            self.data.delete(A, digest)
        self.assertEqual(self.dump(), before)

    def test_other_chats_do_not_change_the_digest(self) -> None:
        digest = self.data.export(A)["digest"]
        self.identity.remember("uuid-anna-2", ANNA)
        self.identity.mark_merged(B, ANNA_UUID, ANNA)
        self.data.delete(A, digest)
        self.assertIsNone(self.router.get_job(A))

    # FR7

    def test_delete_leaves_no_row_of_a_and_b_unchanged(self) -> None:
        before = self.rows_with(B)
        self.data.delete(A, self.data.export(A)["digest"])
        self.assertEqual([rows for rows in self.rows_with(A).values() if rows], [])
        self.assertEqual(self.rows_with(B), before)
        self.assertEqual(self.known(), {BEN_LID, CARL_UUID})

    def test_delete_of_a_direct_chat_forgets_the_person(self) -> None:
        self.router.set_job(f"dm:{ANNA}", "chores")
        self.data.delete(A)
        self.assertIn(ANNA_UUID, self.known())
        self.assertEqual(self.data.count(f"dm:{ANNA}"), {"group_jobs": 1, "known_numbers": 1})
        self.data.delete(f"dm:{ANNA}")
        self.assertNotIn(ANNA_UUID, self.known())

    def test_deleting_twice_is_harmless(self) -> None:
        self.data.delete(A)
        before = self.dump()
        self.data.delete(A)
        self.assertEqual(self.dump(), before)

    # FR12

    def test_deleted_chat_is_new_and_its_old_group_stays_quiet(self) -> None:
        self.data.delete(A)
        self.assertIsNone(self.router.get_job(A))
        self.assertFalse(self.moves.is_moved(A))
        self.assertTrue(self.moves.is_moved(OLD))

    def test_deleted_chat_that_had_moved_away_is_new_too(self) -> None:
        self.data.delete(OLD)
        self.assertFalse(self.moves.is_moved(OLD))
        self.assertEqual(self.router.get_job(A), "chores")

    # FR16

    def test_import_into_the_same_chat_creates_no_new_claims(self) -> None:
        part = self.data.export(A)
        self.data.delete(A)
        counts = self.data.load(part, A, A, [{"sender": ANNA, "name": "Anna"}], "de")
        self.assertEqual(self.router.get_job(A), "chores")
        # Dora had not claimed her name before the deletion; that is still open.
        self.assertEqual([row["display_name"] for row in self.moves.open_claims(A)], ["Dora"])
        self.assertEqual(self.identity.unmerged_aliases(A, ANNA), ["491700000001@c.us"])
        self.assertEqual(self.identity.canonical(ANNA_UUID), ANNA)
        self.assertEqual(counts, {"group_jobs": 1, "merged_aliases": 2, "migration_claims": 1, "known_numbers": 2})
        rows = self.rows_with(A)
        for table in ("job_switches", "migration_codes", "migration_hints"):
            self.assertEqual(rows[table], [], table)

    def test_import_into_another_chat_sets_the_job_and_opens_claims(self) -> None:
        self.moves.mark_claimed(A, NAMELESS, "claimed@lid")
        part = self.data.export(A)
        self.data.delete(A)
        members = [{"sender": ANNA, "name": "Anna"}, {"sender": "claimed@lid", "name": "Dora"}]
        self.data.load(part, A, C, members, "en")
        self.assertEqual(self.router.get_job(C), "chores")
        self.assertIsNone(self.router.get_job(A))
        claims = [(r["old_sender"], r["display_name"], r["language"]) for r in self.moves.open_claims(C)]
        self.assertEqual(claims, [(ANNA, "Anna", "en"), ("claimed@lid", "Dora", "en")])
        self.assertIsNone(self.moves.claimed_name(C, "claimed@lid"))
        # A known phone number matches by itself.
        self.moves.claim_own(C, [ANNA], ANNA)
        self.assertEqual([r["display_name"] for r in self.moves.open_claims(C)], ["Dora"])

    def test_open_claims_of_the_backup_follow_into_another_chat(self) -> None:
        part = self.data.export(A)
        self.data.load(part, A, C, [{"sender": ANNA, "name": "Anna"}], "de")
        self.assertEqual([r["display_name"] for r in self.moves.open_claims(C)], ["Anna", "Dora"])

    def test_direct_chat_gets_no_claims(self) -> None:
        # "ich bin <Name>" is only read in groups.
        self.data.load(self.data.export(A), A, "dm:x", [{"sender": ANNA, "name": "Anna"}], "de")
        self.assertEqual(self.moves.open_claims("dm:x"), [])

    def test_import_into_a_group_that_had_moved_away(self) -> None:
        self.identity.mark_merged(OLD, ANNA_UUID, ANNA)
        part = self.data.export(A)
        self.data.delete(A)
        self.assertFalse(self.data.in_use(OLD))
        self.data.load(part, A, OLD, [], "de")
        self.assertFalse(self.moves.is_moved(OLD))
        self.assertEqual(self.router.get_job(OLD), "chores")

    def test_newer_known_numbers_win(self) -> None:
        part = self.data.export(A)
        self.data.delete(A)
        self.identity.remember(ANNA_UUID, CARL)
        self.data.load(part, A, A, [], "de")
        self.assertEqual(self.identity.canonical(ANNA_UUID), CARL)

    def test_dry_run_reports_the_same_and_changes_nothing(self) -> None:
        part = self.data.export(A)
        self.data.delete(A)
        before = self.dump()
        members = [{"sender": ANNA, "name": "Anna"}]
        preview = self.data.load(part, A, C, members, "de", dry_run=True)
        self.assertEqual(self.dump(), before)
        self.assertEqual(self.data.load(part, A, C, members, "de"), preview)

    def test_import_is_undone_by_deleting(self) -> None:
        part = self.data.export(A)
        self.data.delete(A)
        before = self.dump()
        self.data.load(part, A, C, [{"sender": ANNA, "name": "Anna"}], "de")
        self.data.delete(C)
        self.assertEqual(self.dump(), before)

    def test_import_refuses_and_changes_nothing(self) -> None:
        good = self.data.export(A)
        changes = {
            "version": lambda part: part.update(version=2),
            "counts": lambda part: part["counts"].update(group_jobs=2),
            "table": lambda part: (part["tables"].update(gone=[]), part["counts"].update(gone=0)),
            "column": lambda part: part["tables"]["group_jobs"][0].update(gone=1),
            "conflict": lambda part: part["tables"]["group_jobs"][0].update(job=None),
        }
        before = self.dump()
        for reason, change in changes.items():
            with self.subTest(reason):
                part = copy.deepcopy(good)
                change(part)
                with self.assertRaises(Refused) as caught:
                    self.data.load(part, A, C, [], "de")
                self.assertEqual(caught.exception.reason, reason)
                self.assertEqual(self.dump(), before)
        self.assertTrue(self.data.in_use(B))
        with self.assertRaises(Refused) as caught:
            self.data.load(good, A, B, [], "de")
        self.assertEqual(caught.exception.reason, "in_use")
        self.assertEqual(self.dump(), before)

    def test_column_added_since_the_backup_gets_its_default(self) -> None:
        part = self.data.export(A)
        self.data.delete(A)
        self.run_sql("ALTER TABLE group_jobs ADD COLUMN note TEXT NOT NULL DEFAULT 'none'")
        self.data.load(part, A, A, [], "de")
        self.assertEqual(self.data.export(A)["tables"]["group_jobs"][0]["note"], "none")


if __name__ == "__main__":
    unittest.main()
