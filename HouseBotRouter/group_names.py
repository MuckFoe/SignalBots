"""The last known name of each group (spec 001 FR16), to tell a rename from other group updates.

Neither messenger sends the old name: Signal's group update carries the current name, WhatsApp's
`group.v2.update` the new subject, and both also fire for new members or a new description.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

TEXTS = {
    "de": "✏️ Neuer Gruppenname: „{name}“. Ich bin weiter für euch da.",
    "en": "✏️ New group name: “{name}”. I'm still here for you.",
}


def rename_text(language: str | None, name: str) -> str:
    return TEXTS.get(language or "de", TEXTS["de"]).format(name=name)


class GroupNames:
    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS group_names (scope_id TEXT PRIMARY KEY, name TEXT NOT NULL)")

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.db_path)

    def get(self, scope_id: str) -> str | None:
        with self._connect() as conn:
            row = conn.execute("SELECT name FROM group_names WHERE scope_id = ?", (scope_id,)).fetchone()
        return row[0] if row else None

    def remember(self, scope_id: str, name: str) -> str | None:
        """Stores the name; returns the one stored before (None if there was none)."""
        with self._connect() as conn:
            row = conn.execute("SELECT name FROM group_names WHERE scope_id = ?", (scope_id,)).fetchone()
            conn.execute(
                "INSERT INTO group_names (scope_id, name) VALUES (?, ?)"
                " ON CONFLICT(scope_id) DO UPDATE SET name = excluded.name",
                (scope_id, name),
            )
        return row[0] if row else None

    def forget(self, scope_id: str) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM group_names WHERE scope_id = ?", (scope_id,))
