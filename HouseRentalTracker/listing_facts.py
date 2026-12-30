"""Listing store: the per-listing "file" of facts (spec 012).

Every read and write of the ``listing_fact`` table goes through this module.
Functions take an open ``sqlite3.Connection`` first (so callers choose the
transaction); writes here do not commit, the caller's ``with conn:`` does.
``scope_id`` is the chat/group key.
"""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import date

MARKS = ("page", "note", "looked_up", "computed")

# Fixed vocabulary of page/note keys. ``amenity:<name>`` and ``rule:<name>``
# are open-ended families.
FACT_KEYS = (
    "bedrooms", "beds", "bathrooms", "max_guests", "address", "location",
    "checkin_time", "checkout_time", "price_total", "price_nights",
)
FACT_KEY_PREFIXES = ("amenity:", "rule:")


@dataclass(frozen=True)
class PageFact:
    """One fact read from a listing page: a vocabulary key and its value."""

    key: str
    value: str


@dataclass(frozen=True)
class Fact:
    """One row of a listing file."""

    id: int
    scope_id: str
    listing_id: int
    mark: str
    fact_key: str
    value: str
    note_text: str | None
    author_member_id: str | None
    source: str | None
    basis: list[tuple[str, str]] = field(default_factory=list)
    recorded_at: str = ""


def is_vocabulary_key(key: str) -> bool:
    return key in FACT_KEYS or any(key.startswith(p) and len(key) > len(p) for p in FACT_KEY_PREFIXES)


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower())


def drive_time_key(start: str) -> str:
    return f"drive_time|from={_norm(start)}"


def distance_key(start: str) -> str:
    return f"distance|from={_norm(start)}"


def crow_distance_key(start: str) -> str:
    """Straight-line distance (spec 014 FR18), kept apart from the road ``distance_key``."""
    return f"crow_distance|from={_norm(start)}"


def nearest_poi_key(category: str) -> str:
    return f"nearest_poi|{_norm(category)}"


def place_info_key() -> str:
    return "place_info"


def coords_key() -> str:
    return "coords"


def calc_key(operation: str) -> str:
    return f"calc|{operation}"


_COLUMNS = (
    "id, scope_id, listing_id, mark, fact_key, value, note_text, "
    "author_member_id, source, basis, recorded_at"
)


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS listing_fact (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            scope_id TEXT NOT NULL,
            listing_id INTEGER NOT NULL,
            mark TEXT NOT NULL CHECK (mark IN ('page','note','looked_up','computed')),
            fact_key TEXT NOT NULL,
            value TEXT NOT NULL,
            note_text TEXT,
            author_member_id TEXT,
            source TEXT,
            basis TEXT,
            recorded_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_listing_fact_file ON listing_fact (scope_id, listing_id)"
    )


def _fact(row) -> Fact:
    basis = [tuple(p) for p in json.loads(row[9])] if row[9] else []
    return Fact(row[0], row[1], row[2], row[3], row[4], row[5], row[6], row[7], row[8], basis, row[10])


def _invalidate(conn: sqlite3.Connection, scope_id: str, listing_id: int, keys: set[str]) -> None:
    """Delete derived facts whose basis names any of ``keys`` (FR14)."""
    if not keys:
        return
    rows = conn.execute(
        "SELECT id, basis FROM listing_fact WHERE scope_id = ? AND listing_id = ? "
        "AND mark IN ('looked_up','computed')",
        (scope_id, listing_id),
    ).fetchall()
    for rid, basis in rows:
        names = {p[0] for p in json.loads(basis)} if basis else set()
        if names & keys:
            conn.execute("DELETE FROM listing_fact WHERE id = ?", (rid,))


def replace_page_facts(
    conn: sqlite3.Connection, scope_id: str, listing_id: int, facts: list[PageFact], read_on: date
) -> None:
    old = {
        k: v
        for k, v in conn.execute(
            "SELECT fact_key, value FROM listing_fact "
            "WHERE scope_id = ? AND listing_id = ? AND mark = 'page'",
            (scope_id, listing_id),
        )
    }
    new: dict[str, str] = {}
    for f in facts:
        new.setdefault(f.key, f.value)
    changed = {k for k in old.keys() | new.keys() if old.get(k) != new.get(k)}
    conn.execute(
        "DELETE FROM listing_fact WHERE scope_id = ? AND listing_id = ? AND mark = 'page'",
        (scope_id, listing_id),
    )
    for k, v in new.items():
        conn.execute(
            "INSERT INTO listing_fact (scope_id, listing_id, mark, fact_key, value, recorded_at) "
            "VALUES (?, ?, 'page', ?, ?, ?)",
            (scope_id, listing_id, k, v, read_on.isoformat()),
        )
    _invalidate(conn, scope_id, listing_id, changed)


def _note_row(conn, scope_id, listing_id, fact_key):
    return conn.execute(
        f"SELECT {_COLUMNS} FROM listing_fact "
        "WHERE scope_id = ? AND listing_id = ? AND mark = 'note' AND fact_key = ?",
        (scope_id, listing_id, fact_key),
    ).fetchone()


def upsert_note(
    conn: sqlite3.Connection, scope_id: str, listing_id: int, fact_key: str, value: str,
    note_text: str, author_member_id: str, on: date,
) -> Fact:
    conn.execute(
        "DELETE FROM listing_fact WHERE scope_id = ? AND listing_id = ? AND mark = 'note' AND fact_key = ?",
        (scope_id, listing_id, fact_key),
    )
    conn.execute(
        "INSERT INTO listing_fact (scope_id, listing_id, mark, fact_key, value, note_text, "
        "author_member_id, recorded_at) VALUES (?, ?, 'note', ?, ?, ?, ?, ?)",
        (scope_id, listing_id, fact_key, value, note_text, author_member_id, on.isoformat()),
    )
    _invalidate(conn, scope_id, listing_id, {fact_key})
    return _fact(_note_row(conn, scope_id, listing_id, fact_key))


def remove_note(conn: sqlite3.Connection, scope_id: str, listing_id: int, fact_key: str) -> bool:
    cur = conn.execute(
        "DELETE FROM listing_fact WHERE scope_id = ? AND listing_id = ? AND mark = 'note' AND fact_key = ?",
        (scope_id, listing_id, fact_key),
    )
    if cur.rowcount:
        _invalidate(conn, scope_id, listing_id, {fact_key})
        return True
    return False


def get_file(conn: sqlite3.Connection, scope_id: str, listing_id: int) -> list[Fact]:
    rows = conn.execute(
        f"SELECT {_COLUMNS} FROM listing_fact WHERE scope_id = ? AND listing_id = ? ORDER BY id",
        (scope_id, listing_id),
    ).fetchall()
    return [_fact(r) for r in rows]


def get_derived(conn: sqlite3.Connection, scope_id: str, listing_id: int, derived_key: str) -> Fact | None:
    row = conn.execute(
        f"SELECT {_COLUMNS} FROM listing_fact WHERE scope_id = ? AND listing_id = ? "
        "AND mark IN ('looked_up','computed') AND fact_key = ? ORDER BY id DESC LIMIT 1",
        (scope_id, listing_id, derived_key),
    ).fetchone()
    return _fact(row) if row else None


def put_derived(
    conn: sqlite3.Connection, scope_id: str, listing_id: int, derived_key: str, value: str,
    mark: str, source: str | None, basis: list[tuple[str, str]], on: date,
) -> Fact:
    if mark not in ("looked_up", "computed"):
        raise ValueError(f"derived fact mark must be looked_up or computed, not {mark!r}")
    conn.execute(
        "DELETE FROM listing_fact WHERE scope_id = ? AND listing_id = ? "
        "AND mark IN ('looked_up','computed') AND fact_key = ?",
        (scope_id, listing_id, derived_key),
    )
    conn.execute(
        "INSERT INTO listing_fact (scope_id, listing_id, mark, fact_key, value, source, basis, recorded_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (scope_id, listing_id, mark, derived_key, value, source,
         json.dumps([list(p) for p in basis]), on.isoformat()),
    )
    return get_derived(conn, scope_id, listing_id, derived_key)


def delete_file(conn: sqlite3.Connection, scope_id: str, listing_id: int) -> None:
    conn.execute(
        "DELETE FROM listing_fact WHERE scope_id = ? AND listing_id = ?", (scope_id, listing_id)
    )
