"""Which chats a release broadcast reaches. No server, no .env: the remote side is a set of temporary databases."""

import base64
import contextlib
import io
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

_fake_config = types.ModuleType("ssh_config")
_fake_config.HOST = "test.invalid"
_fake_config.USER = "tester"
_fake_config.PASSWORD = "invented"
_fake_config.REMOTE_ROOT = "/nowhere"
_fake_config.SU = "su-stub "
# Only while importing: the real ssh_config reads .env.
with mock.patch.dict(sys.modules, {"ssh_config": _fake_config}):
    sys.modules.pop("deploy_stack", None)
    sys.modules.pop("broadcast_changelog", None)
    import broadcast_changelog

sys.path.insert(0, str(Path(__file__).with_name("HouseBotRouter")))
from group_data import GroupDataStore  # noqa: E402

WA_GROUP = "group:111@g.us"
WA_OTHER = "group:222@g.us"
SIGNAL_GROUP = "group:c2lnbmFs"
SIGNAL_LEFT = "group:bGVmdA=="
DIRECT = "dm:+490000001"
DIRECT_OTHER = "dm:+490000002"
CHATS = [WA_GROUP, WA_OTHER, SIGNAL_GROUP, SIGNAL_LEFT, DIRECT, DIRECT_OTHER]


class BroadcastTargetsTest(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.databases = {
            name: str(Path(folder.name) / f"{name}.db")
            for name in ("bot-router", *broadcast_changelog.CONTAINERS.values())
        }
        self._sql("bot-router", "CREATE TABLE group_jobs (scope_id TEXT, job TEXT)")
        self._sql("bot-router", "CREATE TABLE moved_scopes (scope_id TEXT)")
        for container in broadcast_changelog.CONTAINERS.values():
            self._sql(container, "CREATE TABLE chat_admins (scope_id TEXT)")
            self._sql(container, "CREATE TABLE chat_settings (scope_id TEXT, language TEXT)")
        for scope_id in CHATS:
            self._add_chat("chore-bot", scope_id)

    def _sql(self, database: str, statement: str, values: tuple = ()) -> None:
        with contextlib.closing(sqlite3.connect(self.databases[database])) as conn, conn:
            conn.execute(statement, values)

    def _add_chat(self, container: str, scope_id: str) -> None:
        self._sql(container, "INSERT INTO chat_admins VALUES (?)", (scope_id,))
        self._sql(container, "INSERT INTO chat_settings VALUES (?, 'en')", (scope_id,))

    def _run(self, _ssh: object, command: str, *_args: object, **_kwargs: object) -> tuple[int, str, str]:
        """Run the source the server would get, against the temporary database of that container."""
        if "/v1/groups/" in command:
            return 0, '[{"internal_id": "c2lnbmFs", "members": ["x"]}, {"internal_id": "bGVmdA==", "members": []}]', ""
        match = re.search(r"echo (\S+) \| base64 -d \| docker exec -i (\S+) python", command)
        self.assertIsNotNone(match, f"unexpected remote command: {command}")
        result = subprocess.run(
            [sys.executable, "-"],
            input=base64.b64decode(match[1]).decode(),
            env={**os.environ, "DATABASE_PATH": self.databases[match[2]]},
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return 0, "Password: " + result.stdout, ""

    def _broadcast(self) -> tuple[list[tuple[str, str]], str]:
        """What --send would send, as (chat, message), and the printed output."""
        sent = []
        out = io.StringIO()
        with (
            mock.patch.object(broadcast_changelog, "run", self._run),
            mock.patch.object(broadcast_changelog.paramiko, "SSHClient", mock.MagicMock()),
            mock.patch.object(
                broadcast_changelog, "send", lambda _ssh, scope_id, message: sent.append((scope_id, message)) or "200"
            ),
            mock.patch.object(broadcast_changelog.time, "sleep"),
            mock.patch.object(
                broadcast_changelog, "latest_messages", lambda: {"chores-en": "chores news", "rentals-en": "rentals news"}
            ),
            mock.patch.object(sys, "argv", ["broadcast_changelog.py", "--send"]),
            contextlib.redirect_stdout(out),
        ):
            broadcast_changelog.main()
        return sent, out.getvalue()

    def _targets(self) -> list[str]:
        return [scope_id for scope_id, _ in self._broadcast()[0]]

    def test_without_the_new_tables_all_chats_are_targeted_as_before(self) -> None:
        self.assertEqual(self._targets(), [WA_GROUP, WA_OTHER, SIGNAL_GROUP, DIRECT, DIRECT_OTHER])

    def test_with_empty_new_tables_all_chats_are_targeted_as_before(self) -> None:
        GroupDataStore(self.databases["bot-router"])
        self.assertEqual(self._targets(), [WA_GROUP, WA_OTHER, SIGNAL_GROUP, DIRECT, DIRECT_OTHER])

    def test_only_one_of_the_new_tables_exists(self) -> None:
        self._sql("bot-router", "CREATE TABLE silenced_chats (scope_id TEXT)")
        self._sql("bot-router", "INSERT INTO silenced_chats VALUES (?)", (WA_GROUP,))
        self.assertEqual(self._targets(), [WA_OTHER, SIGNAL_GROUP, DIRECT, DIRECT_OTHER])

    def test_chats_with_an_unfinished_job_are_skipped(self) -> None:
        store = GroupDataStore(self.databases["bot-router"])
        store.create_job("ref-a", "delete", "leaving", WA_GROUP, None, "en", "chat")
        store.create_job("ref-b", "restore", "started", DIRECT, None, "en", "operator")
        sent, output = self._broadcast()
        self.assertEqual([scope_id for scope_id, _ in sent], [WA_OTHER, SIGNAL_GROUP, DIRECT_OTHER])
        self.assertIn(f"skip {WA_GROUP} (chores)", output)

    def test_silenced_chats_are_skipped(self) -> None:
        store = GroupDataStore(self.databases["bot-router"])
        store.silence(SIGNAL_GROUP, "leave_failed")
        store.silence(DIRECT, "left")
        self.assertEqual(self._targets(), [WA_GROUP, WA_OTHER, DIRECT_OTHER])

    def test_a_chat_is_skipped_for_every_bot_that_still_has_settings(self) -> None:
        self._add_chat("rental-bot", WA_GROUP)
        self.assertEqual(self._targets().count(WA_GROUP), 2)
        GroupDataStore(self.databases["bot-router"]).silence(WA_GROUP, "leave_failed")
        self.assertNotIn(WA_GROUP, self._targets())

    def test_a_chat_is_targeted_again_once_job_and_silence_are_over(self) -> None:
        store = GroupDataStore(self.databases["bot-router"])
        store.create_job("ref-a", "restore", "started", WA_GROUP, None, "en", "operator")
        store.silence(WA_GROUP, "left")
        store.end_job("ref-a")
        self.assertNotIn(WA_GROUP, self._targets())
        store.end_silence(WA_GROUP)
        self.assertIn(WA_GROUP, self._targets())

    def test_moved_and_switched_chats_are_still_skipped(self) -> None:
        self._sql("bot-router", "INSERT INTO moved_scopes VALUES (?)", (WA_GROUP,))
        self._sql("bot-router", "INSERT INTO group_jobs VALUES (?, 'rentals')", (WA_OTHER,))
        self._add_chat("rental-bot", WA_OTHER)
        sent, _ = self._broadcast()
        self.assertNotIn(WA_GROUP, [scope_id for scope_id, _ in sent])
        self.assertEqual([message for scope_id, message in sent if scope_id == WA_OTHER], ["rentals news"])


if __name__ == "__main__":
    unittest.main()
