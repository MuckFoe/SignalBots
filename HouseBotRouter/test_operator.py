"""Spec 016 FR13, FR15–FR17, FR23, NFR2 and NFR5: the operator's endpoints and command line.

Only the network is replaced. The command line talks to the router over a real socket.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

import requests
from werkzeug.serving import make_server

from test_delete_command import ANNA, Network, app, http_answer
from test_restore_jobs import RestoringBots
import operator_cli

SECRET = "Wash the red curtains"
WA_GROUP = "123@g.us"
WA_SCOPE = f"group:{WA_GROUP}"
BOT_WA_ID = "491500000000@c.us"
HERE = Path(__file__).parent


class OperatorNetwork(Network):
    """Adds WhatsApp, imports, and the count without a language."""

    def __init__(self) -> None:
        super().__init__()
        self.bots = RestoringBots([])
        self.languages: dict[str, str] = {}
        self.whatsapp_groups: dict[str, str] = {}
        self.unreadable: set[str] = set()
        self.asked: list[tuple[str, str]] = []

    def get(self, url: str, **_: object) -> requests.Response:
        messenger = "signal" if "/v1/groups/" in url else "whatsapp"
        if messenger in self.unreadable:
            raise requests.ConnectionError("messenger is down")
        if messenger == "signal":
            return super().get(url)
        if urlsplit(url).path.endswith("/me"):
            return http_answer(200, {"id": BOT_WA_ID})
        return http_answer(200, [
            {"id": group, "name": name, "participants": [{"id": BOT_WA_ID}]}
            for group, name in self.whatsapp_groups.items()
        ])

    def _bot(self, job: str, path: str, body: dict) -> requests.Response:
        self.asked.append((job, path))
        if path == "/internal/backup/count":
            body = {**body, "language": body.get("language") or self.languages.get(job, "en")}
        if path != "/internal/backup/import" or (job, path) in self.down:
            return super()._bot(job, path, body)
        try:
            return http_answer(200, self.bots.call(job, path, body))
        except requests.HTTPError as error:
            return error.response


class OperatorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.group = f"operator-{self._testMethodName}"
        self.scope = f"group:{self.group}"
        self.net = OperatorNetwork()
        self.net.groups.add(self.group)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.backups = Path(temp.name) / "backups"
        self.addCleanup(self.forget)
        for patcher in (
            patch("requests.post", self.net.post),
            patch("requests.get", self.net.get),
            patch.object(app.backup_files, "directory", self.backups),
            patch.object(app.app, "logger"),
            patch("werkzeug.serving._log"),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        # Like the real start: Flask's own server on all addresses.
        server = make_server("0.0.0.0", 0, app.app, threaded=True)
        self.port = server.server_port
        threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.fill(self.scope)

    def forget(self) -> None:
        for job in app.group_data_store.jobs():
            app.group_data_store.end_job(job.reference)
        for scope in app.chat_rows.scopes():
            app.chat_rows.delete(scope)

    def fill(self, scope: str) -> None:
        app.router.set_job(scope, "chores")
        self.net.admins["chores", scope] = {ANNA}
        self.net.bots.add("chores", scope, chores=[{"id": 1, "name": SECRET}, {"id": 2, "name": SECRET}])
        self.net.bots.add("rentals", scope, trips=[{"id": 7, "name": SECRET}])

    def cli(self, *arguments: str, code: int = 0) -> dict:
        output = io.StringIO()
        with patch.dict(os.environ, {"BOT_PORT": str(self.port)}), contextlib.redirect_stdout(output):
            exit_code = operator_cli.main(list(arguments))
        answer = json.loads(output.getvalue())
        self.assertEqual(exit_code, code, answer)
        self.assertNotIn(SECRET, output.getvalue())  # NFR2
        return answer

    def refused(self, *arguments: str) -> str:
        answer = self.cli(*arguments, code=1)
        self.assertTrue(answer["reason"])
        return answer["error"]

    def work(self) -> list[tuple[str, str]]:
        before = len(self.net.sent)
        with patch("group_data_jobs.logger"):
            app.group_data_worker.run_pending()
        return self.net.sent[before:]

    def delete(self) -> str:
        reference = self.cli("delete", self.scope, "--yes")["reference"]
        self.work()
        return reference

    def events(self, reference: str) -> list[str]:
        return [event["event"] for event in self.cli("log")["events"] if event["reference"] == reference]

    def assert_untouched(self) -> None:
        self.assertEqual(set(self.net.bots.rows(self.scope)), {"chores", "rentals"})
        self.assertEqual(app.router.get_job(self.scope), "chores")
        self.assertEqual(app.group_data_store.jobs(), [])
        self.assertFalse(self.backups.exists())

    # NFR2

    def test_only_calls_from_inside_the_container_are_answered(self) -> None:
        rules = [rule for rule in app.app.url_map.iter_rules() if rule.rule.startswith("/operator")]
        self.assertGreaterEqual(len(rules), 9)
        headers = {name: "127.0.0.1" for name in ("X-Forwarded-For", "X-Real-IP", "Host")}
        headers["Forwarded"] = "for=127.0.0.1"
        for rule in rules:
            for address in ("172.18.0.1", "192.168.178.20", "::1", ""):
                with self.subTest(rule=rule.rule, address=address):
                    method = "POST" if "POST" in rule.methods else "GET"
                    response = app.app.test_client().open(
                        rule.rule, method=method, headers=headers, environ_base={"REMOTE_ADDR": address},
                        json={"chat": self.scope, "reference": "G-222222"},
                    )
                    self.assertEqual(response.status_code, 403)
                    self.assertEqual(response.get_json()["error"], "forbidden")
        self.assertEqual(self.net.asked, [])
        self.assert_untouched()

    # Chats

    def test_chats_with_data_and_groups_the_bot_is_in(self) -> None:
        self.net.whatsapp_groups[WA_GROUP] = "Ferien"
        left, direct = "group:left-long-ago", f"dm:{ANNA}"
        self.fill(left)
        app.router.set_job(direct, "rentals")
        answer = self.cli("chats")
        self.assertEqual(answer["unreadable"], [])
        chats = {chat["id"]: chat for chat in answer["chats"]}
        self.assertEqual(chats[self.scope], {
            "id": self.scope, "name": "WG", "platform": "signal", "in_chat": True,
            "active_job": "chores", "bots": ["chores", "rentals"], "job": None,
        })
        self.assertEqual(chats[WA_SCOPE], {
            "id": WA_SCOPE, "name": "Ferien", "platform": "whatsapp", "in_chat": True,
            "active_job": None, "bots": [], "job": None,
        })
        self.assertEqual((chats[left]["name"], chats[left]["in_chat"]), (None, False))
        self.assertEqual((chats[direct]["name"], chats[direct]["platform"]), (ANNA, "signal"))
        self.assertEqual(len(chats), 4)

    def test_data_only_a_bot_knows_is_found_while_the_bot_is_in_the_group(self) -> None:
        app.chat_rows.delete(self.scope)
        self.assertEqual(self.cli("chats")["chats"][0]["bots"], ["chores", "rentals"])

    def test_moved_away_group_without_data_is_not_listed(self) -> None:
        with app.chat_rows._transaction() as conn:
            conn.execute("INSERT INTO moved_scopes (scope_id, moved_to) VALUES ('group:old', ?)", (self.scope,))
        self.assertEqual([chat["id"] for chat in self.cli("chats")["chats"]], [self.scope])
        self.assertEqual(self.refused("delete", "group:old", "--yes"), "no_data")

    def test_group_that_does_not_tell_if_the_bot_is_in_it(self) -> None:
        self.net.whatsapp_groups[WA_GROUP] = "Ferien"
        listed = [{"id": WA_GROUP, "name": "Ferien", "unknown": True}]
        with patch.object(app.whatsapp, "list_groups", return_value=listed):
            answer = self.cli("chats")
        chats = {chat["id"]: chat for chat in answer["chats"]}
        self.assertEqual((chats[WA_SCOPE]["name"], chats[WA_SCOPE]["in_chat"]), ("Ferien", None))
        self.assertEqual(answer["unreadable"], [])

    def test_unreadable_messenger_or_bot_is_marked(self) -> None:
        self.fill(WA_SCOPE)
        self.net.unreadable = {"whatsapp"}
        self.net.down = {("rentals", "/internal/backup/count")}
        answer = self.cli("chats")
        self.assertEqual(answer["unreadable"], ["rentals", "whatsapp"])
        chats = {chat["id"]: chat for chat in answer["chats"]}
        self.assertEqual((chats[WA_SCOPE]["name"], chats[WA_SCOPE]["in_chat"]), (None, None))
        self.assertEqual((chats[self.scope]["name"], chats[self.scope]["in_chat"]), ("WG", True))
        self.assertEqual(chats[self.scope]["bots"], ["chores"])
        # A bot that hangs costs its time limit once, not once per chat.
        self.assertEqual(self.net.asked.count(("rentals", "/internal/backup/count")), 1)

    # Deleting: FR23

    def test_amounts_change_nothing(self) -> None:
        self.net.languages = {"chores": "de"}
        self.assertEqual(self.cli("amounts", self.scope), {
            "chat": {"id": self.scope, "name": "WG", "platform": "signal", "in_chat": True},
            "active_job": "chores",
            "language": "de",
            "bots": {
                "chores": {"total": 1, "counts": {"x": 1}, "summary": ["2 Aufgaben"]},
                "rentals": {"total": 1, "counts": {"x": 1}, "summary": ["1 Reisen"]},
            },
            "router": {"group_jobs": 1},
        })
        self.assertEqual(self.work(), [])
        self.assert_untouched()

    def test_operator_deletes_a_group(self) -> None:
        self.net.languages = {"chores": "de", "rentals": "en"}
        answer = self.cli("delete", self.scope, "--yes")
        reference = answer["reference"]
        self.assertEqual(answer, {"reference": reference, "status": "running"})
        running = self.cli("job", reference)
        self.assertEqual((running["status"], running["kind"], running["state"]), ("running", "delete", "confirmed"))
        self.assertEqual(self.cli("chats")["chats"][0]["job"], reference)

        (target, goodbye), = self.work()
        self.assertEqual(target, self.group)
        self.assertIn("Ich verlasse jetzt die Gruppe", goodbye)
        self.assertNotIn(self.group, self.net.groups)
        self.assertEqual(self.net.bots.rows(self.scope), {})
        self.assertIsNone(app.router.get_job(self.scope))
        self.assertEqual([path.name for path in self.backups.iterdir()], [f"{reference}.json"])
        self.assertEqual(app.backup_files.read(reference)["parts"]["chores"]["counts"], {"chores": 2})
        self.assertEqual(self.cli("job", reference), {
            "reference": reference, "kind": "delete", "status": "done", "detail": "chores, rentals", "warnings": [],
        })

    def test_group_the_bot_has_left_is_deleted_without_a_message(self) -> None:
        self.net.groups.clear()
        self.assertIs(self.cli("amounts", self.scope)["chat"]["in_chat"], False)
        reference = self.cli("delete", self.scope, "--yes")["reference"]
        self.assertEqual(self.work(), [])
        self.assertEqual(self.net.bots.rows(self.scope), {})
        self.assertEqual(self.cli("job", reference)["status"], "done")
        self.assertEqual(len(self.cli("list")["backups"]), 1)

    def test_language_of_a_chat_without_active_bot_comes_from_a_bot_with_data(self) -> None:
        app.chat_rows.delete(self.scope)
        self.net.admins.clear()
        self.net.bots.data["chores"].clear()
        self.net.languages = {"rentals": "de"}
        self.assertEqual(self.cli("amounts", self.scope)["language"], "de")

    def test_nothing_happens_without_confirmation(self) -> None:
        reference = "G-222222"
        for arguments in (("delete", self.scope), ("restore", reference, self.scope), ("remove", reference)):
            self.assertEqual(self.refused(*arguments), "not_confirmed")
        self.assertEqual(self.net.asked, [])
        self.assertEqual(self.work(), [])
        self.assert_untouched()

    def test_deletions_that_are_refused(self) -> None:
        self.assertEqual(self.refused("delete", "group:nobody-knows-it", "--yes"), "no_data")
        self.assertEqual(self.refused("delete", "WG", "--yes"), "bad_chat")
        self.net.down = {("expenses", "/internal/backup/count")}
        answer = self.cli("delete", self.scope, "--yes", code=1)
        self.assertEqual((answer["error"], answer["part"]), ("unreachable", "expenses"))
        self.net.down.clear()
        self.net.unreadable = {"signal"}
        self.assertIsNone(self.cli("amounts", self.scope)["chat"]["in_chat"])
        self.assertEqual(self.refused("delete", self.scope, "--yes"), "group_list")
        self.net.unreadable.clear()
        self.assert_untouched()
        self.cli("delete", self.scope, "--yes")
        self.assertEqual(self.refused("delete", self.scope, "--yes"), "busy")

    # Job status

    def test_failed_and_stuck_deletions(self) -> None:
        self.net.down = {("chores", "/internal/backup/export")}
        failed = self.cli("job", self.delete())
        self.assertEqual((failed["status"], failed["detail"]), ("failed", "chores"))
        self.assert_untouched()

        self.net.down = {("rentals", "/internal/backup/delete")}
        reference = self.delete()
        stuck = self.cli("job", reference)
        self.assertEqual((stuck["status"], stuck["state"], stuck["stuck"]), ("running", "removing", True))
        self.assertEqual(self.refused("remove", reference, "--yes"), "busy")
        self.assertTrue((self.backups / f"{reference}.json").exists())
        self.net.down.clear()
        self.work()
        done = self.cli("job", reference)
        self.assertEqual((done["status"], done["warnings"]), ("done", []))

    def test_failed_goodbye_or_leaving_is_only_a_warning(self) -> None:
        def fail(_: str) -> None:
            raise requests.ConnectionError("cannot send")

        self.net.on_send, self.net.can_leave = fail, False
        answer = self.cli("job", self.delete())
        self.assertEqual((answer["status"], answer["warnings"]), ("done", ["goodbye_failed", "leave_failed"]))
        app.group_data_store.end_silence(self.scope)

    def test_status_is_that_of_the_latest_job(self) -> None:
        store, reference = app.group_data_store, "G-333333"
        for event, expected in (
            ("deleted", ("delete", "done", [])),
            ("goodbye_failed", ("delete", "done", ["goodbye_failed"])),
            ("undo_failed", ("delete", "done", ["goodbye_failed"])),
            ("restore_failed", ("restore", "failed", [])),
            ("announce_failed", ("restore", "failed", [])),
            ("restored", ("restore", "done", ["announce_failed"])),
            ("removed", ("restore", "done", ["announce_failed"])),
        ):
            store.add_event(event, reference)
            answer = self.cli("job", reference)
            self.assertEqual((answer["kind"], answer["status"], answer["warnings"]), expected, event)
        self.assertEqual(self.refused("job", "G-444444"), "not_found")

    # Backups: FR13, FR15

    def test_list_and_remove(self) -> None:
        reference = self.delete()
        (self.backups / "G-999999.json").write_text(SECRET)
        good, damaged = self.cli("list")["backups"]
        document = app.backup_files.read(reference)
        self.assertEqual(good, {
            "reference": reference, "name": "WG", "platform": "signal", "bots": ["chores", "rentals"],
            "deleted_at": document["deleted_at"], "expires_at": document["expires_at"], "error": None,
        })
        self.assertEqual(damaged["reference"], "G-999999")
        self.assertIn("damaged", damaged["error"])

        self.assertEqual(self.cli("remove", reference.lower(), "--yes"), {"reference": reference, "status": "removed"})
        self.assertEqual([entry["reference"] for entry in self.cli("list")["backups"]], ["G-999999"])
        self.assertEqual(self.events(reference), ["deleted", "removed"])
        self.assertEqual(self.refused("remove", reference, "--yes"), "backup")
        self.assertEqual(self.refused("remove", "../router", "--yes"), "backup")
        self.assertEqual(self.events(reference), ["deleted", "removed"])

    def test_log_names_no_chat(self) -> None:
        reference = self.delete()
        event = next(event for event in self.cli("log")["events"] if event["reference"] == reference)
        self.assertEqual(set(event), {"at", "event", "reference", "detail"})
        self.assertNotIn(self.group, json.dumps(self.cli("log")))

    # Restoring: FR16, FR17

    def test_preview_then_restore_into_a_whatsapp_group(self) -> None:
        reference = self.delete()
        self.net.whatsapp_groups[WA_GROUP] = "Neue WG"
        sent = len(self.net.sent)
        preview = self.cli("preview", reference, WA_SCOPE)
        self.assertEqual(preview["source"]["name"], "WG")
        self.assertEqual(preview["target"], {"scope_id": WA_SCOPE, "name": "Neue WG", "platform": "whatsapp"})
        self.assertEqual(preview["counts"]["chores"], {"chores": 2})
        self.assertEqual(self.net.bots.rows(WA_SCOPE), {})
        self.assertEqual(app.group_data_store.jobs(), [])
        self.assertEqual(len(self.net.sent), sent)

        started = self.cli("restore", reference, WA_SCOPE, "--yes")
        self.assertEqual(started, {"reference": reference, "status": "running", "preview": preview})
        self.assertEqual(self.refused("remove", reference, "--yes"), "busy")
        with patch.object(app.whatsapp, "send_message"):
            self.work()
        self.assertEqual(set(self.net.bots.rows(WA_SCOPE)), {"chores", "rentals"})
        answer = self.cli("job", reference)
        self.assertEqual((answer["kind"], answer["status"]), ("restore", "done"))

    def test_refused_restore_says_why(self) -> None:
        reference = self.delete()
        for command in (("preview",), ("restore", "--yes")):
            arguments = (command[0], reference, WA_SCOPE, *command[1:])
            self.assertEqual(self.refused(*arguments), "not_member")
        self.net.whatsapp_groups[WA_GROUP] = "Neue WG"
        self.net.bots.add("rentals", WA_SCOPE, trips=[{"id": 1}])
        answer = self.cli("restore", reference, WA_SCOPE, "--yes", code=1)
        self.assertEqual((answer["error"], answer["part"]), ("in_use", "rentals"))
        self.assertEqual(app.group_data_store.jobs(), [])

    # Command line

    def test_unexpected_error_is_json_without_details(self) -> None:
        with patch.object(app.backup_files, "list", side_effect=ValueError(SECRET)):
            self.assertEqual(self.cli("list", code=1)["error"], "error")

    def test_runs_as_a_program_past_any_proxy(self) -> None:
        def run(port: int, *arguments: str) -> tuple[int, dict]:
            environment = {**os.environ, "BOT_PORT": str(port), "HTTP_PROXY": "http://127.0.0.1:9", "NO_PROXY": ""}
            result = subprocess.run(
                [sys.executable, str(HERE / "operator_cli.py"), *arguments],
                capture_output=True, text=True, env=environment, timeout=60,
            )
            self.assertEqual(len(result.stdout.splitlines()), 1, result.stderr)
            return result.returncode, json.loads(result.stdout)

        self.assertEqual(run(self.port, "list"), (0, {"backups": []}))
        self.assertEqual(run(self.port, "amounts", "nonsense")[0], 1)
        code, answer = run(self.port, "explode")
        self.assertEqual((code, answer["error"]), (2, "usage"))
        code, answer = run(1, "list")
        self.assertEqual((code, answer["error"]), (3, "no_answer"))


if __name__ == "__main__":
    unittest.main()
