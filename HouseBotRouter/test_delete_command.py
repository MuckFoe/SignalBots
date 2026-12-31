"""Spec 016 FR1–FR4, FR10, FR12: deleting a chat with a command, from the webhook to the messenger.

Only the network is replaced, so the router, its worker and the messenger clients run for real.
"""

from __future__ import annotations

import base64
import json
import os
import sqlite3
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

import requests

os.environ.setdefault("SIGNAL_BOT_NUMBER", "+491500000000")
os.environ.setdefault("DATABASE_PATH", os.path.join(tempfile.mkdtemp(), "router.db"))

with patch("dotenv.load_dotenv"):
    import app  # noqa: E402
from group_router import job_picker_text  # noqa: E402
from test_group_data_jobs import FakeBots  # noqa: E402

ANNA, BEN = "+491700000001", "+491700000002"
NOW = datetime(2027, 3, 3, 10, 15, tzinfo=timezone.utc)
SUMMARY = {"chores": "2 Aufgaben", "rentals": "1 Reisen", "expenses": "3 Ausgaben"}


def http_answer(status: int, body: object) -> requests.Response:
    response = requests.Response()
    response.status_code = status
    response._content = json.dumps(body).encode()
    return response


class Network:
    """Bots and the Signal service, as the router reaches them over HTTP."""

    def __init__(self) -> None:
        self.bots = FakeBots([])
        self.jobs = {urlsplit(url).netloc: job for job, url in app.router.bot_urls.items()}
        self.admins: dict[tuple[str, str], set[str]] = {}
        self.language = "de"
        self.down: set[tuple[str, str]] = set()
        self.handled: list[tuple[str, str]] = []
        self.on_handle = lambda message: {"reply": f"bot: {message}"}
        self.on_send = lambda message: None
        self.sent: list[tuple[str, str]] = []
        self.groups: set[str] = set()
        self.can_leave = True

    def post(self, url: str, json: dict | None = None, **_: object) -> requests.Response:
        address = urlsplit(url)
        job = self.jobs.get(address.netloc)
        if job:
            return self._bot(job, address.path, json)
        if address.path == "/v2/send":
            self.on_send(json["message"])
            target = json["recipients"][0]
            if target.startswith("group."):
                target = base64.b64decode(target.removeprefix("group.")).decode()
            self.sent.append((target, json["message"]))
            return http_answer(201, {})
        if address.path.endswith("/quit"):
            group = base64.b64decode(address.path.split("/")[-2].removeprefix("group.")).decode()
            if not self.can_leave:
                return http_answer(400, {})
            self.groups.discard(group)
            return http_answer(204, {})
        raise AssertionError(url)

    def get(self, url: str, **_: object) -> requests.Response:
        assert "/v1/groups/" in url, url
        return http_answer(200, [{"internal_id": group, "name": "WG", "member": True} for group in self.groups])

    def _bot(self, job: str, path: str, body: dict) -> requests.Response:
        if (job, path) in self.down:
            raise requests.ConnectionError("bot is down")
        scope = body["scope_id"]
        if path == "/internal/scope":
            admins = self.admins.get((job, scope), set())
            return http_answer(200, {
                "has_admins": bool(admins), "is_admin": body.get("sender") in admins, "language": self.language,
            })
        if path == "/internal/handle":
            self.handled.append((job, body["message"]))
            return http_answer(200, {"status": "processed", **self.on_handle(body["message"])})
        if path == "/internal/merge_member":
            return http_answer(200, {})
        if path == "/internal/backup/count":
            has_data = bool(self.bots.data[job].get(scope))
            return http_answer(200, {
                "counts": {"x": 1} if has_data else {}, "total": int(has_data),
                "summary": [SUMMARY[job]] if has_data else [], "language": body["language"],
            })
        try:
            answer = self.bots.call(job, path, body)
            if path == "/internal/backup/delete":
                self.admins.pop((job, scope), None)
            return http_answer(200, answer)
        except requests.HTTPError as error:
            return http_answer(error.response.status_code, {"error": "changed"})


class DeleteCommandTests(unittest.TestCase):
    def setUp(self) -> None:
        self.group = f"delete-{self._testMethodName}"
        self.scope = f"group:{self.group}"
        self.now = NOW
        self.net = Network()
        self.net.groups.add(self.group)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.backups = Path(temp.name) / "backups"
        for patcher in (
            patch("requests.post", self.net.post),
            patch("requests.get", self.net.get),
            patch.object(app.backup_files, "directory", self.backups),
            patch.object(app.group_data_store, "_clock", lambda: self.now),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(self.forget_unfinished)
        self.set_up(self.scope)

    def forget_unfinished(self) -> None:
        for job in app.group_data_store.jobs():
            app.group_data_store.end_job(job.reference)
        while not app.outbound_messages.empty():
            app.outbound_messages.get()

    def set_up(self, scope: str, admins: set[str] = frozenset({ANNA})) -> None:
        app.router.set_job(scope, "chores")
        self.net.admins["chores", scope] = set(admins)
        self.net.bots.add("chores", scope, chores=[{"id": 1}, {"id": 2}])
        self.net.bots.add("rentals", scope, trips=[{"id": 7}])

    def post(self, sender: str, message: str, group: str | None) -> dict:
        data = {"message": message, **({"groupInfo": {"groupId": group}} if group else {})}
        response = app.app.test_client().post(
            "/webhook", json={"envelope": {"sourceNumber": sender, "dataMessage": data}}
        )
        self.assertEqual(response.status_code, 200)
        return response.get_json()

    def deliver(self) -> list[str]:
        """Send what is queued; the new messages, in order."""
        before = len(self.net.sent)
        while not app.outbound_messages.empty():
            app._send_next()
        return [message for _, message in self.net.sent[before:]]

    def say(self, sender: str, message: str, direct: bool = False) -> str:
        self.post(sender, message, None if direct else self.group)
        return "\n".join(self.deliver())

    def work(self) -> list[str]:
        before = len(self.net.sent)
        app.group_data_worker.run_pending()
        return [message for _, message in self.net.sent[before:]]

    def rows(self, scope: str) -> list[str]:
        """Router tables that still name the chat."""
        with sqlite3.connect(app.DATABASE_PATH) as conn:
            tables = [row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
            return [
                table for table in tables
                if any(scope in map(str, row) for row in conn.execute(f'SELECT * FROM "{table}"'))
            ]

    def assert_untouched(self, scope: str | None = None) -> None:
        scope = scope or self.scope
        self.assertEqual(set(self.net.bots.rows(scope)), {"chores", "rentals"})
        self.assertEqual(app.router.get_job(scope), "chores")
        self.assertIsNone(app.group_data_store.job_for(scope))
        self.assertFalse(self.backups.exists())

    # FR1, FR2

    def test_question_lists_the_data_of_every_bot_and_changes_nothing(self) -> None:
        question = self.say(ANNA, "admin gruppe löschen")
        for part in ("- 2 Aufgaben\n- 1 Reisen\n- alle Einstellungen", "verlasse ich die Gruppe", "90 Tage", "ja löschen"):
            self.assertIn(part, question)
        self.assertNotIn("Ausgaben", question)
        self.assertEqual(self.work(), [])
        self.assert_untouched()

    def test_question_is_in_the_language_of_the_group(self) -> None:
        self.net.language = "en"
        self.assertIn("yes delete", self.say(ANNA, "admin gruppe löschen"))

    def test_only_admins_may_ask_where_there_are_admins(self) -> None:
        self.assertIn("nur Admins", self.say(BEN, "admin delete group"))
        self.assertEqual(self.say(BEN, "ja löschen"), "bot: ja löschen")
        self.assert_untouched()

    def test_anyone_may_ask_where_there_are_no_admins(self) -> None:
        self.net.admins.clear()
        self.assertIn("ja löschen", self.say(BEN, "admin delete group"))

    def test_anyone_may_delete_a_direct_chat(self) -> None:
        scope = f"dm:{BEN}"
        self.set_up(scope)
        question = self.say(BEN, "admin delete group", direct=True)
        self.assertIn("schicke ich dir hier nichts mehr", question)

    def test_no_question_while_a_bot_cannot_say_what_it_holds(self) -> None:
        self.net.down.add(("rentals", "/internal/backup/count"))
        with self.assertLogs(app.app.logger, "ERROR"):
            self.assertIn("Alle Daten sind noch da", self.say(ANNA, "admin delete group"))
        self.assertEqual(self.say(ANNA, "ja löschen"), "bot: ja löschen")
        self.assert_untouched()

    # FR3

    def test_only_the_person_who_asked_can_confirm(self) -> None:
        self.say(ANNA, "admin delete group")
        self.assertIn("nur, wer danach gefragt hat", self.say(BEN, "ja löschen"))
        self.assertEqual(self.say(BEN, "nein"), "bot: nein")
        self.assert_untouched()
        self.assertEqual(self.say(ANNA, "ist gut"), "bot: ist gut")
        self.now += timedelta(minutes=9)
        self.assertEqual(self.say(ANNA, "ja löschen"), "")
        self.assertIsNotNone(app.group_data_store.job_for(self.scope))

    def test_too_late_or_cancelled(self) -> None:
        self.say(ANNA, "admin delete group")
        self.now += timedelta(minutes=11)
        self.assertEqual(self.say(ANNA, "ja löschen"), "bot: ja löschen")
        self.say(ANNA, "admin delete group")
        self.assertIn("Es wurde nichts gelöscht", self.say(ANNA, "abbrechen"))
        self.assertEqual(self.say(ANNA, "ja löschen"), "bot: ja löschen")
        self.assertEqual(self.say(ANNA, "nein"), "bot: nein")
        self.assert_untouched()

    def test_an_open_bot_switch_gets_its_answer_first(self) -> None:
        self.say(ANNA, "admin delete group")
        self.say(ANNA, "admin bot wechseln")
        self.assertIn("bleibt bei", self.say(ANNA, "nein"))
        self.say(ANNA, "admin bot wechseln")
        self.assertEqual(self.say(ANNA, "ja löschen"), "")
        self.assertIsNotNone(app.group_data_store.job_for(self.scope))

    # FR4

    def test_action_from_a_bot_only_asks(self) -> None:
        self.net.on_handle = lambda message: {"action": "delete_group", "reply": ""}
        self.assertIn("nur Admins", self.say(BEN, "wir brauchen dich nicht mehr"))
        self.assertIn("- 2 Aufgaben", self.say(ANNA, "wir brauchen dich nicht mehr"))
        self.assert_untouched()
        self.say(ANNA, "ja löschen")
        self.assertIsNotNone(app.group_data_store.job_for(self.scope))

    # The deletion, FR7, FR10, FR12

    def delete(self, direct: bool = False) -> list[str]:
        self.say(ANNA, "admin delete group", direct)
        self.assertEqual(self.say(ANNA, "ja löschen", direct), "")
        return self.work()

    def test_group_is_deleted_and_stays_silent(self) -> None:
        goodbye = self.delete()
        self.assertEqual(len(goodbye), 1)
        self.assertIn("ist gelöscht", goodbye[0])
        self.assertEqual(self.net.bots.rows(self.scope), {})
        self.assertEqual(len(list(self.backups.glob("G-*.json"))), 1)
        self.assertNotIn(self.group, self.net.groups)
        self.assertEqual(self.rows(self.scope), ["silenced_chats"])
        self.assertEqual(self.post(ANNA, "list", self.group), {"status": "ignored_deleted"})
        self.assertEqual(self.deliver(), [])
        self.assertEqual(self.rows(self.scope), ["silenced_chats"])
        # Added again later: a new group.
        self.now += timedelta(seconds=61)
        app.group_data_store.end_left()
        self.assertEqual(self.say(ANNA, "list"), job_picker_text("list"))

    def test_group_that_cannot_be_left_stays_silent(self) -> None:
        self.net.can_leave = False
        with self.assertLogs("group_data_jobs"):
            self.delete()
        self.assertEqual(app.group_data_store.silenced("leave_failed")[-1:], [self.scope])
        self.assertEqual(self.say(ANNA, "admin delete group"), "")
        app.group_data_store.end_silence(self.scope)

    def test_deleted_direct_chat_starts_again_with_the_picker(self) -> None:
        scope = f"dm:{ANNA}"
        self.set_up(scope)
        self.assertEqual(len(self.delete(direct=True)), 1)
        self.assertEqual(self.rows(scope), [])
        self.assertEqual(self.say(ANNA, "hallo", direct=True), job_picker_text("hallo"))

    def test_changed_data_is_exported_again(self) -> None:
        # The bot answers 409 over HTTP; the worker must see it as such.
        def change(job: str) -> None:
            self.net.bots.before_delete = lambda job: None
            self.net.bots.data[job][self.scope]["chores"].append({"id": 3})

        self.net.bots.before_delete = change
        self.assertEqual(len(self.delete()), 1)
        self.assertEqual(self.net.bots.rows(self.scope), {})

    def test_messages_and_waiting_replies_are_dropped_while_a_job_runs(self) -> None:
        self.post(ANNA, "list", self.group)
        self.ask_and_confirm()
        self.assertEqual(self.deliver(), [])
        self.assertEqual(self.post(BEN, "list", self.group), {"status": "ignored_deleted"})
        self.assertEqual(self.deliver(), [])

    def ask_and_confirm(self) -> None:
        self.post(ANNA, "admin delete group", self.group)
        self.post(ANNA, "ja löschen", self.group)

    def test_group_being_deleted_cannot_be_moved(self) -> None:
        code = app.migration_store.create_code(self.scope, self.group, "chores", "signal", ANNA, "de")
        self.ask_and_confirm()
        self.post(ANNA, f"umzug {code}", "delete-new-home")
        self.assertIn("ungültig", "\n".join(self.deliver()))

    # Requests that a deletion overtook

    def test_reply_queued_before_the_deletion_never_follows_the_goodbye(self) -> None:
        scope = f"dm:{ANNA}"
        self.set_up(scope)
        self.post(ANNA, "list", None)
        self.post(ANNA, "admin delete group", None)
        self.post(ANNA, "ja löschen", None)
        self.assertEqual(len(self.work()), 1)
        self.assertEqual(self.deliver(), [])

    def test_goodbye_waits_for_a_message_that_is_just_being_sent(self) -> None:
        scope = f"dm:{ANNA}"
        self.set_up(scope)
        self.say(ANNA, "admin delete group", direct=True)
        self.post(ANNA, "list", None)
        sending, finish = threading.Event(), threading.Event()

        def on_send(message: str) -> None:
            if message == "bot: list":
                sending.set()
                finish.wait(5)

        self.net.on_send = on_send
        sender = threading.Thread(target=app._send_next)
        sender.start()
        self.assertTrue(sending.wait(5))
        self.post(ANNA, "ja löschen", None)
        worker = threading.Thread(target=app.group_data_worker.run_pending)
        worker.start()
        worker.join(0.2)
        finish.set()
        sender.join(5)
        worker.join(5)
        last_two = [message for _, message in self.net.sent[-2:]]
        self.assertEqual(last_two[0], "bot: list")
        self.assertIn("ist gelöscht", last_two[1])

    def test_request_finishing_after_the_deletion_says_and_leaves_nothing(self) -> None:
        def overtaken(message: str) -> dict:
            self.net.on_handle = lambda message: {"reply": f"bot: {message}"}
            self.delete()
            app.router.set_job(self.scope, "chores")  # whatever the request still writes
            return {"reply": "late"}

        self.net.on_handle = overtaken
        self.post(BEN, "list", self.group)
        self.assertEqual(self.deliver(), [])
        self.assertEqual(self.rows(self.scope), ["silenced_chats"])

    def test_late_request_does_not_disturb_the_new_chat(self) -> None:
        scope = f"dm:{ANNA}"
        self.set_up(scope)
        fresh: list[str] = []

        def overtaken(message: str) -> dict:
            self.net.on_handle = lambda message: {"reply": f"bot: {message}"}
            self.delete(direct=True)
            self.post(ANNA, "ferien", None)
            fresh.append(scope)
            return {"reply": "late"}

        self.net.on_handle = overtaken
        self.post(ANNA, "list", None)
        self.assertEqual(fresh, [scope])
        messages = self.deliver()
        self.assertEqual(len(messages), 1)
        self.assertIn("Ferienunterkunft-Beobachtung", messages[0])
        self.assertEqual(app.router.get_job(scope), "rentals")

    def test_failed_deletion_keeps_the_rows_of_the_router(self) -> None:
        def overtaken(message: str) -> dict:
            self.net.on_handle = lambda message: {"reply": f"bot: {message}"}
            self.net.down.add(("rentals", "/internal/backup/export"))
            with self.assertLogs("group_data_jobs", "ERROR"):
                self.assertIn("Alle Daten sind noch da", self.delete()[0])
            return {"reply": "late"}

        self.net.on_handle = overtaken
        self.assertEqual(self.say(BEN, "list"), "late")
        self.assert_untouched()

    def test_late_request_keeps_what_was_restored_meanwhile(self) -> None:
        def overtaken(message: str) -> dict:
            self.net.on_handle = lambda message: {"reply": f"bot: {message}"}
            part = app.chat_rows.export(self.scope)
            self.delete()
            app.chat_rows.load(part, self.scope, self.scope, [], "de")
            return {"reply": "late"}

        self.net.on_handle = overtaken
        self.assertEqual(self.say(BEN, "list"), "")
        self.assertEqual(app.router.get_job(self.scope), "chores")

    def test_import_starts_no_worker(self) -> None:
        self.assertNotIn("group-data", [thread.name for thread in threading.enumerate()])


if __name__ == "__main__":
    unittest.main()
