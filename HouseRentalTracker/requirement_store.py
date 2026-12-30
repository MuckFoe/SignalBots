"""Trip requirements (spec 014 FR2-FR4, FR6) and the last result per house.

Requirements belong to one trip in one chat (scope_id). The name is kept as the
member wrote it and matched by ``trip_store.name_key``; the same name replaces
the old condition (FR3). The guest requirement (FR6) is never a row: it is
derived from ``trips.guests`` each time, so it follows the guest count and
cannot be removed on its own. Results are keyed ``req:<id>`` or ``guests``.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Optional

import requirement_parse
import trip_store
from requirement_parse import Condition

GUESTS_KEY = "guests"


@dataclass(frozen=True)
class Requirement:
    id: int            # 0 for the built-in guest requirement
    trip_id: int
    name: str
    cond: Condition


def ensure_schema(conn: sqlite3.Connection) -> None:
    """Create both tables; idempotent, touches no existing row."""
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS trip_requirement (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            scope_id TEXT NOT NULL,
            trip_id INTEGER NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
            name TEXT NOT NULL,
            name_key TEXT NOT NULL,
            kind TEXT NOT NULL CHECK (kind IN ('yes_no','number','text')),
            subject TEXT NOT NULL,
            op TEXT,
            number REAL,
            unit TEXT,
            wanted INTEGER,
            text TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (trip_id, name_key)
        );
        CREATE TABLE IF NOT EXISTS trip_requirement_result (
            scope_id TEXT NOT NULL,
            trip_id INTEGER NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
            listing_id INTEGER NOT NULL REFERENCES listings(id) ON DELETE CASCADE,
            req_key TEXT NOT NULL,
            result TEXT NOT NULL CHECK (result IN ('met','not_met','unknown')),
            fact_value TEXT,
            checked_at TEXT NOT NULL,
            PRIMARY KEY (trip_id, listing_id, req_key)
        );
        """
    )
    conn.commit()


def _req(row) -> Requirement:
    wanted = row["wanted"]
    return Requirement(
        id=row["id"], trip_id=row["trip_id"], name=row["name"],
        cond=Condition(kind=row["kind"], subject=row["subject"], op=row["op"], number=row["number"],
                       unit=row["unit"], wanted=None if wanted is None else bool(wanted), text=row["text"]),
    )


def _find(conn, scope_id: str, trip_id: int, key: str) -> Optional[Requirement]:
    row = conn.execute(
        "SELECT * FROM trip_requirement WHERE scope_id = ? AND trip_id = ? AND name_key = ?",
        (scope_id, trip_id, key),
    ).fetchone()
    return _req(row) if row else None


def put(conn, scope_id: str, trip_id: int, name: str, cond: Condition):
    """Add or replace (same name) a requirement; return ``(new, replaced)``."""
    name = " ".join(name.split())
    key = trip_store.name_key(name)
    old = _find(conn, scope_id, trip_id, key)
    wanted = None if cond.wanted is None else int(cond.wanted)
    values = (cond.kind, cond.subject, cond.op, cond.number, cond.unit, wanted, cond.text)
    if old:
        conn.execute(
            "UPDATE trip_requirement SET name = ?, kind = ?, subject = ?, op = ?, number = ?, unit = ?, "
            "wanted = ?, text = ? WHERE id = ?",
            (name, *values, old.id),
        )
    else:
        conn.execute(
            "INSERT INTO trip_requirement (scope_id, trip_id, name, name_key, kind, subject, op, number, "
            "unit, wanted, text) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (scope_id, trip_id, name, key, *values),
        )
    conn.commit()
    return _find(conn, scope_id, trip_id, key), old


def _subject_of(name: str, lang: str) -> Optional[str]:
    """The subject a bare name refers to ("stairs" -> amenity:stairs, "Schlafzimmer" -> bedrooms)."""
    cond = requirement_parse.parse_condition(name, None, lang)
    if isinstance(cond, Condition):
        return None if cond.kind == "text" else cond.subject
    if isinstance(cond, requirement_parse.Unreadable):
        # A numeric subject with no number ("bedrooms") reads as unreadable.
        text = " ".join(name.lower().split())
        for subject, rx in requirement_parse._NUMBER_SUBJECTS:
            if rx.search(text):
                return subject
    return None


def remove(conn, scope_id: str, trip_id: int, name: str, lang: str = "en") -> bool:
    """Remove the requirement of that name, or else the one on that subject (FR4).

    False (nothing changed) when there is none, or several on that subject.
    Free-text requirements match only by name.
    """
    old = _find(conn, scope_id, trip_id, trip_store.name_key(name))
    if old is None:
        subject = _subject_of(name, lang)
        if subject is None:
            return False
        same = [r for r in of_trip(conn, scope_id, trip_id) if r.cond.kind != "text" and r.cond.subject == subject]
        if len(same) != 1:
            return False
        old = same[0]
    conn.execute("DELETE FROM trip_requirement WHERE id = ?", (old.id,))
    conn.execute("DELETE FROM trip_requirement_result WHERE trip_id = ? AND req_key = ?",
                 (trip_id, f"req:{old.id}"))
    conn.commit()
    return True


def of_trip(conn, scope_id: str, trip_id: int) -> list:
    rows = conn.execute(
        "SELECT * FROM trip_requirement WHERE scope_id = ? AND trip_id = ? ORDER BY id",
        (scope_id, trip_id),
    ).fetchall()
    return [_req(r) for r in rows]


def effective(conn, scope_id: str, trip) -> list:
    """The trip's requirements, with the built-in guest one first when it has a guest count (FR6)."""
    row = conn.execute("SELECT guests FROM trips WHERE id = ? AND scope_id = ?", (trip.id, scope_id)).fetchone()
    reqs = of_trip(conn, scope_id, trip.id)
    if row and row[0]:
        guests = Requirement(0, trip.id, GUESTS_KEY,
                             Condition(kind="number", subject="guests", op=">=", number=float(row[0])))
        reqs.insert(0, guests)
    return reqs


def get_results(conn, scope_id: str, trip_id: int, listing_id: int) -> dict:
    rows = conn.execute(
        "SELECT req_key, result, fact_value FROM trip_requirement_result "
        "WHERE scope_id = ? AND trip_id = ? AND listing_id = ?",
        (scope_id, trip_id, listing_id),
    ).fetchall()
    return {r[0]: (r[1], r[2]) for r in rows}


def save_results(conn, scope_id: str, trip_id: int, listing_id: int, results: dict, at: str) -> None:
    """Store the given results (``req_key -> (result, fact_value)``), replacing those keys."""
    conn.executemany(
        "INSERT OR REPLACE INTO trip_requirement_result "
        "(scope_id, trip_id, listing_id, req_key, result, fact_value, checked_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        [(scope_id, trip_id, listing_id, k, res, value, at) for k, (res, value) in results.items()],
    )
    conn.commit()
