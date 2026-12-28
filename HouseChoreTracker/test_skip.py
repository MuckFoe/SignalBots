"""Spec 004 FR13: `skip <chore>` drops the coming reminder once and keeps the schedule."""

from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

from commands import handle_command
from schedule_utils import parse_schedule
from storage import Storage

GROUP = "skip-group"
SCOPE = f"group:{GROUP}"
ALICE = "sender-alice"


def _text(result: object) -> str:
    if isinstance(result, list):
        return "\n".join(str(part) for part in result)
    if isinstance(result, dict):
        return str(result.get("reply", ""))
    return str(result)


class SkipChoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "chores.db")
        self.storage = Storage(self.db)
        self.addCleanup(self.tmp.cleanup)

    def _add(self, name: str, schedule: str) -> None:
        self.assertTrue(self.storage.add_chore(SCOPE, name, parse_schedule(schedule)))

    def _created_ago(self, name: str, **delta: int) -> None:
        stamp = (datetime.utcnow() - timedelta(**delta)).strftime("%Y-%m-%d %H:%M:%S")
        with sqlite3.connect(self.db) as conn:
            conn.execute("UPDATE chores SET created_at = ? WHERE name = ?", (stamp, name))

    def _due_names(self) -> list[str]:
        return [row["name"] for row in self.storage.due_reminders()]

    def test_overdue_chore_stops_reminding_after_skip(self) -> None:
        self._add("Biokiste", "every 1 day")
        self._created_ago("Biokiste", days=3)
        self.assertEqual(self._due_names(), ["Biokiste"])
        status, _ = self.storage.skip_chore(SCOPE, "biokiste")
        self.assertEqual(status, "ok")
        self.assertEqual(self._due_names(), [])

    def test_skip_does_not_count_as_done(self) -> None:
        self._add("Biokiste", "every 1 day")
        self._created_ago("Biokiste", days=3)
        self.storage.skip_chore(SCOPE, "Biokiste")
        with sqlite3.connect(self.db) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM chore_logs").fetchone()[0], 0)

    def test_skip_before_due_skips_that_occurrence_and_reminds_after(self) -> None:
        self._add("Biokiste", "every 3 days")
        self._created_ago("Biokiste", days=1)  # due in about 2 days
        status, due = self.storage.skip_chore(SCOPE, "Biokiste")
        self.assertEqual(status, "ok")
        self.assertGreater(due, datetime.utcnow())
        with sqlite3.connect(self.db) as conn:
            skipped_at = conn.execute("SELECT skipped_at FROM chores").fetchone()[0]
        # The skipped occurrence passes without a reminder; the following one is a full interval later.
        self.assertEqual(skipped_at, due.strftime("%Y-%m-%d %H:%M:%S"))
        self.assertEqual(self._due_names(), [])

    def test_done_after_skip_clears_the_skip(self) -> None:
        self._add("Biokiste", "every 1 day")
        self._created_ago("Biokiste", days=3)
        self.storage.skip_chore(SCOPE, "Biokiste")
        self.storage.mark_done(SCOPE, "Biokiste", ALICE)
        with sqlite3.connect(self.db) as conn:
            self.assertIsNone(conn.execute("SELECT skipped_at FROM chores").fetchone()[0])

    def test_open_task_cannot_be_skipped(self) -> None:
        self.assertTrue(self.storage.add_chore(SCOPE, "Keller", parse_schedule("none")))
        self.assertEqual(self.storage.skip_chore(SCOPE, "Keller")[0], "no_schedule")

    def test_unknown_chore(self) -> None:
        self.assertEqual(self.storage.skip_chore(SCOPE, "Nope")[0], "not_found")

    def test_command_english_and_german(self) -> None:
        self._add("Biokiste", "every 1 day")
        self._created_ago("Biokiste", days=3)
        with patch.dict(os.environ, {"BOT_REGISTRY": "", "BOT_INSTANCE_ID": "default"}):
            handle_command(self.storage, "language en", ALICE, SCOPE, GROUP)
            reply = _text(handle_command(self.storage, "skip biokiste", ALICE, SCOPE, GROUP))
            self.assertIn("Skipped 'Biokiste'", reply)
            self.assertIn("Usage: skip", _text(handle_command(self.storage, "skip", ALICE, SCOPE, GROUP)))
            self.assertIn("not found", _text(handle_command(self.storage, "skip nope", ALICE, SCOPE, GROUP)).lower())

    def test_command_german(self) -> None:
        self._add("Biokiste", "every 1 day")
        with patch.dict(os.environ, {"BOT_REGISTRY": "", "BOT_INSTANCE_ID": "default"}):
            handle_command(self.storage, "sprache deutsch", ALICE, SCOPE, GROUP)
            reply = _text(handle_command(self.storage, "überspringe Biokiste", ALICE, SCOPE, GROUP))
            self.assertIn("übersprungen", reply)


if __name__ == "__main__":
    unittest.main()
