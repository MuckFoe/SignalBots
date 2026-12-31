from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any, List, Optional
from zoneinfo import ZoneInfo

from scrape_types import NOTIFY_CHANGE_FIELDS, TRACKED_FIELDS, ScrapeResult
from dialogue_utils import STALE_STEP, dialogue_ttl_minutes, is_dialogue_stale
import listing_facts
import page_store
import requirement_llm
import requirement_store
import scope_backup
import scope_migration
import trip_store
import watch_store

_IN_SCOPE = "scope_id = ?"

BERLIN = ZoneInfo("Europe/Berlin")
READS_KEEP_DAYS = 30
SITE_STATE_FIELDS = ("tier3_until", "stopped_day", "paused_at", "paused_note", "resumed_at")


def _utc_iso(moment: datetime | None) -> str | None:
    """`reads` times are UTC ISO strings, so they sort and compare as text. Naive means UTC."""
    if moment is None:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds")


# bot_state key prefix: when the chat's data last came back from a backup (spec 016 FR21).
RESTORED_AT = "restored_at"


def _berlin_day_bounds(day: date) -> tuple[str, str]:
    start = datetime.combine(day, time(), tzinfo=BERLIN)
    end = datetime.combine(day + timedelta(days=1), time(), tzinfo=BERLIN)
    return _utc_iso(start), _utc_iso(end)

# No member names are kept here, so nothing can be claimed after a move; the
# person completing the move becomes admin of the new group.
MIGRATION = scope_migration.MigrationSpec(
    scope_tables=("chat_admins", "chat_settings", "command_usage", "custom_hosts", "listing_fact", "listings",
                  "listing_page", "requirement_page_answer", "trip_check_state", "trip_listings",
                  "trip_requirement", "trip_requirement_result", "trips"),
    transient_tables=("pending_add_trips", "pending_listing_adds", "pending_trip_delete", "pending_trip_question"),
    person_columns=(
        ("chat_admins", "sender", _IN_SCOPE),
        ("command_usage", "sender", _IN_SCOPE),
        ("listings", "added_by", _IN_SCOPE),
        ("listing_fact", "author_member_id", _IN_SCOPE),
    ),
    scoped_state_keys=(RESTORED_AT,),
)


def _clear_shared_rows(conn: sqlite3.Connection, scope_id: str) -> None:
    # The page cache is shared: only what another chat tracks stays. Answers and
    # changes of listings that are already gone (a late poll can still write
    # them) no longer say whose they were, so they go with the next deletion.
    others = "FROM listings WHERE scope_id != ?"
    for table in ("page_answers", "calendars"):
        conn.execute(f"DELETE FROM {table} WHERE url NOT IN (SELECT url {others})", (scope_id,))
    conn.execute("UPDATE page_answers SET asked_scope = NULL, asked_at = NULL WHERE asked_scope = ?", (scope_id,))
    # The reads themselves stay: they count towards every chat's load limits.
    conn.execute(f"UPDATE reads SET listing_id = NULL WHERE listing_id NOT IN (SELECT id {others})", (scope_id,))
    for table in ("listing_changes", "stay_changes"):
        conn.execute(f"DELETE FROM {table} WHERE listing_id NOT IN (SELECT id FROM listings)")


def _settle_restored_chat(conn: sqlite3.Connection, scope_id: str, now: datetime) -> None:
    """After a restore: nothing that fell into the time the chat was deleted is announced.

    Prices and requirement results are held back by the checks themselves, with
    Storage.read_before_restore. Runs inside the import's transaction, also for a
    dry run, and must not commit.
    """
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    conn.execute(
        "INSERT INTO bot_state (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = datetime('now')",
        (f"{RESTORED_AT}:{scope_id}", _utc_iso(now)),
    )
    today = now.astimezone().date().isoformat()  # the server's day, as in app._announce_ended_trips
    conn.execute(
        "UPDATE trips SET ended_notified = ? WHERE scope_id = ? AND end_date < ? AND ended_notified IS NULL",
        (today, scope_id, today),
    )
    for (listing_id,) in conn.execute("SELECT id FROM listings WHERE scope_id = ?", (scope_id,)).fetchall():
        watch_store.mark_sent(conn, [change["id"] for change in watch_store.unsent_changes(conn, listing_id)], now)


BACKUP = scope_backup.BackupSpec(
    version=1,
    migration=MIGRATION,
    children=tuple(
        (table, "listing_id IN (SELECT id FROM listings WHERE scope_id = ?)")
        for table in ("listing_changes", "stay_changes")
    ),
    unscoped=("calendars", "page_answers", "reads", "site_state"),
    summary=(
        ("listings", "listings", "Unterkünfte"),
        ("trips", "trips", "Reisen"),
        ("trip_requirement", "requirements", "Anforderungen"),
        ("listing_fact", "listing details", "Angaben zu Unterkünften"),
    ),
    cleanup=_clear_shared_rows,
    after_import=_settle_restored_chat,
)


class Storage:
    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def move_scope(self, old_scope: str, new_scope: str, old_group_id: str | None, new_group_id: str | None) -> None:
        with self._connect() as conn:
            scope_migration.move_scope(conn, MIGRATION, old_scope, new_scope, old_group_id, new_group_id)
            conn.commit()

    def migration_members(self, scope_id: str) -> list[dict]:
        with self._connect() as conn:
            return scope_migration.list_members(conn, MIGRATION, scope_id)

    def merge_member(self, scope_id: str, old_sender: str, new_sender: str) -> None:
        with self._connect() as conn:
            scope_migration.merge_member(conn, MIGRATION, scope_id, old_sender, new_sender)
            conn.commit()

    def backup_count(self, scope_id: str, group_id: str | None) -> dict[str, int]:
        with self._connect() as conn:
            return scope_backup.count(conn, BACKUP, scope_id, group_id)

    def backup_export(self, scope_id: str, group_id: str | None) -> dict:
        with self._connect() as conn:
            return scope_backup.export(conn, BACKUP, scope_id, group_id)

    def backup_delete(self, scope_id: str, group_id: str | None, digest: str | None) -> None:
        with self._connect() as conn:
            scope_backup.delete(conn, BACKUP, scope_id, group_id, digest)
            conn.commit()

    def backup_import(
        self, part: dict, from_scope: str, to_scope: str, to_group_id: str | None, now: datetime, dry_run: bool = False
    ) -> dict:
        with self._connect() as conn:
            counts = scope_backup.load(conn, BACKUP, part, from_scope, to_scope, to_group_id, now)
            members = scope_migration.list_members(conn, MIGRATION, to_scope)
            if dry_run:
                conn.rollback()
            else:
                conn.commit()
        return {"counts": counts, "members": members}

    def read_before_restore(self, scope_id: str, read_at: str | None) -> bool:
        """Whether a value is from before the chat's data was restored (ISO time, UTC unless it says otherwise)."""
        with self._connect() as conn:
            row = conn.execute("SELECT value FROM bot_state WHERE key = ?", (f"{RESTORED_AT}:{scope_id}",)).fetchone()
        if row is None or not read_at:
            return False
        return _utc_iso(datetime.fromisoformat(read_at)) < row["value"]

    def is_admin(self, scope_id: str, sender: str) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM chat_admins WHERE scope_id = ? AND sender = ?",
                (scope_id, sender),
            ).fetchone()
        return row is not None

    def _ensure_column(self, conn: sqlite3.Connection, table: str, column: str, definition: str) -> None:
        columns = conn.execute(f"PRAGMA table_info({table})").fetchall()
        existing = {row["name"] for row in columns}
        if column not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS chat_settings (
                    scope_id TEXT PRIMARY KEY,
                    language TEXT NOT NULL DEFAULT 'en',
                    drive_origin_name TEXT NOT NULL DEFAULT 'Stuttgart',
                    drive_origin_lat REAL NOT NULL DEFAULT 48.7758,
                    drive_origin_lon REAL NOT NULL DEFAULT 9.1829,
                    bot_id TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS chat_admins (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    scope_id TEXT NOT NULL,
                    sender TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT (datetime('now')),
                    UNIQUE(scope_id, sender)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS contacts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    number TEXT NOT NULL UNIQUE,
                    created_at TEXT NOT NULL DEFAULT (datetime('now'))
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS chat_groups (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    group_id TEXT NOT NULL UNIQUE,
                    created_at TEXT NOT NULL DEFAULT (datetime('now'))
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS custom_hosts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    scope_id TEXT NOT NULL,
                    host_pattern TEXT NOT NULL,
                    adapter_id TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT (datetime('now')),
                    UNIQUE(scope_id, host_pattern)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS listings (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    scope_id TEXT NOT NULL,
                    label TEXT NOT NULL,
                    url TEXT NOT NULL,
                    adapter_id TEXT NOT NULL,
                    check_in TEXT NOT NULL,
                    check_out TEXT NOT NULL,
                    guests INTEGER NOT NULL DEFAULT 2,
                    available INTEGER,
                    price_per_night REAL,
                    total_price REAL,
                    currency TEXT NOT NULL DEFAULT 'EUR',
                    title TEXT,
                    location_name TEXT,
                    lat REAL,
                    lon REAL,
                    drive_minutes INTEGER,
                    drive_km REAL,
                    guests_max INTEGER,
                    bedrooms INTEGER,
                    bathrooms REAL,
                    rating REAL,
                    review_count INTEGER,
                    min_nights INTEGER,
                    cleaning_fee REAL,
                    pets_allowed INTEGER,
                    property_type TEXT,
                    scrape_error TEXT,
                    last_checked_at TEXT,
                    last_changed_at TEXT,
                    created_at TEXT NOT NULL DEFAULT (datetime('now')),
                    UNIQUE(scope_id, label)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS listing_changes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    listing_id INTEGER NOT NULL,
                    changed_at TEXT NOT NULL DEFAULT (datetime('now')),
                    snapshot_json TEXT NOT NULL,
                    FOREIGN KEY(listing_id) REFERENCES listings(id)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS pending_listing_adds (
                    scope_id TEXT NOT NULL,
                    requested_by TEXT NOT NULL,
                    step TEXT NOT NULL,
                    url TEXT NOT NULL DEFAULT '',
                    label TEXT NOT NULL DEFAULT '',
                    check_in TEXT NOT NULL DEFAULT '',
                    check_out TEXT NOT NULL DEFAULT '',
                    guests INTEGER NOT NULL DEFAULT 2,
                    adapter_id TEXT NOT NULL DEFAULT '',
                    expires_at TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT (datetime('now')),
                    PRIMARY KEY(scope_id, requested_by)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS bot_state (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS command_usage (
                    scope_id TEXT NOT NULL,
                    sender TEXT NOT NULL,
                    command_key TEXT NOT NULL,
                    usage_count INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
                    PRIMARY KEY(scope_id, sender, command_key)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS reads (
                    id INTEGER PRIMARY KEY,
                    at TEXT NOT NULL,
                    site TEXT NOT NULL,
                    listing_id INTEGER,
                    check_in TEXT,
                    nights INTEGER,
                    tier INTEGER,
                    loaded INTEGER NOT NULL DEFAULT 0,
                    outcome TEXT NOT NULL,
                    not_before TEXT,
                    on_demand INTEGER NOT NULL DEFAULT 0
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS reads_site_at ON reads (site, at)")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS site_state (
                    site TEXT PRIMARY KEY,
                    tier3_until TEXT,
                    stopped_day TEXT,
                    paused_at TEXT,
                    paused_note TEXT,
                    resumed_at TEXT
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS page_answers (
                    url TEXT NOT NULL,
                    check_in TEXT NOT NULL,
                    nights INTEGER NOT NULL,
                    guests INTEGER NOT NULL,
                    state TEXT,
                    total_price REAL,
                    currency TEXT,
                    facts TEXT,
                    read_at TEXT,
                    asked_scope TEXT,
                    asked_at TEXT,
                    PRIMARY KEY (url, check_in, nights, guests)
                )
                """
            )
            self._ensure_column(conn, "listings", "added_by", "TEXT NOT NULL DEFAULT ''")
            self._ensure_column(conn, "listings", "failed_reads", "INTEGER NOT NULL DEFAULT 0")
            self._ensure_dialogue_columns(conn, "pending_listing_adds")
            listing_facts.ensure_schema(conn)
            trip_store.ensure_schema(conn)
            requirement_store.ensure_schema(conn)
            page_store.ensure_schema(conn)
            watch_store.ensure_schema(conn)
            requirement_llm.ensure_schema(conn)
            conn.execute(
                "CREATE TABLE IF NOT EXISTS pending_add_trips ("
                "scope_id TEXT NOT NULL, sender TEXT NOT NULL, trip_ids TEXT NOT NULL, "
                "PRIMARY KEY(scope_id, sender))"
            )
            self._drop_searched_guest_counts(conn)
            conn.commit()

    _CAPACITY_FIX_KEY = "fix:capacity_was_search_guests"

    def _drop_searched_guest_counts(self, conn: sqlite3.Connection) -> None:
        """Once: forget every house capacity read before 2026-12-30 (spec 007 FR4).

        The scrapers stored the searched guest count as the house's capacity, so
        "max_guests" in the listing file said whatever the chat asked for. The real
        capacity comes back at the next read of a page that states it.
        """
        listing_facts.ensure_schema(conn)
        if conn.execute("SELECT 1 FROM bot_state WHERE key = ?", (self._CAPACITY_FIX_KEY,)).fetchone():
            return
        rows = conn.execute(
            "SELECT DISTINCT scope_id, listing_id FROM listing_fact WHERE mark = 'page' AND fact_key = 'max_guests'"
        ).fetchall()
        conn.execute("DELETE FROM listing_fact WHERE mark = 'page' AND fact_key = 'max_guests'")
        for row in rows:
            listing_facts._invalidate(conn, row["scope_id"], row["listing_id"], {"max_guests"})
        conn.execute("UPDATE listings SET guests_max = NULL")
        conn.execute(
            "INSERT INTO bot_state (key, value, updated_at) VALUES (?, ?, datetime('now'))",
            (self._CAPACITY_FIX_KEY, str(len(rows))),
        )

    def _ensure_dialogue_columns(self, conn: sqlite3.Connection, table: str) -> None:
        self._ensure_column(conn, table, "last_activity_at", "TEXT NOT NULL DEFAULT (datetime('now'))")
        self._ensure_column(conn, table, "previous_step", "TEXT NOT NULL DEFAULT ''")

    def _dialogue_ttl(self) -> int:
        return dialogue_ttl_minutes()

    def _prepare_dialogue_row(
        self,
        conn: sqlite3.Connection,
        table: str,
        scope_id: str,
        requested_by: str,
        row: sqlite3.Row | None,
        step_column: str = "step",
    ) -> sqlite3.Row | None:
        if row is None:
            return None
        expires_at = row["expires_at"] if "expires_at" in row.keys() else None
        if expires_at and conn.execute(
            "SELECT datetime(?) < datetime('now') AS expired",
            (expires_at,),
        ).fetchone()["expired"]:
            conn.execute(
                f"DELETE FROM {table} WHERE scope_id = ? AND requested_by = ?",
                (scope_id, requested_by),
            )
            conn.commit()
            return None
        last_activity = row["last_activity_at"] if "last_activity_at" in row.keys() else None
        current_step = row[step_column] if step_column in row.keys() else ""
        if current_step != STALE_STEP and is_dialogue_stale(last_activity):
            conn.execute(
                f"""
                UPDATE {table}
                SET {step_column} = ?, previous_step = ?, last_activity_at = datetime('now')
                WHERE scope_id = ? AND requested_by = ?
                """,
                (STALE_STEP, current_step or "", scope_id, requested_by),
            )
            conn.commit()
            return conn.execute(
                f"SELECT * FROM {table} WHERE scope_id = ? AND requested_by = ?",
                (scope_id, requested_by),
            ).fetchone()
        return row

    def restore_dialogue_step(self, table: str, scope_id: str, requested_by: str, step_column: str = "step") -> str:
        with self._connect() as conn:
            row = conn.execute(
                f"SELECT previous_step FROM {table} WHERE scope_id = ? AND requested_by = ?",
                (scope_id, requested_by),
            ).fetchone()
            previous = row["previous_step"] if row else ""
            conn.execute(
                f"""
                UPDATE {table}
                SET {step_column} = ?,
                    previous_step = '',
                    last_activity_at = datetime('now'),
                    expires_at = datetime('now', '+' || ? || ' minutes')
                WHERE scope_id = ? AND requested_by = ?
                """,
                (previous, self._dialogue_ttl(), scope_id, requested_by),
            )
            conn.commit()
        return previous

    def bump_command_usage(self, scope_id: str, sender: str, command_key: str) -> int:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO command_usage (scope_id, sender, command_key, usage_count)
                VALUES (?, ?, ?, 1)
                ON CONFLICT(scope_id, sender, command_key) DO UPDATE SET
                    usage_count = usage_count + 1,
                    updated_at = datetime('now')
                """,
                (scope_id, sender, command_key),
            )
            conn.commit()
            row = conn.execute(
                "SELECT usage_count FROM command_usage WHERE scope_id = ? AND sender = ? AND command_key = ?",
                (scope_id, sender, command_key),
            ).fetchone()
        return int(row["usage_count"]) if row else 1

    def user_stats(self, scope_id: str, sender: str) -> dict:
        with self._connect() as conn:
            added = conn.execute(
                "SELECT COUNT(*) AS c FROM listings WHERE scope_id = ? AND added_by = ?",
                (scope_id, sender),
            ).fetchone()["c"]
            total = conn.execute(
                "SELECT COUNT(*) AS c FROM listings WHERE scope_id = ?",
                (scope_id,),
            ).fetchone()["c"]
        return {"added_count": added, "group_total": total}

    def register_contact(self, number: str) -> None:
        normalized = number.strip()
        if not normalized:
            return
        with self._connect() as conn:
            conn.execute("INSERT OR IGNORE INTO contacts (number) VALUES (?)", (normalized,))
            conn.commit()

    def register_group(self, group_id: str) -> None:
        normalized = group_id.strip()
        if not normalized:
            return
        with self._connect() as conn:
            conn.execute("INSERT OR IGNORE INTO chat_groups (group_id) VALUES (?)", (normalized,))
            conn.commit()

    def list_groups(self) -> List[str]:
        with self._connect() as conn:
            rows = conn.execute("SELECT group_id FROM chat_groups ORDER BY id ASC").fetchall()
        return [row["group_id"] for row in rows]

    def list_contacts(self) -> List[str]:
        with self._connect() as conn:
            rows = conn.execute("SELECT number FROM contacts ORDER BY id ASC").fetchall()
        return [row["number"] for row in rows]

    def get_language(self, scope_id: str) -> str:
        with self._connect() as conn:
            row = conn.execute("SELECT language FROM chat_settings WHERE scope_id = ?", (scope_id,)).fetchone()
        return row["language"] if row else "en"

    def set_language(self, scope_id: str, language: str) -> bool:
        if language not in {"en", "de"}:
            return False
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO chat_settings (scope_id, language, updated_at)
                VALUES (?, ?, datetime('now'))
                ON CONFLICT(scope_id) DO UPDATE SET
                    language = excluded.language,
                    updated_at = excluded.updated_at
                """,
                (scope_id, language),
            )
            conn.commit()
        return True

    def has_language(self, scope_id: str) -> bool:
        with self._connect() as conn:
            row = conn.execute("SELECT 1 FROM chat_settings WHERE scope_id = ? LIMIT 1", (scope_id,)).fetchone()
        return row is not None

    def has_bot(self, scope_id: str) -> bool:
        with self._connect() as conn:
            row = conn.execute("SELECT bot_id FROM chat_settings WHERE scope_id = ?", (scope_id,)).fetchone()
        return row is not None and bool(row["bot_id"])

    def get_bot_id(self, scope_id: str) -> str:
        with self._connect() as conn:
            row = conn.execute("SELECT bot_id FROM chat_settings WHERE scope_id = ?", (scope_id,)).fetchone()
        return row["bot_id"] if row and row["bot_id"] else ""

    def set_bot_id(self, scope_id: str, bot_id: str) -> bool:
        normalized = bot_id.strip()
        if not normalized:
            return False
        language = self.get_language(scope_id)
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO chat_settings (scope_id, language, bot_id, updated_at)
                VALUES (?, ?, ?, datetime('now'))
                ON CONFLICT(scope_id) DO UPDATE SET
                    bot_id = excluded.bot_id,
                    updated_at = excluded.updated_at
                """,
                (scope_id, language, normalized),
            )
            conn.commit()
        return True

    def has_admins(self, scope_id: str) -> bool:
        with self._connect() as conn:
            row = conn.execute("SELECT 1 FROM chat_admins WHERE scope_id = ? LIMIT 1", (scope_id,)).fetchone()
        return row is not None

    def is_group_ready(self, scope_id: str) -> bool:
        return self.has_language(scope_id) and self.has_bot(scope_id) and self.has_admins(scope_id)

    def add_admin(self, scope_id: str, sender: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO chat_admins (scope_id, sender) VALUES (?, ?)",
                (scope_id, sender.strip()),
            )
            conn.commit()

    def get_drive_origin(self, scope_id: str) -> tuple[str, float, float]:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT drive_origin_name, drive_origin_lat, drive_origin_lon
                FROM chat_settings WHERE scope_id = ?
                """,
                (scope_id,),
            ).fetchone()
        if row is None:
            return "Stuttgart", 48.7758, 9.1829
        return row["drive_origin_name"], row["drive_origin_lat"], row["drive_origin_lon"]

    def set_drive_origin(self, scope_id: str, name: str, lat: float, lon: float) -> None:
        language = self.get_language(scope_id)
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO chat_settings (
                    scope_id, language, drive_origin_name, drive_origin_lat, drive_origin_lon, updated_at
                )
                VALUES (?, ?, ?, ?, ?, datetime('now'))
                ON CONFLICT(scope_id) DO UPDATE SET
                    drive_origin_name = excluded.drive_origin_name,
                    drive_origin_lat = excluded.drive_origin_lat,
                    drive_origin_lon = excluded.drive_origin_lon,
                    updated_at = excluded.updated_at
                """,
                (scope_id, language, name.strip(), lat, lon),
            )
            conn.commit()

    def add_custom_host(self, scope_id: str, host_pattern: str, adapter_id: str) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO custom_hosts (scope_id, host_pattern, adapter_id)
                VALUES (?, ?, ?)
                ON CONFLICT(scope_id, host_pattern) DO UPDATE SET adapter_id = excluded.adapter_id
                """,
                (scope_id, host_pattern.lower().removeprefix("www."), adapter_id),
            )
            conn.commit()

    def list_custom_hosts(self, scope_id: str) -> List[sqlite3.Row]:
        with self._connect() as conn:
            return conn.execute(
                "SELECT host_pattern, adapter_id FROM custom_hosts WHERE scope_id = ? ORDER BY host_pattern",
                (scope_id,),
            ).fetchall()

    def list_all_custom_hosts(self) -> List[sqlite3.Row]:
        with self._connect() as conn:
            return conn.execute(
                "SELECT scope_id, host_pattern, adapter_id FROM custom_hosts ORDER BY host_pattern"
            ).fetchall()

    def start_pending_listing_add(self, scope_id: str, requested_by: str, ttl_minutes: int | None = None) -> None:
        ttl = ttl_minutes if ttl_minutes is not None else self._dialogue_ttl()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO pending_listing_adds (
                    scope_id, requested_by, step, expires_at, last_activity_at, previous_step
                )
                VALUES (?, ?, 'url', datetime('now', '+' || ? || ' minutes'), datetime('now'), '')
                ON CONFLICT(scope_id, requested_by) DO UPDATE SET
                    step = 'url', url = '', label = '', check_in = '', check_out = '',
                    guests = 2, adapter_id = '', expires_at = excluded.expires_at,
                    last_activity_at = datetime('now'), previous_step = '',
                    created_at = datetime('now')
                """,
                (scope_id, requested_by, ttl),
            )
            conn.commit()

    def get_pending_listing_add(self, scope_id: str, requested_by: str) -> Optional[sqlite3.Row]:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT step, url, label, check_in, check_out, guests, adapter_id,
                       previous_step, expires_at, last_activity_at, kind, lengths
                FROM pending_listing_adds
                WHERE scope_id = ? AND requested_by = ?
                """,
                (scope_id, requested_by),
            ).fetchone()
            return self._prepare_dialogue_row(conn, "pending_listing_adds", scope_id, requested_by, row)

    def update_pending_listing_add(
        self,
        scope_id: str,
        requested_by: str,
        step: str,
        url: str = "",
        label: str = "",
        check_in: str = "",
        check_out: str = "",
        guests: int = 2,
        adapter_id: str = "",
        ttl_minutes: int | None = None,
        kind: str | None = None,
        lengths: str | None = None,
    ) -> None:
        """kind and lengths (spec 011) change only when given, so the older steps keep them."""
        if kind is not None and kind not in watch_store.KINDS:
            raise ValueError(f"unknown kind {kind!r}")
        ttl = ttl_minutes if ttl_minutes is not None else self._dialogue_ttl()
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE pending_listing_adds
                SET step = ?, url = ?, label = ?, check_in = ?, check_out = ?,
                    guests = ?, adapter_id = ?,
                    kind = COALESCE(?, kind), lengths = COALESCE(?, lengths),
                    expires_at = datetime('now', '+' || ? || ' minutes'),
                    last_activity_at = datetime('now')
                WHERE scope_id = ? AND requested_by = ?
                """,
                (step, url, label, check_in, check_out, guests, adapter_id, kind, lengths, ttl, scope_id,
                 requested_by),
            )
            conn.commit()

    def clear_pending_listing_add(self, scope_id: str, requested_by: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "DELETE FROM pending_listing_adds WHERE scope_id = ? AND requested_by = ?",
                (scope_id, requested_by),
            )
            conn.commit()

    def add_listing(
        self,
        scope_id: str,
        label: str,
        url: str,
        adapter_id: str,
        check_in: date,
        check_out: date,
        guests: int,
        result: ScrapeResult,
        drive_minutes: int | None,
        drive_km: float | None,
        added_by: str = "",
        lengths: tuple[int, ...] = (),
    ) -> bool:
        """An exact watch, or with `lengths` a rough one: check_in/check_out are then the period (spec 011)."""
        now = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
        try:
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO listings (
                        scope_id, label, url, adapter_id, check_in, check_out, guests,
                        available, price_per_night, total_price, currency, title, location_name,
                        lat, lon, drive_minutes, drive_km, guests_max, bedrooms, bathrooms,
                        rating, review_count, min_nights, cleaning_fee, pets_allowed, property_type,
                        scrape_error, last_checked_at, last_changed_at, added_by
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    self._listing_values(
                        scope_id,
                        label,
                        url,
                        adapter_id,
                        check_in,
                        check_out,
                        guests,
                        result,
                        drive_minutes,
                        drive_km,
                        now,
                        now,
                    )
                    + (added_by.strip(),),
                )
                listing_id = conn.execute("SELECT last_insert_rowid() AS id").fetchone()["id"]
                if lengths:
                    watch_store.make_rough(conn, listing_id, lengths)
                conn.execute(
                    "INSERT INTO listing_changes (listing_id, changed_at, snapshot_json) VALUES (?, ?, ?)",
                    (listing_id, now, json.dumps(self._snapshot_dict(result, drive_minutes, drive_km))),
                )
                conn.commit()
            return True
        except sqlite3.IntegrityError:
            return False

    def delete_listing(self, scope_id: str, label: str) -> bool:
        row = self._find_listing(scope_id, label)
        if row is None:
            return False
        with self._connect() as conn:
            conn.execute("DELETE FROM listing_changes WHERE listing_id = ?", (row["id"],))
            watch_store.forget_listing(conn, row["id"], row["url"])
            listing_facts.delete_file(conn, scope_id, row["id"])
            conn.execute("DELETE FROM trip_listings WHERE listing_id = ?", (row["id"],))
            conn.execute("DELETE FROM trip_check_state WHERE listing_id = ?", (row["id"],))
            for table in ("trip_requirement_result", "listing_page", "requirement_page_answer"):
                conn.execute(f"DELETE FROM {table} WHERE listing_id = ?", (row["id"],))
            conn.execute("DELETE FROM listings WHERE id = ?", (row["id"],))
            conn.commit()
        return True

    def list_listings(self, scope_id: str) -> List[sqlite3.Row]:
        with self._connect() as conn:
            return conn.execute(
                """
                SELECT * FROM listings
                WHERE scope_id = ?
                ORDER BY label ASC
                """,
                (scope_id,),
            ).fetchall()

    def list_all_active_listings(self) -> List[sqlite3.Row]:
        with self._connect() as conn:
            return conn.execute("SELECT * FROM listings ORDER BY scope_id, label").fetchall()

    def listing_history(self, scope_id: str, label: str, limit: int = 10) -> List[sqlite3.Row]:
        row = self._find_listing(scope_id, label)
        if row is None:
            return []
        limit = max(1, min(limit, 50))
        with self._connect() as conn:
            return conn.execute(
                """
                SELECT changed_at, snapshot_json
                FROM listing_changes
                WHERE listing_id = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (row["id"], limit),
            ).fetchall()

    def apply_poll_result(
        self,
        listing_id: int,
        result: ScrapeResult,
        drive_minutes: int | None,
        drive_km: float | None,
    ) -> bool:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM listings WHERE id = ?", (listing_id,)).fetchone()
            if row is None:
                return False
            now = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
            current = self._row_snapshot(row)
            new_snapshot = self._snapshot_dict(result, drive_minutes, drive_km)
            changed = self._notify_snapshot(current) != self._notify_snapshot(new_snapshot)
            checked_at = now
            if result.fallback_failed and self.read_before_restore(row["scope_id"], row["last_checked_at"]):
                checked_at = row["last_checked_at"]  # still the value from before the restore
            update_values = (
                self._bool_to_int(result.available),
                result.price_per_night,
                result.total_price,
                result.currency,
                result.title,
                result.location_name,
                result.lat,
                result.lon,
                drive_minutes,
                drive_km,
                result.guests_max,
                result.bedrooms,
                result.bathrooms,
                result.rating,
                result.review_count,
                result.min_nights,
                result.cleaning_fee,
                self._bool_to_int(result.pets_allowed),
                result.property_type,
                result.error,
                checked_at,
                now if changed else row["last_changed_at"],
                listing_id,
            )
            conn.execute(
                """
                UPDATE listings SET
                    available = ?, price_per_night = ?, total_price = ?, currency = ?,
                    title = ?, location_name = ?, lat = ?, lon = ?,
                    drive_minutes = ?, drive_km = ?, guests_max = ?, bedrooms = ?, bathrooms = ?,
                    rating = ?, review_count = ?, min_nights = ?, cleaning_fee = ?,
                    pets_allowed = ?, property_type = ?, scrape_error = ?,
                    last_checked_at = ?, last_changed_at = ?
                WHERE id = ?
                """,
                update_values,
            )
            if changed:
                conn.execute(
                    "INSERT INTO listing_changes (listing_id, changed_at, snapshot_json) VALUES (?, ?, ?)",
                    (listing_id, now, json.dumps(new_snapshot)),
                )
            conn.commit()
        return changed

    def count_read(self, listing_id: int, failed: bool, error: str | None = None) -> int:
        """Failed reads in a row of this listing, after this one (0 after a good read).

        A failed read changes nothing else: the values and "last checked" stay as the
        last good read left them.
        """
        with self._connect() as conn:
            if failed:
                conn.execute(
                    "UPDATE listings SET failed_reads = failed_reads + 1, scrape_error = ? WHERE id = ?",
                    (error, listing_id),
                )
            else:
                conn.execute("UPDATE listings SET failed_reads = 0 WHERE id = ?", (listing_id,))
            row = conn.execute("SELECT failed_reads FROM listings WHERE id = ?", (listing_id,)).fetchone()
            conn.commit()
        return int(row["failed_reads"]) if row else 0

    def get_poll_state(self) -> dict[str, str]:
        with self._connect() as conn:
            rows = conn.execute("SELECT key, value FROM bot_state").fetchall()
        return {row["key"]: row["value"] for row in rows}

    def set_poll_state(self, key: str, value: str) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO bot_state (key, value, updated_at)
                VALUES (?, ?, datetime('now'))
                ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
                """,
                (key, value),
            )
            conn.commit()

    # Spec 015: one `reads` row per check (FR10); rows with loaded = 1 are the cap ledger.
    def add_read(
        self,
        at: datetime,
        site: str,
        outcome: str,
        listing_id: int | None = None,
        check_in: str | None = None,
        nights: int | None = None,
        tier: int | None = None,
        loaded: bool = False,
        not_before: datetime | None = None,
        on_demand: bool = False,
    ) -> int:
        with self._connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO reads (
                    at, site, listing_id, check_in, nights, tier, loaded, outcome, not_before, on_demand
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    _utc_iso(at), site, listing_id, check_in, nights, tier,
                    1 if loaded else 0, outcome, _utc_iso(not_before), 1 if on_demand else 0,
                ),
            )
            conn.commit()
            return int(cursor.lastrowid)

    def list_reads(self, site: str | None = None, since: datetime | None = None) -> List[sqlite3.Row]:
        clauses, params = [], []
        if site is not None:
            clauses.append("site = ?")
            params.append(site)
        if since is not None:
            clauses.append("at >= ?")
            params.append(_utc_iso(since))
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._connect() as conn:
            return conn.execute(f"SELECT * FROM reads {where} ORDER BY at ASC, id ASC", params).fetchall()

    def last_load_at(self, site: str, tier: int) -> datetime | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT MAX(at) AS at FROM reads WHERE site = ? AND tier = ? AND loaded = 1",
                (site, tier),
            ).fetchone()
        return datetime.fromisoformat(row["at"]) if row and row["at"] else None

    def count_loads(self, site: str, tier: int, day: date) -> int:
        """Loads (loaded = 1) on `site` with `tier` during the Berlin calendar day `day`."""
        start, end = _berlin_day_bounds(day)
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT COUNT(*) AS c FROM reads
                WHERE site = ? AND tier = ? AND loaded = 1 AND at >= ? AND at < ?
                """,
                (site, tier, start, end),
            ).fetchone()
        return int(row["c"])

    def refused_tier3_days(self, site: str, since: datetime) -> List[date]:
        """Distinct Berlin days, oldest first, with a tier-3 'refused' row at or after `since`."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT at FROM reads WHERE site = ? AND tier = 3 AND outcome = 'refused' AND at >= ?",
                (site, _utc_iso(since)),
            ).fetchall()
        return sorted({datetime.fromisoformat(row["at"]).astimezone(BERLIN).date() for row in rows})

    def prune_reads(self, now: datetime) -> int:
        """Delete `reads` rows older than 30 days before `now`; returns how many went."""
        cutoff = _utc_iso(now - timedelta(days=READS_KEEP_DAYS))
        with self._connect() as conn:
            cursor = conn.execute("DELETE FROM reads WHERE at < ?", (cutoff,))
            conn.commit()
            return cursor.rowcount

    # --- spec 015 on the watcher (spec 007 FR4): the newest browser answer per stay ---------

    def get_page_answer(self, url: str, check_in: str, nights: int, guests: int) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM page_answers WHERE url = ? AND check_in = ? AND nights = ? AND guests = ?",
                (url, check_in, nights, guests),
            ).fetchone()
        if row is None:
            return None
        answer = dict(row)
        answer["facts"] = json.loads(answer["facts"] or "{}")
        return answer

    def save_page_answer(self, url: str, check_in: str, nights: int, guests: int, state: str,
                         total_price: float | None, currency: str, facts: dict, read_at: datetime,
                         price_estimated: bool = False) -> None:
        """Store a read; clears a pending on-demand question for that stay and its count of tries."""
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO page_answers (url, check_in, nights, guests, state, total_price, currency, facts,
                                          read_at, asked_scope, asked_at, price_estimated, tries)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, ?, 0)
                ON CONFLICT (url, check_in, nights, guests) DO UPDATE SET
                    state = excluded.state, total_price = excluded.total_price, currency = excluded.currency,
                    facts = excluded.facts, read_at = excluded.read_at, asked_scope = NULL, asked_at = NULL,
                    price_estimated = excluded.price_estimated, tries = 0
                """,
                (url, check_in, nights, guests, state, total_price, currency, json.dumps(facts),
                 _utc_iso(read_at), 1 if price_estimated else 0),
            )

    def count_page_try(self, url: str, check_in: str, nights: int, guests: int) -> None:
        """A load that gave this stay no answer (spec 011 FR11: tried 3 times holds nothing up)."""
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO page_answers (url, check_in, nights, guests, tries) VALUES (?, ?, ?, ?, 1)
                ON CONFLICT (url, check_in, nights, guests) DO UPDATE SET tries = tries + 1
                """,
                (url, check_in, nights, guests),
            )

    # --- spec 011: calendars and stay changes (watch_store) ---

    def save_calendar(self, url: str, guests: int, days: list[dict], read_at: datetime) -> None:
        with self._connect() as conn:
            watch_store.save_calendar(conn, url, guests, days, read_at)

    def get_calendar(self, url: str, guests: int) -> tuple[list[dict], str | None]:
        with self._connect() as conn:
            return watch_store.get_calendar(conn, url, guests)

    def add_stay_change(self, listing_id: int, check_in: str, nights: int, new_state: str,
                        total_price: float | None, price_estimated: bool, seen_at: datetime) -> None:
        with self._connect() as conn:
            watch_store.add_change(conn, listing_id, check_in, nights, new_state, total_price, price_estimated,
                                   seen_at)

    def unsent_stay_changes(self, listing_id: int) -> list[dict]:
        with self._connect() as conn:
            return watch_store.unsent_changes(conn, listing_id)

    def mark_stay_changes_sent(self, change_ids: list[int], sent_at: datetime) -> None:
        with self._connect() as conn:
            watch_store.mark_sent(conn, change_ids, sent_at)

    def drop_stay_changes(self, change_ids: list[int]) -> None:
        with self._connect() as conn:
            watch_store.drop_changes(conn, change_ids)

    def ask_page_answer(self, url: str, check_in: str, nights: int, guests: int, scope_id: str,
                        at: datetime) -> None:
        """A chat asked for this stay now: read it first and send that chat the answer."""
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO page_answers (url, check_in, nights, guests, asked_scope, asked_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT (url, check_in, nights, guests) DO UPDATE SET
                    asked_scope = excluded.asked_scope, asked_at = excluded.asked_at
                """,
                (url, check_in, nights, guests, scope_id, _utc_iso(at)),
            )

    def get_site_state(self, site: str) -> dict[str, Any]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM site_state WHERE site = ?", (site,)).fetchone()
        if row is None:
            return {"site": site, **{field: None for field in SITE_STATE_FIELDS}}
        return {key: row[key] for key in row.keys()}

    def update_site_state(self, site: str, **fields: str | None) -> None:
        """Set only the given site_state columns (None clears one); the others keep their value."""
        unknown = set(fields) - set(SITE_STATE_FIELDS)
        if unknown:
            raise ValueError(f"unknown site_state fields: {sorted(unknown)}")
        if not fields:
            return
        columns = list(fields)
        assignments = ", ".join(f"{column} = excluded.{column}" for column in columns)
        with self._connect() as conn:
            conn.execute(
                f"""
                INSERT INTO site_state (site, {", ".join(columns)})
                VALUES (?, {", ".join("?" for _ in columns)})
                ON CONFLICT(site) DO UPDATE SET {assignments}
                """,
                (site, *[fields[column] for column in columns]),
            )
            conn.commit()

    def _find_listing(self, scope_id: str, label: str) -> Optional[sqlite3.Row]:
        with self._connect() as conn:
            return conn.execute(
                "SELECT * FROM listings WHERE scope_id = ? AND lower(label) = lower(?)",
                (scope_id, label.strip()),
            ).fetchone()

    def _bool_to_int(self, value: bool | None) -> int | None:
        if value is None:
            return None
        return 1 if value else 0

    def _normalize_notify_value(self, key: str, value: Any) -> Any:
        if value is None:
            return None
        if key == "available":
            return bool(value)
        if key in {"price_per_night", "total_price", "cleaning_fee"}:
            return round(float(value), 2)
        if key == "min_nights":
            return int(value)
        return value

    def _notify_snapshot(self, snapshot: dict[str, Any]) -> dict[str, Any]:
        return {
            key: self._normalize_notify_value(key, snapshot.get(key))
            for key in NOTIFY_CHANGE_FIELDS
        }

    def _snapshot_dict(
        self,
        result: ScrapeResult,
        drive_minutes: int | None,
        drive_km: float | None,
    ) -> dict[str, Any]:
        snapshot = {field: getattr(result, field) for field in TRACKED_FIELDS}
        snapshot["drive_minutes"] = drive_minutes
        snapshot["drive_km"] = drive_km
        snapshot["scrape_error"] = result.error
        return snapshot

    def _row_snapshot(self, row: sqlite3.Row) -> dict[str, Any]:
        snapshot = {}
        for field in TRACKED_FIELDS:
            snapshot[field] = row[field] if field in row.keys() else None
        snapshot["drive_minutes"] = row["drive_minutes"]
        snapshot["drive_km"] = row["drive_km"]
        snapshot["scrape_error"] = row["scrape_error"]
        if snapshot.get("pets_allowed") is not None:
            snapshot["pets_allowed"] = bool(snapshot["pets_allowed"])
        if snapshot.get("available") is not None:
            snapshot["available"] = bool(snapshot["available"])
        return snapshot

    def _listing_values(
        self,
        scope_id: str,
        label: str,
        url: str,
        adapter_id: str,
        check_in: date,
        check_out: date,
        guests: int,
        result: ScrapeResult,
        drive_minutes: int | None,
        drive_km: float | None,
        checked_at: str,
        changed_at: str,
    ) -> tuple:
        return (
            scope_id,
            label.strip(),
            url.strip(),
            adapter_id,
            check_in.isoformat(),
            check_out.isoformat(),
            guests,
            self._bool_to_int(result.available),
            result.price_per_night,
            result.total_price,
            result.currency,
            result.title,
            result.location_name,
            result.lat,
            result.lon,
            drive_minutes,
            drive_km,
            result.guests_max,
            result.bedrooms,
            result.bathrooms,
            result.rating,
            result.review_count,
            result.min_nights,
            result.cleaning_fee,
            self._bool_to_int(result.pets_allowed),
            result.property_type,
            result.error,
            checked_at,
            changed_at,
        )
