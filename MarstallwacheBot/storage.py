"""SQLite access for every table in plan.md "Data model". Reliability NFR.

One connection per Storage (``":memory:"`` for tests), foreign keys on, one
``threading.RLock`` around every statement so the Flask threads and the
background loops share it safely. Times are stored as ISO 8601 with the
festival's offset and come back as aware datetimes; JSON columns come back
parsed.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterable, Iterator, List, Optional, Sequence, Tuple

from plan_parse import Shift

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS shifts (
  id        TEXT PRIMARY KEY,
  chore     TEXT NOT NULL,
  start_at  TEXT NOT NULL,
  end_at    TEXT NOT NULL,
  tab       TEXT NOT NULL,
  position  INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS shifts_start ON shifts(start_at);

CREATE TABLE IF NOT EXISTS shift_assignments (
  shift_id  TEXT NOT NULL REFERENCES shifts(id) ON DELETE CASCADE,
  plan_name TEXT NOT NULL,
  cell      TEXT NOT NULL,
  PRIMARY KEY (shift_id, plan_name)
);
CREATE INDEX IF NOT EXISTS assignments_name ON shift_assignments(plan_name);

CREATE TABLE IF NOT EXISTS chats (
  chat_id    TEXT PRIMARY KEY,
  target     TEXT NOT NULL,
  accepted   INTEGER NOT NULL DEFAULT 0,
  plan_name  TEXT UNIQUE,
  language   TEXT NOT NULL DEFAULT 'de',
  schedule   TEXT,
  paused     INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS follows (
  chat_id   TEXT NOT NULL REFERENCES chats(chat_id) ON DELETE CASCADE,
  plan_name TEXT NOT NULL,
  PRIMARY KEY (chat_id, plan_name)
);

CREATE TABLE IF NOT EXISTS dialogue (
  chat_id    TEXT PRIMARY KEY REFERENCES chats(chat_id) ON DELETE CASCADE,
  kind       TEXT NOT NULL,
  payload    TEXT NOT NULL,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS swaps (
  id             INTEGER PRIMARY KEY,
  requester_chat TEXT NOT NULL,
  from_name      TEXT NOT NULL,
  from_shift     TEXT NOT NULL,
  to_name        TEXT NOT NULL,
  to_shift       TEXT,
  snapshot       TEXT NOT NULL,
  status         TEXT NOT NULL,
  deadline       TEXT NOT NULL,
  answered_by    TEXT,
  created_at     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS reminders_sent (
  chat_id   TEXT NOT NULL,
  plan_name TEXT NOT NULL,
  shift_key TEXT NOT NULL,
  rule      TEXT NOT NULL,
  sent_at   TEXT NOT NULL,
  PRIMARY KEY (chat_id, plan_name, shift_key, rule)
);

CREATE TABLE IF NOT EXISTS outbox (
  id         INTEGER PRIMARY KEY,
  target     TEXT NOT NULL,
  text       TEXT NOT NULL,
  status     TEXT NOT NULL DEFAULT 'pending',
  attempts   INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL
);
"""

# Purge order: children first (foreign keys).
_DATA_TABLES = ("shift_assignments", "shifts", "dialogue", "follows", "chats",
                "swaps", "reminders_sent", "outbox")


def _ts(value: datetime) -> str:
    return value.isoformat()


def _dt(value: Optional[str]) -> Optional[datetime]:
    return datetime.fromisoformat(value) if value is not None else None


def canonical_rule(rule: Any) -> str:
    """Canonical JSON of a reminder rule (key order does not matter)."""
    if isinstance(rule, str):
        rule = json.loads(rule)
    return json.dumps(rule, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


class Storage:
    def __init__(self, path: str) -> None:
        self.path = path
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        # Privacy NFR / FR33: deleted rows are overwritten, not left in free pages.
        self._conn.execute("PRAGMA secure_delete = ON")
        with self._lock:
            self._conn.executescript(SCHEMA)

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        """One transaction under the lock: commit on success, roll back on error."""
        with self._lock:
            with self._conn:
                yield self._conn

    def _one(self, sql: str, args: Sequence = ()) -> Optional[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(sql, args).fetchone()

    def _all(self, sql: str, args: Sequence = ()) -> List[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(sql, args).fetchall()

    # --- meta ----------------------------------------------------------------

    def get_meta(self, key: str, default: Optional[str] = None) -> Optional[str]:
        row = self._one("SELECT value FROM meta WHERE key = ?", (key,))
        return row["value"] if row else default

    def set_meta(self, key: str, value: str) -> None:
        with self._tx() as c:
            c.execute("INSERT INTO meta(key, value) VALUES (?, ?) "
                      "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))

    def delete_meta(self, key: str) -> None:
        with self._tx() as c:
            c.execute("DELETE FROM meta WHERE key = ?", (key,))

    # --- shifts --------------------------------------------------------------

    def replace_shifts(self, shifts: Iterable[Shift]) -> None:
        """Swap the whole plan reading in one transaction; on error the old one stays."""
        with self._tx() as c:
            c.execute("DELETE FROM shifts")          # assignments cascade
            for s in shifts:
                c.execute("INSERT INTO shifts(id, chore, start_at, end_at, tab, position) "
                          "VALUES (?, ?, ?, ?, ?, ?)",
                          (s.id, s.chore, _ts(s.start), _ts(s.end), s.tab, s.position))
                c.executemany("INSERT INTO shift_assignments(shift_id, plan_name, cell) "
                              "VALUES (?, ?, ?)", [(s.id, n, cell) for n, cell in s.names])

    def _shifts(self, where: str = "", args: Sequence = ()) -> List[Shift]:
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM shifts {where} ORDER BY start_at, position, id", args).fetchall()
            names = {}
            for a in self._conn.execute(
                    "SELECT shift_id, plan_name, cell FROM shift_assignments ORDER BY rowid"):
                names.setdefault(a["shift_id"], []).append((a["plan_name"], a["cell"]))
        return [Shift(r["id"], r["chore"], _dt(r["start_at"]), _dt(r["end_at"]), r["tab"],
                      r["position"], tuple(names.get(r["id"], ()))) for r in rows]

    def all_shifts(self) -> List[Shift]:
        return self._shifts()

    def shift_by_id(self, shift_id: str) -> Optional[Shift]:
        found = self._shifts("WHERE id = ?", (shift_id,))
        return found[0] if found else None

    def shifts_for_name(self, plan_name: str) -> List[Shift]:
        return self._shifts("WHERE id IN (SELECT shift_id FROM shift_assignments "
                            "WHERE plan_name = ?)", (plan_name,))

    def shifts_on(self, day: date) -> List[Shift]:
        """Shifts starting on `day` (festival local date)."""
        return self._shifts("WHERE substr(start_at, 1, 10) = ?", (day.isoformat(),))

    def plan_names(self) -> List[str]:
        return [r[0] for r in self._all(
            "SELECT DISTINCT plan_name FROM shift_assignments ORDER BY plan_name")]

    def festival_days(self) -> List[date]:
        return [date.fromisoformat(r[0]) for r in self._all(
            "SELECT DISTINCT substr(start_at, 1, 10) AS d FROM shifts ORDER BY d")]

    def festival_end(self) -> Optional[datetime]:
        """End of the last shift, or None without a plan (FR33)."""
        ends = [_dt(r[0]) for r in self._all("SELECT end_at FROM shifts")]
        return max(ends) if ends else None

    def rename_assignments(self, changes: Sequence[Tuple[str, str, str]]) -> None:
        """Apply a swap's (shift_id, old, new) renames in one transaction (FR27)."""
        with self._tx() as c:
            for shift_id, old, new in changes:
                c.execute("UPDATE shift_assignments SET plan_name = ? "
                          "WHERE shift_id = ? AND plan_name = ?", (new, shift_id, old))

    def update_assignment_name(self, shift_id: str, old: str, new: str,
                               cell: Optional[str] = None) -> bool:
        """After a swap is written to the sheet (FR26–FR28): rename one assignment."""
        with self._tx() as c:
            if cell is None:
                cur = c.execute("UPDATE shift_assignments SET plan_name = ? "
                                "WHERE shift_id = ? AND plan_name = ?", (new, shift_id, old))
            else:
                cur = c.execute("UPDATE shift_assignments SET plan_name = ?, cell = ? "
                                "WHERE shift_id = ? AND plan_name = ?", (new, cell, shift_id, old))
            return cur.rowcount > 0

    # --- chats ---------------------------------------------------------------

    @staticmethod
    def _chat(row: Optional[sqlite3.Row]) -> Optional[dict]:
        if row is None:
            return None
        d = dict(row)
        d["accepted"] = bool(d["accepted"])
        d["paused"] = bool(d["paused"])
        d["schedule"] = json.loads(d["schedule"]) if d["schedule"] is not None else None
        d["created_at"] = _dt(d["created_at"])
        return d

    def create_chat(self, chat_id: str, target: str, now: datetime) -> bool:
        with self._tx() as c:
            cur = c.execute("INSERT OR IGNORE INTO chats(chat_id, target, created_at) "
                            "VALUES (?, ?, ?)", (chat_id, target, _ts(now)))
            return cur.rowcount > 0

    def get_chat(self, chat_id: str) -> Optional[dict]:
        return self._chat(self._one("SELECT * FROM chats WHERE chat_id = ?", (chat_id,)))

    def list_chats(self, accepted_only: bool = False) -> List[dict]:
        where = "WHERE accepted = 1 " if accepted_only else ""
        return [self._chat(r) for r in self._all(f"SELECT * FROM chats {where}ORDER BY created_at, chat_id")]

    def delete_chat(self, chat_id: str) -> None:
        """Remove the chat with its follows and dialogue (cascade)."""
        with self._tx() as c:
            c.execute("DELETE FROM chats WHERE chat_id = ?", (chat_id,))

    def accept_chat(self, chat_id: str) -> None:
        self._set_chat(chat_id, "accepted", 1)

    def unaccept_chat(self, chat_id: str) -> None:
        """FR32: the chat left; nothing more is sent to it."""
        self._set_chat(chat_id, "accepted", 0)

    def set_language(self, chat_id: str, language: str) -> None:
        self._set_chat(chat_id, "language", language)

    def set_schedule(self, chat_id: str, rules: Optional[list]) -> None:
        """Rules as checked by schedule.validate; None = default (FR17)."""
        self._set_chat(chat_id, "schedule", None if rules is None else json.dumps(rules))

    def set_paused(self, chat_id: str, paused: bool) -> None:
        self._set_chat(chat_id, "paused", 1 if paused else 0)

    def _set_chat(self, chat_id: str, column: str, value: Any) -> None:
        with self._tx() as c:
            c.execute(f"UPDATE chats SET {column} = ? WHERE chat_id = ?", (value, chat_id))

    def claim_name(self, chat_id: str, plan_name: str) -> bool:
        """FR9/FR10: link the chat to plan_name and follow it; False if another chat holds it."""
        with self._lock:
            try:
                with self._conn as c:
                    c.execute("UPDATE chats SET plan_name = ? WHERE chat_id = ?", (plan_name, chat_id))
                    c.execute("INSERT OR IGNORE INTO follows(chat_id, plan_name) VALUES (?, ?)",
                              (chat_id, plan_name))
            except sqlite3.IntegrityError:
                return False
            return True

    def release_name(self, chat_id: str) -> None:
        """Drop the chat's claim and the follow of its own name."""
        with self._tx() as c:
            row = c.execute("SELECT plan_name FROM chats WHERE chat_id = ?", (chat_id,)).fetchone()
            if row and row["plan_name"] is not None:
                c.execute("DELETE FROM follows WHERE chat_id = ? AND plan_name = ?",
                          (chat_id, row["plan_name"]))
            c.execute("UPDATE chats SET plan_name = NULL WHERE chat_id = ?", (chat_id,))

    def claimant(self, plan_name: str) -> Optional[str]:
        row = self._one("SELECT chat_id FROM chats WHERE plan_name = ?", (plan_name,))
        return row["chat_id"] if row else None

    # --- follows -------------------------------------------------------------

    def add_follow(self, chat_id: str, plan_name: str) -> bool:
        with self._tx() as c:
            cur = c.execute("INSERT OR IGNORE INTO follows(chat_id, plan_name) VALUES (?, ?)",
                            (chat_id, plan_name))
            return cur.rowcount > 0

    def remove_follow(self, chat_id: str, plan_name: str) -> bool:
        """FR12's own-name rule is the caller's: this removes any row."""
        with self._tx() as c:
            cur = c.execute("DELETE FROM follows WHERE chat_id = ? AND plan_name = ?",
                            (chat_id, plan_name))
            return cur.rowcount > 0

    def follows(self, chat_id: str) -> List[str]:
        return [r[0] for r in self._all(
            "SELECT plan_name FROM follows WHERE chat_id = ? ORDER BY plan_name", (chat_id,))]

    def followers(self, plan_name: str) -> List[str]:
        return [r[0] for r in self._all(
            "SELECT chat_id FROM follows WHERE plan_name = ? ORDER BY chat_id", (plan_name,))]

    # --- dialogue ------------------------------------------------------------

    def get_dialogue(self, chat_id: str) -> Optional[dict]:
        row = self._one("SELECT kind, payload, created_at FROM dialogue WHERE chat_id = ?", (chat_id,))
        if row is None:
            return None
        return {"kind": row["kind"], "payload": json.loads(row["payload"]),
                "created_at": _dt(row["created_at"])}

    def set_dialogue(self, chat_id: str, kind: str, payload: Any, now: datetime) -> None:
        with self._tx() as c:
            c.execute("INSERT INTO dialogue(chat_id, kind, payload, created_at) VALUES (?, ?, ?, ?) "
                      "ON CONFLICT(chat_id) DO UPDATE SET kind = excluded.kind, "
                      "payload = excluded.payload, created_at = excluded.created_at",
                      (chat_id, kind, json.dumps(payload, ensure_ascii=False), _ts(now)))

    def clear_dialogue(self, chat_id: str) -> None:
        with self._tx() as c:
            c.execute("DELETE FROM dialogue WHERE chat_id = ?", (chat_id,))

    # --- swaps ---------------------------------------------------------------

    @staticmethod
    def _swap(row: Optional[sqlite3.Row]) -> Optional[dict]:
        if row is None:
            return None
        d = dict(row)
        d["snapshot"] = json.loads(d["snapshot"])
        d["deadline"] = _dt(d["deadline"])
        d["created_at"] = _dt(d["created_at"])
        return d

    def insert_swap(self, requester_chat: str, from_name: str, from_shift: str, to_name: str,
                    to_shift: Optional[str], snapshot: Any, deadline: datetime,
                    now: datetime) -> int:
        with self._tx() as c:
            cur = c.execute(
                "INSERT INTO swaps(requester_chat, from_name, from_shift, to_name, to_shift, "
                "snapshot, status, deadline, created_at) VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?)",
                (requester_chat, from_name, from_shift, to_name, to_shift,
                 json.dumps(snapshot, ensure_ascii=False), _ts(deadline), _ts(now)))
            return int(cur.lastrowid)

    def get_swap(self, swap_id: int) -> Optional[dict]:
        return self._swap(self._one("SELECT * FROM swaps WHERE id = ?", (swap_id,)))

    def pending_swaps_for(self, plan_name: str) -> List[dict]:
        """Pending requests addressed to plan_name, oldest first."""
        return [self._swap(r) for r in self._all(
            "SELECT * FROM swaps WHERE status = 'pending' AND to_name = ? ORDER BY id", (plan_name,))]

    def pending_swaps_by(self, requester_chat: str) -> List[dict]:
        return [self._swap(r) for r in self._all(
            "SELECT * FROM swaps WHERE status = 'pending' AND requester_chat = ? ORDER BY id",
            (requester_chat,))]

    def set_swap_status(self, swap_id: int, status: str, answered_by: Optional[str] = None) -> bool:
        """Move a pending swap to status; True only for the one call that won."""
        with self._tx() as c:
            cur = c.execute("UPDATE swaps SET status = ?, answered_by = ? "
                            "WHERE id = ? AND status = 'pending'", (status, answered_by, swap_id))
            return cur.rowcount > 0

    def expire_swaps(self, now: datetime) -> List[dict]:
        """Set every pending swap whose deadline is at or before now to expired; return them."""
        with self._tx() as c:
            due = [self._swap(r) for r in c.execute(
                "SELECT * FROM swaps WHERE status = 'pending' ORDER BY id")]
            due = [s for s in due if s["deadline"] <= now]
            for s in due:
                c.execute("UPDATE swaps SET status = 'expired' WHERE id = ? AND status = 'pending'",
                          (s["id"],))
                s["status"] = "expired"
            return due

    # --- reminders -----------------------------------------------------------

    def mark_reminder_sent(self, chat_id: str, plan_name: str, shift_key: str, rule: Any,
                           now: datetime) -> bool:
        """INSERT OR IGNORE; True only the first time for this key (Reliability NFR)."""
        with self._tx() as c:
            cur = c.execute("INSERT OR IGNORE INTO reminders_sent(chat_id, plan_name, shift_key, "
                            "rule, sent_at) VALUES (?, ?, ?, ?, ?)",
                            (chat_id, plan_name, shift_key, canonical_rule(rule), _ts(now)))
            return cur.rowcount > 0

    # --- outbox --------------------------------------------------------------

    def enqueue(self, target: str, text: str, now: datetime) -> int:
        with self._tx() as c:
            cur = c.execute("INSERT INTO outbox(target, text, created_at) VALUES (?, ?, ?)",
                            (target, text, _ts(now)))
            return int(cur.lastrowid)

    def next_outbox(self) -> Optional[dict]:
        row = self._one("SELECT * FROM outbox WHERE status = 'pending' ORDER BY id LIMIT 1")
        return dict(row) if row else None

    def outbox_row(self, outbox_id: int) -> Optional[dict]:
        row = self._one("SELECT * FROM outbox WHERE id = ?", (outbox_id,))
        return dict(row) if row else None

    def mark_outbox_sent(self, outbox_id: int) -> None:
        with self._tx() as c:
            c.execute("UPDATE outbox SET status = 'sent', attempts = attempts + 1 WHERE id = ?",
                      (outbox_id,))

    def mark_outbox_failed(self, outbox_id: int, final: bool = False) -> int:
        """Count a failed attempt; final=True gives up (status 'failed'). Returns attempts."""
        with self._tx() as c:
            c.execute("UPDATE outbox SET attempts = attempts + 1, status = ? WHERE id = ?",
                      ("failed" if final else "pending", outbox_id))
            row = c.execute("SELECT attempts FROM outbox WHERE id = ?", (outbox_id,)).fetchone()
            return int(row["attempts"]) if row else 0

    # --- FR33 ----------------------------------------------------------------

    def purge_all(self, keep_meta: Iterable[str] = ()) -> None:
        """Delete everything held for the festival; only the named meta keys stay."""
        keep = list(keep_meta)
        with self._tx() as c:
            for table in _DATA_TABLES:
                c.execute(f"DELETE FROM {table}")
            marks = ",".join("?" for _ in keep)
            c.execute(f"DELETE FROM meta WHERE key NOT IN ({marks})" if keep else "DELETE FROM meta",
                      keep)
        with self._lock:
            # Rebuild the file so nothing of the deleted data stays on disk.
            self._conn.execute("VACUUM")
