"""Deleting and restoring a chat's data: commands, texts and tables (spec 016).

Flow: an admin writes "admin delete group" / "admin gruppe löschen"; the router lists what
will go and asks; the same person confirms with two words within 10 minutes; a job then does
the work. This module only reads commands, words the messages and keeps the state. It sends
nothing and deletes no chat's data.
"""

from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable
from zoneinfo import ZoneInfo

REQUEST_TTL_MINUTES = 10
RESTORE_DAYS = 90
LEFT_SILENCE_SECONDS = 60

GERMAN_TIME = ZoneInfo("Europe/Berlin")

_ASK_RE = re.compile(r"^admin\s+(?:gruppe\s+(?:löschen|loeschen)|delete\s+group)[.!]?$", re.IGNORECASE)
# Two words on purpose: a plain "ja" could belong to another conversation.
_CONFIRM_RE = re.compile(r"^(?:ja,?\s+(?:löschen|loeschen)|yes,?\s+delete)[.!]?$", re.IGNORECASE)
_CANCEL_RE = re.compile(r"^(?:nein|abbrechen|no|cancel)[.!]?$", re.IGNORECASE)

# An event's detail is a short code such as "chores, rentals": without capitals, digits and
# signs it cannot hold a chat id, a phone number or an error text that quotes one.
_DETAIL_RE = re.compile(r"[a-z_, ]*")

MONTHS = {
    "en": ("January", "February", "March", "April", "May", "June", "July",
           "August", "September", "October", "November", "December"),
    "de": ("Januar", "Februar", "März", "April", "Mai", "Juni", "Juli",
           "August", "September", "Oktober", "November", "Dezember"),
}

TEXT = {
    "en": {
        "question": (
            "🗑️ Delete everything I have stored for this chat?\n"
            "This will be removed:\n{items}\n\n"
            "{after}\n"
            "The person who runs this bot can bring everything back for {days} days.\n\n"
            "To confirm, reply within {minutes} minutes: yes delete\n"
            "Or: cancel"
        ),
        "settings": "all settings of this chat",
        "after_group": "After that I will leave the group.",
        "after_direct": "After that I will no longer send you anything here.",
        "not_admin": "Only admins of this group can delete it.",
        "not_requester": "Only the person who asked for the deletion can confirm it.",
        "cancelled": "↩️ Cancelled. Nothing was deleted.",
        "failed": "⚠️ Deleting did not work. All your data is still here. Please try again later.",
        "goodbye": (
            "👋 Everything I had stored for this chat is deleted. {bye}\n"
            "Want it back? The person who runs this bot can restore it until {date}. "
            "Give them this code: {reference}"
        ),
        "bye_group": "I am leaving the group now. Take care!",
        "bye_direct": "If you write to me again, we start from scratch.",
        "restored": "✅ Your data from {date} is back. You can carry on as before.",
    },
    "de": {
        "question": (
            "🗑️ Soll ich alles löschen, was ich zu diesem Chat gespeichert habe?\n"
            "Das wird gelöscht:\n{items}\n\n"
            "{after}\n"
            "Wer diesen Bot betreibt, kann alles noch {days} Tage lang wiederherstellen.\n\n"
            "Zum Bestätigen antworte innerhalb von {minutes} Minuten: ja löschen\n"
            "Oder: abbrechen"
        ),
        "settings": "alle Einstellungen dieses Chats",
        "after_group": "Danach verlasse ich die Gruppe.",
        "after_direct": "Danach schicke ich dir hier nichts mehr.",
        "not_admin": "Die Gruppe löschen können nur Admins dieser Gruppe.",
        "not_requester": "Bestätigen kann das Löschen nur, wer danach gefragt hat.",
        "cancelled": "↩️ Abgebrochen. Es wurde nichts gelöscht.",
        "failed": "⚠️ Das Löschen hat nicht geklappt. Alle Daten sind noch da. Bitte versuch es später noch einmal.",
        "goodbye": (
            "👋 Alles, was ich zu diesem Chat gespeichert hatte, ist gelöscht. {bye}\n"
            "Doch wieder gebraucht? Wer diesen Bot betreibt, kann alles bis zum {date} wiederherstellen. "
            "Dafür braucht es diesen Code: {reference}"
        ),
        "bye_group": "Ich verlasse jetzt die Gruppe. Macht's gut!",
        "bye_direct": "Wenn du mir wieder schreibst, fangen wir ganz neu an.",
        "restored": "✅ Die Daten vom {date} sind wieder da. Es geht weiter wie vorher.",
    },
}


def _clean(text: str) -> str:
    # Some phones send "ö" as "o" plus a separate accent.
    return unicodedata.normalize("NFC", text).strip()


def is_ask(text: str) -> bool:
    return _ASK_RE.match(_clean(text)) is not None


def ask_language(text: str) -> str:
    return "de" if "gruppe" in text.lower() else "en"


def is_confirm(text: str) -> bool:
    return _CONFIRM_RE.match(_clean(text)) is not None


def is_cancel(text: str) -> bool:
    return _CANCEL_RE.match(_clean(text)) is not None


def _lang(language: str | None) -> str:
    return language if language in TEXT else "en"


def text(language: str | None, key: str, **kwargs: object) -> str:
    return TEXT[_lang(language)][key].format(**kwargs)


def question_text(language: str | None, summary: list[str], is_group: bool) -> str:
    items = "\n".join(f"- {line}" for line in [*summary, text(language, "settings")])
    after = text(language, "after_group" if is_group else "after_direct")
    return text(language, "question", items=items, after=after, days=RESTORE_DAYS, minutes=REQUEST_TTL_MINUTES)


def goodbye_text(language: str | None, reference: str, expires_at: str, is_group: bool) -> str:
    bye = text(language, "bye_group" if is_group else "bye_direct")
    return text(language, "goodbye", bye=bye, reference=reference, date=_date_text(language, expires_at))


def restored_text(language: str | None, deleted_at: str) -> str:
    return text(language, "restored", date=_date_text(language, deleted_at))


def _date_text(language: str | None, utc_time: str) -> str:
    """The day in Germany of a stored time like 2027-03-03T10:15:00Z."""
    day = datetime.fromisoformat(utc_time.replace("Z", "+00:00")).astimezone(GERMAN_TIME)
    lang = _lang(language)
    return f"{day.day}{'.' if lang == 'de' else ''} {MONTHS[lang][day.month - 1]} {day.year}"


@dataclass(frozen=True)
class Job:
    reference: str
    kind: str  # delete | restore
    state: str
    scope_id: str
    group_id: str | None
    language: str
    source: str  # chat | operator
    payload: dict
    operator_told: bool
    created_at: str


def _job(row: sqlite3.Row | None) -> Job | None:
    if row is None:
        return None
    values = dict(row)
    values["payload"] = json.loads(values["payload"])
    values["operator_told"] = bool(values["operator_told"])
    return Job(**values)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class GroupDataStore:
    def __init__(self, db_path: str, clock: Callable[[], datetime] = _utc_now) -> None:
        self.db_path = db_path
        self._clock = clock
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS delete_requests (
                    scope_id TEXT PRIMARY KEY,
                    requested_by TEXT NOT NULL,
                    language TEXT NOT NULL,
                    expires_at TEXT NOT NULL
                );
                -- Only unfinished jobs: the row goes when the job ends.
                CREATE TABLE IF NOT EXISTS group_data_jobs (
                    reference TEXT PRIMARY KEY,
                    kind TEXT NOT NULL,
                    state TEXT NOT NULL,
                    scope_id TEXT NOT NULL,
                    group_id TEXT,
                    language TEXT NOT NULL,
                    source TEXT NOT NULL,
                    payload TEXT NOT NULL DEFAULT '{}',
                    operator_told INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS silenced_chats (
                    scope_id TEXT PRIMARY KEY,
                    reason TEXT NOT NULL,
                    since TEXT NOT NULL
                );
                -- Kept for the operator, so without chat id, name or contents.
                CREATE TABLE IF NOT EXISTS group_data_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    at TEXT NOT NULL,
                    event TEXT NOT NULL,
                    reference TEXT NOT NULL,
                    detail TEXT NOT NULL DEFAULT ''
                );
                """
            )

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _time(self, offset: timedelta = timedelta()) -> str:
        return (self._clock() + offset).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    # Requests waiting for their confirmation

    def ask(self, scope_id: str, sender: str, language: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO delete_requests (scope_id, requested_by, language, expires_at) VALUES (?, ?, ?, ?)",
                (scope_id, sender, language, self._time(timedelta(minutes=REQUEST_TTL_MINUTES))),
            )

    def get_request(self, scope_id: str) -> sqlite3.Row | None:
        """The open request of a chat, whoever made it."""
        with self._connect() as conn:
            conn.execute("DELETE FROM delete_requests WHERE expires_at <= ?", (self._time(),))
            return conn.execute("SELECT * FROM delete_requests WHERE scope_id = ?", (scope_id,)).fetchone()

    def take_request(self, scope_id: str, sender: str) -> sqlite3.Row | None:
        """Close the sender's open request and return it, so a confirmation counts only once."""
        with self._connect() as conn:
            rows = conn.execute(
                "DELETE FROM delete_requests WHERE scope_id = ? AND requested_by = ? AND expires_at > ? RETURNING *",
                (scope_id, sender, self._time()),
            ).fetchall()
        return rows[0] if rows else None

    # Unfinished jobs

    def create_job(
        self,
        reference: str,
        kind: str,
        state: str,
        scope_id: str,
        group_id: str | None,
        language: str,
        source: str,
        payload: dict | None = None,
    ) -> bool:
        """False: this chat or this backup already has an unfinished job."""
        with self._connect() as conn:
            created = conn.execute(
                """
                INSERT OR IGNORE INTO group_data_jobs
                    (reference, kind, state, scope_id, group_id, language, source, payload, created_at)
                SELECT ?, ?, ?, ?, ?, ?, ?, ?, ?
                WHERE NOT EXISTS (SELECT 1 FROM group_data_jobs WHERE scope_id = ?)
                """,
                (reference, kind, state, scope_id, group_id, language, source, json.dumps(payload or {}), self._time(), scope_id),
            ).rowcount == 1
            if created:
                conn.execute("DELETE FROM delete_requests WHERE scope_id = ?", (scope_id,))
        return created

    def get_job(self, reference: str) -> Job | None:
        with self._connect() as conn:
            return _job(conn.execute("SELECT * FROM group_data_jobs WHERE reference = ?", (reference,)).fetchone())

    def job_for(self, scope_id: str) -> Job | None:
        with self._connect() as conn:
            return _job(conn.execute("SELECT * FROM group_data_jobs WHERE scope_id = ?", (scope_id,)).fetchone())

    def jobs(self) -> list[Job]:
        with self._connect() as conn:
            return [_job(row) for row in conn.execute("SELECT * FROM group_data_jobs ORDER BY created_at, rowid")]

    def set_state(self, reference: str, state: str, payload: dict | None = None) -> None:
        """Without a payload the stored one stays."""
        with self._connect() as conn:
            conn.execute(
                "UPDATE group_data_jobs SET state = ?, payload = COALESCE(?, payload) WHERE reference = ?",
                (state, None if payload is None else json.dumps(payload), reference),
            )

    def mark_operator_told(self, reference: str) -> bool:
        """True only the first time, so the operator hears of a stuck job once."""
        with self._connect() as conn:
            return conn.execute(
                "UPDATE group_data_jobs SET operator_told = 1 WHERE reference = ? AND operator_told = 0",
                (reference,),
            ).rowcount == 1

    def end_job(self, reference: str) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM group_data_jobs WHERE reference = ?", (reference,))

    # Chats that get no answer after a deletion

    def silence(self, scope_id: str, reason: str) -> None:
        """reason: "left" (ends by itself, see end_left) or "leave_failed"."""
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO silenced_chats (scope_id, reason, since) VALUES (?, ?, ?)",
                (scope_id, reason, self._time()),
            )

    def is_silenced(self, scope_id: str) -> bool:
        with self._connect() as conn:
            return conn.execute("SELECT 1 FROM silenced_chats WHERE scope_id = ?", (scope_id,)).fetchone() is not None

    def silenced(self, reason: str) -> list[str]:
        with self._connect() as conn:
            rows = conn.execute("SELECT scope_id FROM silenced_chats WHERE reason = ? ORDER BY since", (reason,))
            return [row["scope_id"] for row in rows]

    def end_silence(self, scope_id: str) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM silenced_chats WHERE scope_id = ?", (scope_id,))

    def end_left(self) -> None:
        """Drop the "left" entries that only caught late messages."""
        with self._connect() as conn:
            conn.execute(
                "DELETE FROM silenced_chats WHERE reason = 'left' AND since <= ?",
                (self._time(-timedelta(seconds=LEFT_SILENCE_SECONDS)),),
            )

    # The operator's log

    def add_event(self, event: str, reference: str, detail: str = "") -> None:
        """detail: a lower-case code such as "chores, rentals". Anything else is left out."""
        if not _DETAIL_RE.fullmatch(detail):
            detail = "(left out)"
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO group_data_events (at, event, reference, detail) VALUES (?, ?, ?, ?)",
                (self._time(), event, reference, detail),
            )

    def events(self) -> list[dict]:
        with self._connect() as conn:
            return [dict(row) for row in conn.execute("SELECT at, event, reference, detail FROM group_data_events ORDER BY id")]
