"""The router's own rows of a chat: count, export, delete, import (spec 016).

The bots handle their own databases; this is the "router" part of a backup.
Every call is one transaction. The tables themselves are created by the stores
that own them.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import contextmanager
from typing import Iterator

from identity import number_from_chat_id

VERSION = 1

# Every router table that belongs to a chat, with the column naming the chat.
SCOPE_COLUMNS = {
    "group_jobs": "scope_id",
    "job_switches": "scope_id",
    "merged_aliases": "scope_id",
    "migration_claims": "scope_id",
    "migration_hints": "scope_id",
    "migration_codes": "from_scope",
    "moved_scopes": "scope_id",
}
# In the backup, but not imported: they expire within minutes, or, like
# moved_scopes, would silence the restored chat.
NOT_IMPORTED = {"job_switches", "migration_codes", "migration_hints", "moved_scopes"}
# Where the router stores which people are in a chat.
PERSON_COLUMNS = (
    ("job_switches", "sender"),
    ("merged_aliases", "number"),
    ("migration_claims", "old_sender"),
    ("migration_claims", "claimed_by"),
    ("migration_hints", "sender"),
    ("migration_codes", "requested_by"),
)


class Changed(Exception):
    """The chat's rows are no longer the exported ones; nothing was deleted."""


class Refused(Exception):
    """The part cannot be imported; nothing was changed."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class RouterData:
    def __init__(self, db_path: str) -> None:
        self.db_path = db_path

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("BEGIN IMMEDIATE")
            with conn:
                yield conn
        finally:
            conn.close()

    def in_use(self, scope_id: str) -> bool:
        """Whether a bot is set up here. Other rows (a known number, what is
        left in a group that moved away) do not stand in the way of a restore."""
        with self._transaction() as conn:
            return _has_job(conn, scope_id)

    def count(self, scope_id: str) -> dict[str, int]:
        return self.export(scope_id)["counts"]

    def export(self, scope_id: str) -> dict:
        with self._transaction() as conn:
            tables = _own_rows(conn, scope_id)
            digest = _digest(tables)
            known = _known_numbers(conn, _people(conn, scope_id))
        if known:
            tables["known_numbers"] = known
        counts = {table: len(rows) for table, rows in tables.items()}
        return {"version": VERSION, "tables": tables, "counts": counts, "digest": digest}

    def delete(self, scope_id: str, digest: str | None = None) -> None:
        with self._transaction() as conn:
            if digest is not None and _digest(_own_rows(conn, scope_id)) != digest:
                raise Changed(scope_id)
            gone = _people(conn, scope_id) - _people(conn, scope_id, others=True)
            conn.executemany(
                "DELETE FROM known_numbers WHERE raw_id = ?",
                [(row["raw_id"],) for row in _known_numbers(conn, gone)],
            )
            for table, column in SCOPE_COLUMNS.items():
                conn.execute(f"DELETE FROM {table} WHERE {column} = ?", (scope_id,))
            # The row stays without the id: the old group must remain quiet.
            conn.execute("UPDATE moved_scopes SET moved_to = '' WHERE moved_to = ?", (scope_id,))

    def load(
        self,
        part: dict,
        old_scope: str,
        new_scope: str,
        members: list[dict],
        language: str,
        dry_run: bool = False,
    ) -> dict[str, int]:
        """Import an exported part. members ({"sender", "name"}, as the bots
        return them) can claim their old identity if the chat is another one."""
        with self._transaction() as conn:
            _check(conn, part)
            if _has_job(conn, new_scope):
                raise Refused("in_use")
            tables = {
                table: [
                    {**row, SCOPE_COLUMNS[table]: new_scope} if table in SCOPE_COLUMNS else row for row in rows
                ]
                for table, rows in part["tables"].items()
                if table not in NOT_IMPORTED
            }
            if new_scope != old_scope:
                tables["migration_claims"] = _claims(
                    tables.get("migration_claims", []), new_scope, members, language
                )
            try:
                for table, rows in tables.items():
                    # What the router learned since the backup wins.
                    verb = "INSERT OR IGNORE" if table in ("known_numbers", "merged_aliases") else "INSERT"
                    for row in rows:
                        conn.execute(
                            f"{verb} INTO {table} ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
                            list(row.values()),
                        )
            except sqlite3.IntegrityError as exc:
                raise Refused("conflict") from exc
            conn.execute("DELETE FROM moved_scopes WHERE scope_id = ?", (new_scope,))
            if dry_run:
                conn.rollback()
        return {table: len(rows) for table, rows in tables.items() if rows}


def _has_job(conn: sqlite3.Connection, scope_id: str) -> bool:
    return conn.execute("SELECT 1 FROM group_jobs WHERE scope_id = ?", (scope_id,)).fetchone() is not None


def _own_rows(conn: sqlite3.Connection, scope_id: str) -> dict[str, list[dict]]:
    tables = {}
    for table, column in SCOPE_COLUMNS.items():
        rows = conn.execute(f"SELECT * FROM {table} WHERE {column} = ? ORDER BY rowid", (scope_id,)).fetchall()
        if rows:
            tables[table] = [dict(row) for row in rows]
    return tables


def _digest(tables: dict[str, list[dict]]) -> str:
    # Without known_numbers: those also change through other chats.
    return hashlib.sha256(json.dumps(tables, sort_keys=True).encode()).hexdigest()


def _people(conn: sqlite3.Connection, scope_id: str, others: bool = False) -> set[str]:
    """Phone numbers of the people in this chat, or in all the other chats."""
    compare = "!=" if others else "="
    ids = set()
    for table, column in PERSON_COLUMNS:
        query = f"SELECT {column} FROM {table} WHERE {SCOPE_COLUMNS[table]} {compare} ?"
        ids.update(row[0] for row in conn.execute(query, (scope_id,)) if row[0])
    # A direct chat is named after its person.
    scopes = [scope_id]
    if others:
        scopes = [row[0] for row in conn.execute("SELECT scope_id FROM group_jobs WHERE scope_id != ?", (scope_id,))]
    ids.update(scope[len("dm:"):] for scope in scopes if scope.startswith("dm:"))
    known = dict(conn.execute("SELECT raw_id, number FROM known_numbers").fetchall())
    return {known.get(raw_id) or number_from_chat_id(raw_id) or raw_id for raw_id in ids}


def _known_numbers(conn: sqlite3.Connection, people: set[str]) -> list[dict]:
    rows = conn.execute("SELECT * FROM known_numbers ORDER BY rowid").fetchall()
    return [dict(row) for row in rows if row["number"] in people]


def _check(conn: sqlite3.Connection, part: dict) -> None:
    if part["version"] != VERSION:
        raise Refused("version")
    if {table: len(rows) for table, rows in part["tables"].items()} != part["counts"]:
        raise Refused("counts")
    for table, rows in part["tables"].items():
        if table not in SCOPE_COLUMNS and table != "known_numbers":
            raise Refused("table")
        columns = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
        if any(set(row) - columns for row in rows):
            raise Refused("column")


def _claims(saved: list[dict], scope_id: str, members: list[dict], language: str) -> list[dict]:
    # "ich bin <Name>" is only read in groups.
    if not scope_id.startswith("group:"):
        return []
    # Who had claimed a name in the old chat has to do so again under the new id.
    claims = {row["old_sender"]: row for row in saved if row["claimed_by"] is None}
    for member in members:
        claims[member["sender"]] = {
            "scope_id": scope_id,
            "old_sender": member["sender"],
            "display_name": member["name"],
            "language": language,
        }
    return list(claims.values())
