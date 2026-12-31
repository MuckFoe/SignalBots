"""Count, export, delete and re-import everything a bot stores for one chat.

Used when a group is deleted (its data goes into a backup file first) and when
the operator restores it. Byte-identical in every bot; each bot's storage
describes what is special about its tables with a BackupSpec. Tables with a
scope_id column are found at run time, so a new one needs no entry anywhere.

No function commits. The caller owns the connection: it commits on success and
rolls back on an exception, or after load() for a dry run.
"""

from __future__ import annotations

import copy
import hashlib
import json
import sqlite3
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime

from scope_migration import MigrationSpec

# Tables every bot shares between chats. They have no scope_id; the engine
# knows which of their rows belong to a chat.
SHARED_TABLES = ("chat_groups", "bot_state", "contacts")


class Changed(Exception):
    """The chat's data is no longer what was exported. Nothing was deleted."""


class Refused(Exception):
    """The backup cannot be imported. The caller must roll back."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class InUse(Refused):
    """The target chat already has data."""


@dataclass(frozen=True)
class BackupSpec:
    # Raised when a column or table is renamed or dropped, with an upgrade.
    version: int
    migration: MigrationSpec
    # (table, predicate) for tables without scope_id whose rows belong to a
    # chat through a parent. The predicate has one "?" for the scope.
    children: tuple[tuple[str, str], ...] = ()
    # Tables known to hold no chat's data (SHARED_TABLES need no entry).
    unscoped: tuple[str, ...] = ()
    # Tables that are backed up but not imported, besides pending_*.
    skip_on_import: tuple[str, ...] = ()
    # (table, English label, German label) for the question before deleting.
    summary: tuple[tuple[str, str, str], ...] = ()
    # version n -> function turning a part of version n into one of n + 1.
    upgrades: Mapping[int, Callable[[dict], dict]] = field(default_factory=dict)
    # Extra clean-up on delete. Runs while the chat's rows are still there.
    cleanup: Callable[[sqlite3.Connection, str], None] | None = None
    # Runs after an import, in the same transaction, with the new scope.
    after_import: Callable[[sqlite3.Connection, str, datetime], None] | None = None


def uncovered(conn: sqlite3.Connection, spec: BackupSpec) -> list[str]:
    """Tables nobody has decided about. Each bot's tests expect none."""
    known = set(SHARED_TABLES) | set(spec.unscoped) | {table for table, _ in spec.children}
    return sorted(table for table, columns in _tables(conn).items() if "scope_id" not in columns and table not in known)


def count(conn: sqlite3.Connection, spec: BackupSpec, scope_id: str, group_id: str | None) -> dict[str, int]:
    """Rows per table, without empty tables."""
    counts = {}
    for table, where, params in _selections(conn, spec, scope_id, group_id):
        amount = conn.execute(f'SELECT COUNT(*) FROM "{table}" WHERE {where}', params).fetchone()[0]
        if amount:
            counts[table] = amount
    return counts


def total(counts: Mapping[str, int]) -> int:
    """Rows that are the chat's own: a merely registered chat counts as empty."""
    return sum(amount for table, amount in counts.items() if table not in SHARED_TABLES)


def summarize(spec: BackupSpec, counts: Mapping[str, int], language: str) -> list[str]:
    return [
        f"{counts[table]} {german if language == 'de' else english}"
        for table, english, german in spec.summary
        if counts.get(table)
    ]


def export(conn: sqlite3.Connection, spec: BackupSpec, scope_id: str, group_id: str | None) -> dict:
    if not conn.in_transaction:
        conn.execute("BEGIN")  # one consistent view of all tables
    tables = {}
    for table, where, params in _selections(conn, spec, scope_id, group_id):
        cursor = conn.execute(f'SELECT * FROM "{table}" WHERE {where}', params)
        columns = [column[0] for column in cursor.description]
        rows = [dict(zip(columns, row)) for row in cursor]
        if rows:
            tables[table] = rows
    return {
        "version": spec.version,
        "tables": tables,
        "counts": {table: len(rows) for table, rows in tables.items()},
        "digest": _digest(tables),
    }


def delete(
    conn: sqlite3.Connection, spec: BackupSpec, scope_id: str, group_id: str | None, digest: str | None
) -> None:
    """Delete the chat's rows if they still match the digest of an export.

    Without a digest they are deleted unconditionally.
    """
    _begin_write(conn)
    if digest is not None and export(conn, spec, scope_id, group_id)["digest"] != digest:
        raise Changed()
    selections = _selections(conn, spec, scope_id, group_id)
    if spec.cleanup:
        spec.cleanup(conn, scope_id)
    for table, where, params in selections:
        conn.execute(f'DELETE FROM "{table}" WHERE {where}', params)
    _drop_unused_contacts(conn, spec)


def load(
    conn: sqlite3.Connection,
    spec: BackupSpec,
    part: dict,
    old_scope: str,
    new_scope: str,
    new_group_id: str | None,
    now: datetime,
) -> dict[str, int]:
    """Import an export into an empty chat. Returns the chat's own rows per table."""
    _begin_write(conn)
    if total(count(conn, spec, new_scope, new_group_id)):
        raise InUse("the target chat already has data")
    _check_shape(part)
    part = _upgrade(spec, part)

    existing = _tables(conn)
    children = {table for table, _ in spec.children}
    imported = {}
    for table, rows in part["tables"].items():
        if table.startswith("pending_") or table in spec.skip_on_import:
            continue
        columns = existing.get(table)
        if columns is None or not ("scope_id" in columns or table in children or table in SHARED_TABLES):
            raise Refused(f"unknown table {table}")
        for row in rows:
            for column in row:
                if column not in columns:
                    raise Refused(f"unknown column {table}.{column}")
        try:
            if table in SHARED_TABLES:
                _load_shared(conn, spec, table, rows, old_scope, new_scope, new_group_id)
                continue
            for row in rows:
                if "scope_id" in columns:
                    if row.get("scope_id") != old_scope:
                        raise Refused(f"{table} has a row of another chat")
                    row = {**row, "scope_id": new_scope}
                _insert(conn, table, row)
        except (sqlite3.IntegrityError, OverflowError) as error:
            raise Refused(f"{table}: {error}") from error
        if rows:
            imported[table] = len(rows)

    # Also catches child rows that hang on another chat's parent, or on none.
    found = count(conn, spec, new_scope, new_group_id)
    for table, amount in imported.items():
        if found.get(table) != amount:
            raise Refused(f"{table}: {amount} rows in the backup, {found.get(table, 0)} belong to the chat")
    if spec.after_import:
        spec.after_import(conn, new_scope, now)
    return imported


def _begin_write(conn: sqlite3.Connection) -> None:
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")  # nobody writes between the check and the change


def _tables(conn: sqlite3.Connection) -> dict[str, list[str]]:
    names = conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name").fetchall()
    return {
        name: [row[1] for row in conn.execute(f'PRAGMA table_info("{name}")')]
        for (name,) in names
        if not name.startswith("sqlite_")
    }


def _selections(
    conn: sqlite3.Connection, spec: BackupSpec, scope_id: str, group_id: str | None
) -> list[tuple[str, str, tuple]]:
    """(table, WHERE clause, parameters) of everything that belongs to the chat.

    Children come first: their predicates need the parent rows.
    """
    tables = _tables(conn)
    selections: list[tuple[str, str, tuple]] = [
        (table, predicate, (scope_id,)) for table, predicate in spec.children if table in tables
    ]
    selections += [(table, "scope_id = ?", (scope_id,)) for table, columns in tables.items() if "scope_id" in columns]
    if "chat_groups" in tables and group_id:
        selections.append(("chat_groups", "group_id = ?", (group_id,)))
    if "bot_state" in tables:
        selections += [
            ("bot_state", f"key IN ({_marks(spec.migration.scoped_state_keys)})",
             tuple(f"{prefix}:{scope_id}" for prefix in spec.migration.scoped_state_keys))
        ]
    if "contacts" in tables:
        numbers = _own_contacts(conn, spec, tables, scope_id)
        selections.append(("contacts", f"number IN ({_marks(numbers)})", tuple(numbers)))
    return selections


def _own_contacts(
    conn: sqlite3.Connection, spec: BackupSpec, tables: dict[str, list[str]], scope_id: str
) -> list[str]:
    """Contacts that appear in this chat's rows and in no other chat's.

    Every column is compared, so a table added later needs no entry here either.
    """
    scoped = [table for table, columns in tables.items() if "scope_id" in columns]
    children = [(table, predicate) for table, predicate in spec.children if table in tables]
    scopes = {row[0] for table in scoped for row in conn.execute(f'SELECT DISTINCT scope_id FROM "{table}"')}
    others = scopes - {scope_id}

    def appearing(table: str, where: str, scope: str) -> set[str]:
        return {
            row[0]
            for column in tables[table]
            for row in conn.execute(
                f'SELECT number FROM contacts WHERE number IN (SELECT "{column}" FROM "{table}" WHERE {where})', (scope,)
            )
        }

    own = {scope_id.removeprefix("dm:")}
    for table in scoped:
        own |= appearing(table, "scope_id = ?", scope_id)
    for table, predicate in children:
        own |= appearing(table, predicate, scope_id)

    elsewhere = {scope.removeprefix("dm:") for scope in others if scope}
    for table in scoped:
        elsewhere |= appearing(table, "scope_id != ?", scope_id)
    for table, predicate in children:
        for other in others:
            elsewhere |= appearing(table, predicate, other)
    return sorted(own - elsewhere)


def _drop_unused_contacts(conn: sqlite3.Connection, spec: BackupSpec) -> None:
    """Remove contacts that appear in no chat's rows.

    Such a row does not say which chat the person wrote in, so it may be from
    the deleted one. Anyone still active elsewhere is registered again with
    their next message.
    """
    tables = _tables(conn)
    if "contacts" not in tables:
        return
    children = {table for table, _ in spec.children}
    used = set()
    for table, columns in tables.items():
        if "scope_id" in columns:
            used |= {row[0].removeprefix("dm:") for row in conn.execute(f'SELECT DISTINCT scope_id FROM "{table}"') if row[0]}
        elif table not in children:
            continue
        for column in columns:
            used |= {row[0] for row in conn.execute(
                f'SELECT number FROM contacts WHERE number IN (SELECT "{column}" FROM "{table}")')}
    unused = [(row[0],) for row in conn.execute("SELECT number FROM contacts") if row[0] not in used]
    conn.executemany("DELETE FROM contacts WHERE number = ?", unused)


def _marks(values) -> str:
    return ", ".join("?" for _ in values)


def _digest(tables: dict[str, list[dict]]) -> str:
    # Rows are sorted, so the order SQLite returns them in does not matter.
    canonical = {
        table: sorted(json.dumps(row, sort_keys=True, ensure_ascii=False) for row in rows)
        for table, rows in tables.items()
    }
    return hashlib.sha256(json.dumps(canonical, sort_keys=True).encode()).hexdigest()


def _check_shape(part: object) -> None:
    if not isinstance(part, dict):
        raise Refused("the backup is damaged")
    tables, counts = part.get("tables"), part.get("counts")
    if not isinstance(tables, dict) or not isinstance(counts, dict):
        raise Refused("the backup is damaged: tables or counts are missing")
    for table in sorted(set(tables) | set(counts)):
        rows = tables.get(table)
        if not isinstance(rows, list) or len(rows) != counts.get(table):
            raise Refused(f"the backup is incomplete: wrong number of rows for {table}")
        for row in rows:
            if not isinstance(row, dict) or not all(
                value is None or isinstance(value, (str, int, float)) for value in row.values()
            ):
                raise Refused(f"the backup is damaged: unreadable row in {table}")


def _upgrade(spec: BackupSpec, part: dict) -> dict:
    version = part.get("version")
    if type(version) is not int or not 1 <= version <= spec.version:
        raise Refused(f"unknown version {version!r}, this bot reads up to {spec.version}")
    if version < spec.version:
        part = copy.deepcopy(part)
    while version < spec.version:
        if version not in spec.upgrades:
            raise Refused(f"version {version} can no longer be read")
        part = spec.upgrades[version](part)
        version += 1
    return part


def _insert(conn: sqlite3.Connection, table: str, row: dict, conflict: str = "") -> None:
    columns = ", ".join(f'"{column}"' for column in row)
    conn.execute(f'INSERT INTO "{table}" ({columns}) VALUES ({_marks(row)}) {conflict}', tuple(row.values()))


def _load_shared(
    conn: sqlite3.Connection,
    spec: BackupSpec,
    table: str,
    rows: list[dict],
    old_scope: str,
    new_scope: str,
    new_group_id: str | None,
) -> None:
    # The target group and its people may be known already. Nothing refers to
    # the ids of these rows, so they get new ones.
    for row in rows:
        row = {column: value for column, value in row.items() if column != "id"}
        if table == "chat_groups":
            if new_group_id:
                _insert(conn, table, {**row, "group_id": new_group_id}, "ON CONFLICT(group_id) DO NOTHING")
        elif table == "contacts":
            _insert(conn, table, row, "ON CONFLICT(number) DO NOTHING")
        else:
            keys = {f"{prefix}:{old_scope}": f"{prefix}:{new_scope}" for prefix in spec.migration.scoped_state_keys}
            if row.get("key") not in keys:
                raise Refused(f"{table} has a row of another chat")
            row["key"] = keys[row["key"]]
            # A chat without data has no use for a leftover value.
            conn.execute(f"DELETE FROM {table} WHERE key = ?", (row["key"],))
            _insert(conn, table, row)
