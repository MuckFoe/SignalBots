"""Trips (spec 013): named groups of tracked listings, per chat (scope_id).

All functions take an open sqlite3 connection (row_factory sqlite3.Row) and the
scope_id; none reaches another chat's rows. A listing with no trip_listings row
is "no trip".
"""
from __future__ import annotations

import json

import sqlite3
from dataclasses import dataclass
from datetime import date, datetime
from typing import Optional, Sequence

_UNSET = object()


@dataclass(frozen=True)
class Trip:
    id: int
    scope_id: str
    name: str
    start_date: Optional[date]
    end_date: Optional[date]
    guests: Optional[int]
    start_address: Optional[str]
    start_geo: Optional[str]
    ended_notified: Optional[date]
    created_at: str


@dataclass(frozen=True)
class TripSummary:
    trip: Trip
    listing_count: int


class NameTaken:
    """Returned when a trip with this name (ignoring case) already exists."""


class Unknown:
    """resolve_trip: no trip of that name in this chat."""


@dataclass(frozen=True)
class Ambiguous:
    trips: list


def name_key(name: str) -> str:
    return " ".join(name.split()).casefold()


def _d(value) -> Optional[str]:
    if value is None:
        return None
    return value.isoformat() if isinstance(value, (date, datetime)) else str(value)


def _pd(value) -> Optional[date]:
    return date.fromisoformat(value) if value else None


def _trip(row: sqlite3.Row) -> Trip:
    return Trip(
        id=row["id"], scope_id=row["scope_id"], name=row["name"],
        start_date=_pd(row["start_date"]), end_date=_pd(row["end_date"]),
        guests=row["guests"], start_address=row["start_address"],
        start_geo=row["start_geo"], ended_notified=_pd(row["ended_notified"]),
        created_at=row["created_at"],
    )


def _get(conn, scope_id: str, trip_id: int) -> Optional[Trip]:
    row = conn.execute(
        "SELECT * FROM trips WHERE id = ? AND scope_id = ?", (trip_id, scope_id)
    ).fetchone()
    return _trip(row) if row else None


def ensure_schema(conn: sqlite3.Connection) -> None:
    """Create the trip tables; idempotent, touches no existing row."""
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS trips (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            scope_id TEXT NOT NULL,
            name TEXT NOT NULL,
            name_key TEXT NOT NULL,
            start_date TEXT,
            end_date TEXT,
            guests INTEGER,
            start_address TEXT,
            start_geo TEXT,
            ended_notified TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (scope_id, name_key),
            CHECK ((start_date IS NULL) = (end_date IS NULL))
        );
        CREATE TABLE IF NOT EXISTS trip_listings (
            scope_id TEXT NOT NULL,
            trip_id INTEGER NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
            listing_id INTEGER NOT NULL REFERENCES listings(id) ON DELETE CASCADE,
            added_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (trip_id, listing_id)
        );
        CREATE TABLE IF NOT EXISTS pending_trip_question (
            scope_id TEXT PRIMARY KEY,
            listing_id INTEGER NOT NULL,
            asked_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS pending_trip_delete (
            scope_id TEXT PRIMARY KEY,
            trip_id INTEGER NOT NULL,
            asked_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS trip_check_state (
            scope_id TEXT NOT NULL,
            listing_id INTEGER NOT NULL REFERENCES listings(id) ON DELETE CASCADE,
            trip_id INTEGER NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
            snapshot_json TEXT NOT NULL,
            drive_minutes INTEGER,
            drive_km REAL,
            last_checked_at TEXT,
            PRIMARY KEY (listing_id, trip_id)
        );
        """
    )
    conn.commit()


def create_trip(conn, scope_id: str, name: str, start: Optional[date] = None,
                end: Optional[date] = None, guests: Optional[int] = None,
                address: Optional[str] = None):
    if (start is None) != (end is None):
        raise ValueError("start and end dates are both set or both empty")
    name = " ".join(name.split())
    key = name_key(name)
    if conn.execute("SELECT 1 FROM trips WHERE scope_id = ? AND name_key = ?",
                    (scope_id, key)).fetchone():
        return NameTaken()
    cur = conn.execute(
        "INSERT INTO trips (scope_id, name, name_key, start_date, end_date, guests, start_address) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (scope_id, name, key, _d(start), _d(end), guests, address),
    )
    conn.commit()
    return _get(conn, scope_id, cur.lastrowid)


def update_trip(conn, scope_id: str, trip_id: int, *, name=_UNSET, dates=_UNSET,
                guests=_UNSET, address=_UNSET):
    """dates is (start, end) or None to clear. Returns the Trip, NameTaken, or None if unknown."""
    trip = _get(conn, scope_id, trip_id)
    if trip is None:
        return None
    sets, params = [], []
    if name is not _UNSET:
        name = " ".join(name.split())
        key = name_key(name)
        if conn.execute("SELECT 1 FROM trips WHERE scope_id = ? AND name_key = ? AND id != ?",
                        (scope_id, key, trip_id)).fetchone():
            return NameTaken()
        sets += ["name = ?", "name_key = ?"]
        params += [name, key]
    if dates is not _UNSET:
        start, end = dates if dates else (None, None)
        if (start is None) != (end is None):
            raise ValueError("start and end dates are both set or both empty")
        sets += ["start_date = ?", "end_date = ?", "ended_notified = NULL"]
        params += [_d(start), _d(end)]
    if guests is not _UNSET:
        sets.append("guests = ?")
        params.append(guests)
    if address is not _UNSET:
        sets += ["start_address = ?", "start_geo = NULL"]
        params.append(address)
    if sets:
        conn.execute(f"UPDATE trips SET {', '.join(sets)} WHERE id = ? AND scope_id = ?",
                     (*params, trip_id, scope_id))
        conn.commit()
    return _get(conn, scope_id, trip_id)


def delete_trip(conn, scope_id: str, trip_id: int) -> list:
    """Delete the trip and its links; return listing ids now in no trip."""
    if _get(conn, scope_id, trip_id) is None:
        return []
    ids = [r[0] for r in conn.execute(
        "SELECT listing_id FROM trip_listings WHERE trip_id = ? AND scope_id = ? ORDER BY listing_id",
        (trip_id, scope_id))]
    conn.execute("DELETE FROM trip_listings WHERE trip_id = ?", (trip_id,))
    conn.execute("DELETE FROM trip_check_state WHERE trip_id = ?", (trip_id,))
    conn.execute("DELETE FROM trips WHERE id = ? AND scope_id = ?", (trip_id, scope_id))
    orphans = [i for i in ids if not conn.execute(
        "SELECT 1 FROM trip_listings WHERE listing_id = ?", (i,)).fetchone()]
    conn.commit()
    return orphans


def list_trips(conn, scope_id: str) -> list:
    rows = conn.execute(
        "SELECT t.*, (SELECT COUNT(*) FROM trip_listings l WHERE l.trip_id = t.id) AS n "
        "FROM trips t WHERE t.scope_id = ? ORDER BY t.created_at, t.id", (scope_id,)).fetchall()
    return [TripSummary(_trip(r), r["n"]) for r in rows]


def has_trips(conn, scope_id: str) -> bool:
    return conn.execute("SELECT 1 FROM trips WHERE scope_id = ? LIMIT 1", (scope_id,)).fetchone() is not None


def _own_listing(conn, scope_id: str, listing_id: int) -> bool:
    return conn.execute("SELECT 1 FROM listings WHERE id = ? AND scope_id = ?",
                        (listing_id, scope_id)).fetchone() is not None


def add_to_trips(conn, scope_id: str, listing_id: int, trip_ids: Sequence[int]) -> None:
    if not _own_listing(conn, scope_id, listing_id):
        return
    for tid in trip_ids:
        if _get(conn, scope_id, tid) is None:
            continue
        conn.execute("INSERT OR IGNORE INTO trip_listings (scope_id, trip_id, listing_id) VALUES (?, ?, ?)",
                     (scope_id, tid, listing_id))
    conn.commit()


def remove_from_trip(conn, scope_id: str, listing_id: int, trip_id: int) -> None:
    conn.execute("DELETE FROM trip_listings WHERE scope_id = ? AND trip_id = ? AND listing_id = ?",
                 (scope_id, trip_id, listing_id))
    conn.commit()


def move_between(conn, scope_id: str, listing_id: int, from_id: int, to_id: int) -> bool:
    """Take a listing out of one trip and put it into another, in one transaction.
    False (and nothing changed) when the listing is not in the source trip, or
    the listing or either trip is not this chat's. The listing's other trips stay."""
    if not _own_listing(conn, scope_id, listing_id) or _get(conn, scope_id, to_id) is None:
        return False
    if conn.execute("SELECT 1 FROM trip_listings WHERE scope_id = ? AND trip_id = ? AND listing_id = ?",
                    (scope_id, from_id, listing_id)).fetchone() is None:
        return False
    with conn:
        conn.execute("INSERT OR IGNORE INTO trip_listings (scope_id, trip_id, listing_id) VALUES (?, ?, ?)",
                     (scope_id, to_id, listing_id))
        if from_id != to_id:
            conn.execute("DELETE FROM trip_listings WHERE scope_id = ? AND trip_id = ? AND listing_id = ?",
                         (scope_id, from_id, listing_id))
    return True


def trips_of(conn, scope_id: str, listing_id: int) -> list:
    rows = conn.execute(
        "SELECT t.* FROM trips t JOIN trip_listings l ON l.trip_id = t.id "
        "WHERE l.scope_id = ? AND t.scope_id = ? AND l.listing_id = ? ORDER BY t.created_at, t.id",
        (scope_id, scope_id, listing_id)).fetchall()
    return [_trip(r) for r in rows]


def listings_of(conn, scope_id: str, trip_id: int) -> list:
    return [r[0] for r in conn.execute(
        "SELECT listing_id FROM trip_listings WHERE scope_id = ? AND trip_id = ? ORDER BY added_at, listing_id",
        (scope_id, trip_id))]


def resolve_trip(conn, scope_id: str, text: str):
    row = conn.execute("SELECT * FROM trips WHERE scope_id = ? AND name_key = ?",
                       (scope_id, name_key(text))).fetchone()
    return _trip(row) if row else Unknown()


# pending rows ---------------------------------------------------------------

def set_pending_question(conn, scope_id: str, listing_id: int, asked_at: str) -> None:
    conn.execute("INSERT OR REPLACE INTO pending_trip_question (scope_id, listing_id, asked_at) VALUES (?, ?, ?)",
                 (scope_id, listing_id, asked_at))
    conn.commit()


def get_pending_question(conn, scope_id: str):
    r = conn.execute("SELECT listing_id, asked_at FROM pending_trip_question WHERE scope_id = ?",
                     (scope_id,)).fetchone()
    return (r[0], r[1]) if r else None


def clear_pending_question(conn, scope_id: str) -> None:
    conn.execute("DELETE FROM pending_trip_question WHERE scope_id = ?", (scope_id,))
    conn.commit()


def set_pending_delete(conn, scope_id: str, trip_id: int, asked_at: str) -> None:
    conn.execute("INSERT OR REPLACE INTO pending_trip_delete (scope_id, trip_id, asked_at) VALUES (?, ?, ?)",
                 (scope_id, trip_id, asked_at))
    conn.commit()


def get_pending_delete(conn, scope_id: str):
    r = conn.execute("SELECT trip_id, asked_at FROM pending_trip_delete WHERE scope_id = ?",
                     (scope_id,)).fetchone()
    return (r[0], r[1]) if r else None


def clear_pending_delete(conn, scope_id: str) -> None:
    conn.execute("DELETE FROM pending_trip_delete WHERE scope_id = ?", (scope_id,))
    conn.commit()


def get_check_state(conn, listing_id: int, trip_id: int) -> Optional[dict]:
    """The stored tracked values of one trip target, plus drive_minutes/km and last_checked_at."""
    row = conn.execute("SELECT * FROM trip_check_state WHERE listing_id = ? AND trip_id = ?",
                       (listing_id, trip_id)).fetchone()
    if row is None:
        return None
    state = json.loads(row["snapshot_json"])
    state.update(drive_minutes=row["drive_minutes"], drive_km=row["drive_km"],
                 last_checked_at=row["last_checked_at"])
    return state


def save_check_state(conn, scope_id: str, listing_id: int, trip_id: int, snapshot: dict,
                     drive_minutes, drive_km, checked_at: str) -> None:
    conn.execute(
        "INSERT INTO trip_check_state (scope_id, listing_id, trip_id, snapshot_json, drive_minutes, "
        "drive_km, last_checked_at) VALUES (?,?,?,?,?,?,?) "
        "ON CONFLICT(listing_id, trip_id) DO UPDATE SET snapshot_json = excluded.snapshot_json, "
        "drive_minutes = excluded.drive_minutes, drive_km = excluded.drive_km, "
        "last_checked_at = excluded.last_checked_at",
        (scope_id, listing_id, trip_id, json.dumps(snapshot), drive_minutes, drive_km, checked_at))
    conn.commit()
