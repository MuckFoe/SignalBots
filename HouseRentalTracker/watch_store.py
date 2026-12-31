"""Rough watches, calendars and stay changes (spec 011, task 5; plan "Data model").

A rough watch is a `listings` row with `kind = 'rough'`: `check_in` / `check_out` hold the first
and last day of the period, `lengths` the wanted nights ("4,7"). Its stays are worked out by
`period.stays_for`, never stored on their own. A stay's state is its `page_answers` row (link,
check-in, nights, guests), shared by every chat that watches it.

`calendars` keeps the last calendar the page reader returned per rental and guest count, so a
watch added later is answered without a new load. `stay_changes` holds, per listing, the changes
still to be told to its chat (FR8-FR10).
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from typing import Iterable

KINDS = ("exact", "rough")


def _iso(moment: datetime) -> str:
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds")


def _ensure_column(conn: sqlite3.Connection, table: str, column: str, definition: str) -> None:
    if column not in {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def ensure_schema(conn: sqlite3.Connection) -> None:
    """Idempotent; existing rows keep their values (exact watches, price not estimated)."""
    for column, definition in (("kind", "TEXT NOT NULL DEFAULT 'exact'"), ("lengths", "TEXT NOT NULL DEFAULT ''"),
                               ("baseline_at", "TEXT"), ("failed_days", "INTEGER NOT NULL DEFAULT 0"),
                               ("last_failed_day", "TEXT"), ("unreadable_told", "INTEGER NOT NULL DEFAULT 0"),
                               ("ended_at", "TEXT")):
        _ensure_column(conn, "listings", column, definition)
    for column, definition in (("kind", "TEXT NOT NULL DEFAULT 'exact'"), ("lengths", "TEXT NOT NULL DEFAULT ''")):
        _ensure_column(conn, "pending_listing_adds", column, definition)
    for column, definition in (("price_estimated", "INTEGER NOT NULL DEFAULT 0"),
                               ("tries", "INTEGER NOT NULL DEFAULT 0")):
        _ensure_column(conn, "page_answers", column, definition)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS calendars (
            url TEXT NOT NULL,
            guests INTEGER NOT NULL,
            day TEXT NOT NULL,
            state TEXT NOT NULL,
            selectable INTEGER NOT NULL,
            price REAL,
            read_at TEXT NOT NULL,
            PRIMARY KEY (url, guests, day)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS stay_changes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,  -- ids never given out again, so a restore can't collide
            listing_id INTEGER NOT NULL,
            check_in TEXT NOT NULL,
            nights INTEGER NOT NULL,
            new_state TEXT NOT NULL,
            total_price REAL,
            price_estimated INTEGER NOT NULL DEFAULT 0,
            seen_at TEXT NOT NULL,
            sent_at TEXT
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS stay_changes_listing ON stay_changes (listing_id, sent_at)")


# --- rough watches -----------------------------------------------------------------------------


def lengths_text(lengths: Iterable[int]) -> str:
    return ",".join(str(int(n)) for n in sorted(set(lengths)))


def parse_lengths(text: str | None) -> tuple[int, ...]:
    return tuple(int(part) for part in (text or "").split(",") if part.strip().isdigit())


def make_rough(conn: sqlite3.Connection, listing_id: int, lengths: Iterable[int]) -> None:
    """Turns a just-added listing into a rough watch (its check-in/check-out are the period)."""
    text = lengths_text(lengths)
    if not text:
        raise ValueError("a rough watch needs at least one length")
    conn.execute("UPDATE listings SET kind = 'rough', lengths = ? WHERE id = ?", (text, listing_id))


# --- calendars ---------------------------------------------------------------------------------


def save_calendar(conn: sqlite3.Connection, url: str, guests: int, days: list[dict], read_at: datetime) -> None:
    """Replaces the rental's earlier calendar for this guest count. An empty list keeps the old one."""
    rows = [(url, guests, day["date"], day["state"], 1 if day.get("selectable") else 0, day.get("price"),
             _iso(read_at)) for day in days if day.get("date") and day.get("state")]
    if not rows:
        return
    conn.execute("DELETE FROM calendars WHERE url = ? AND guests = ?", (url, guests))
    conn.executemany("INSERT OR REPLACE INTO calendars VALUES (?, ?, ?, ?, ?, ?, ?)", rows)


def get_calendar(conn: sqlite3.Connection, url: str, guests: int) -> tuple[list[dict], str | None]:
    """(days in date order, read_at), in the page reader's shape; ([], None) when never read."""
    rows = conn.execute(
        "SELECT day, state, selectable, price, read_at FROM calendars WHERE url = ? AND guests = ? ORDER BY day",
        (url, guests)).fetchall()
    days = [{"date": r[0], "state": r[1], "selectable": bool(r[2]), "price": r[3]} for r in rows]
    return days, (rows[0][4] if rows else None)


# --- stay changes ------------------------------------------------------------------------------


def add_change(conn: sqlite3.Connection, listing_id: int, check_in: str, nights: int, new_state: str,
               total_price: float | None, price_estimated: bool, seen_at: datetime) -> None:
    conn.execute(
        "INSERT INTO stay_changes (listing_id, check_in, nights, new_state, total_price, price_estimated, seen_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (listing_id, check_in, nights, new_state, total_price, 1 if price_estimated else 0, _iso(seen_at)))


def unsent_changes(conn: sqlite3.Connection, listing_id: int) -> list[dict]:
    cursor = conn.execute("SELECT * FROM stay_changes WHERE listing_id = ? AND sent_at IS NULL ORDER BY id",
                          (listing_id,))
    names = [column[0] for column in cursor.description]
    return [dict(zip(names, row)) for row in cursor.fetchall()]


def mark_sent(conn: sqlite3.Connection, change_ids: Iterable[int], sent_at: datetime) -> None:
    conn.executemany("UPDATE stay_changes SET sent_at = ? WHERE id = ?", [(_iso(sent_at), i) for i in change_ids])


def drop_changes(conn: sqlite3.Connection, change_ids: Iterable[int]) -> None:
    """A stay that changed back before sending: both rows go (plan "Sending")."""
    conn.executemany("DELETE FROM stay_changes WHERE id = ?", [(i,) for i in change_ids])


# --- removing ----------------------------------------------------------------------------------


def forget_listing(conn: sqlite3.Connection, listing_id: int, url: str) -> None:
    """Called before the listing row is deleted. A rental's answers and calendars stay while
    another listing still watches the same link, and go with the last one (FR16)."""
    conn.execute("DELETE FROM stay_changes WHERE listing_id = ?", (listing_id,))
    still_watched = conn.execute("SELECT 1 FROM listings WHERE url = ? AND id != ? LIMIT 1",
                                 (url, listing_id)).fetchone()
    if not still_watched:
        conn.execute("DELETE FROM page_answers WHERE url = ?", (url,))
        conn.execute("DELETE FROM calendars WHERE url = ?", (url,))
