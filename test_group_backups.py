"""The operator's script for deleted chats and backups (spec 016). No server, no .env: a fake router answers."""

import contextlib
import io
import json
import os
import re
import shlex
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
_fake_config.SU = "sh -c "
# Only while importing: the real ssh_config reads .env.
with mock.patch.dict(sys.modules, {"ssh_config": _fake_config}):
    sys.modules.pop("deploy_stack", None)
    sys.modules.pop("group_backups", None)
    import group_backups

HERE = Path(__file__).parent
WG = "group:aB+/c2ln=="
WG_WHATSAPP = "group:111@g.us"
HOLIDAY = "group:222@g.us"
DIRECT = "dm:+490000001"
REFERENCE = "G-7K3M9Q"
CHANGING = {"delete", "restore", "remove"}
DELETED = {"reference": REFERENCE, "kind": "delete", "status": "done", "detail": "chores", "warnings": []}
RESTORED = {**DELETED, "kind": "restore"}
RUNNING = {"reference": REFERENCE, "kind": "delete", "status": "running", "state": "removing", "stuck": False}


def chat(scope_id: str, name: str | None, platform: str, **changes: object) -> dict:
    return {
        "id": scope_id, "name": name, "platform": platform, "in_chat": True,
        "active_job": "chores", "bots": ["chores"], "job": None, **changes,
    }


class FakeRouter:
    """Answers operator_cli.py calls. A list of answers for a command is used up one by one."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.output: list[str] = []
        self.answers: dict[str, object] = {
            "chats": {
                "chats": [
                    chat(WG, "WG", "signal"),
                    chat(HOLIDAY, "Ferien", "whatsapp", bots=[], active_job=None),
                    chat(DIRECT, "+490000001", "signal"),
                ],
                "unreadable": [],
            },
            "amounts": {
                "chat": {"id": WG, "name": "WG", "platform": "signal", "in_chat": True},
                "active_job": "chores", "language": "de",
                "bots": {"chores": {"total": 14, "counts": {"chores": 12, "members": 2}, "summary": ["12 Aufgaben"]}},
                "router": {"group_jobs": 1},
            },
            "delete": {"reference": REFERENCE, "status": "running"},
            "list": {"backups": [
                {"reference": REFERENCE, "name": "WG", "platform": "signal", "bots": ["chores", "rentals"],
                 "deleted_at": "2027-03-03T10:15:00Z", "expires_at": "2027-06-01T10:15:00Z", "error": None},
                {"reference": "G-999999", "name": None, "platform": None, "bots": None,
                 "deleted_at": None, "expires_at": None, "error": "the file is damaged"},
            ]},
            "preview": {
                "reference": REFERENCE, "deleted_at": "2027-03-03T10:15:00Z", "expires_at": "2027-06-01T10:15:00Z",
                "active_job": "chores",
                "source": {"scope_id": WG, "name": "WG", "platform": "signal", "language": "de"},
                "target": {"scope_id": HOLIDAY, "name": "Ferien", "platform": "whatsapp"},
                "counts": {"chores": {"chores": 12}, "router": {"group_jobs": 1}},
            },
            "restore": {"reference": REFERENCE, "status": "running", "preview": {}},
            "remove": {"reference": REFERENCE, "status": "removed"},
            "job": DELETED,
            "log": {"events": [
                {"at": "2027-03-03T10:15:00Z", "event": "goodbye_failed", "reference": REFERENCE, "detail": ""},
            ]},
        }

    def run(self, _ssh: object, command: str, timeout: int = 0) -> tuple[int, str, str]:
        assert command.startswith(_fake_config.SU)
        (inner,) = shlex.split(command[len(_fake_config.SU):])
        words = shlex.split(inner)
        assert words[:6] == ["docker", "exec", "-i", "bot-router", "python", "operator_cli.py"], words
        arguments = words[6:]
        self.calls.append(arguments)
        answer = self.answers[arguments[0]]
        if isinstance(answer, list):
            answer = answer.pop(0) if len(answer) > 1 else answer[0]
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, str):
            return 1, answer, ""
        code = 0 if "error" not in answer else 3 if answer["error"] == "no_answer" else 1
        return code, "Password: " + json.dumps(answer) + "\r\n", ""

    @property
    def commands(self) -> list[str]:
        return [call[0] for call in self.calls]

    def changed(self) -> list[list[str]]:
        return [call for call in self.calls if call[0] in CHANGING or "--yes" in call]


class GroupBackupsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.router = FakeRouter()

    def script(self, *arguments: str, answer: object = AssertionError("no question expected")) -> tuple[int, str]:
        """Exit code and output. `answer`: what the operator types, or an exception."""
        out = io.StringIO()
        self.question = None

        def ask(prompt: str = "") -> str:
            self.question = (prompt, out.getvalue(), list(self.router.calls))
            if isinstance(answer, BaseException):
                raise answer
            return answer

        with (
            mock.patch.object(group_backups, "run", self.router.run),
            mock.patch.object(group_backups.paramiko, "SSHClient", mock.MagicMock()),
            mock.patch.object(group_backups.time, "sleep") as self.sleep,
            mock.patch("builtins.input", ask),
            contextlib.redirect_stdout(out),
        ):
            code = group_backups.main(list(arguments))
        return code, out.getvalue()

    # Confirmation: FR23, FR15, FR16

    def test_nothing_changes_without_a_clear_yes(self) -> None:
        commands = (("delete", "WG"), ("restore", REFERENCE, "Ferien"), ("remove", REFERENCE))
        for arguments in commands:
            for answer in ("", "no", "nein", "y", "j", "yes please", EOFError(), KeyboardInterrupt()):
                with self.subTest(arguments=arguments, answer=answer):
                    self.router.calls.clear()
                    code, output = self.script(*arguments, answer=answer)
                    self.assertIsNotNone(self.question)
                    self.assertEqual(self.router.changed(), [])
                    self.assertEqual(code, 1)
                    self.assertIn("Nothing was changed", output)

    def test_yes_and_ja_confirm(self) -> None:
        for answer in ("yes", "ja", " Yes "):
            self.router.calls.clear()
            code, _ = self.script("delete", "WG", answer=answer)
            self.assertEqual((code, self.router.changed()), (0, [["delete", WG, "--yes"]]))
        self.router.calls.clear()
        self.assertEqual(self.script("remove", REFERENCE.lower(), answer="yes")[0], 0)
        self.assertEqual(self.router.changed(), [["remove", REFERENCE, "--yes"]])

    # Deleting: FR23

    def test_chat_and_amounts_are_shown_before_the_question(self) -> None:
        code, output = self.script("delete", "wg", answer="yes")
        _, shown, calls = self.question
        for text in ("WG", "Signal", WG, "chores 12", "members 2"):
            self.assertIn(text, shown)
        self.assertEqual(calls, [["chats"], ["amounts", WG]])
        self.assertEqual(self.router.commands, ["chats", "amounts", "delete", "job"])
        self.assertEqual(code, 0)
        self.assertIn(REFERENCE, output)

    def test_group_the_bot_has_left_is_said_to_get_no_message(self) -> None:
        self.router.answers["amounts"]["chat"]["in_chat"] = False
        self.script("delete", WG, answer="no")
        self.assertIn("no goodbye", self.question[1])

    def test_a_full_id_needs_no_list(self) -> None:
        self.script("delete", WG, answer="yes")
        self.assertEqual(self.router.calls[:2], [["amounts", WG], ["delete", WG, "--yes"]])

    def test_ambiguous_name_is_refused_with_the_ids(self) -> None:
        self.router.answers["chats"]["chats"].append(chat(WG_WHATSAPP, "wg ", "whatsapp"))
        for arguments in (("delete", "WG"), ("restore", REFERENCE, "WG")):
            self.router.calls.clear()
            code, output = self.script(*arguments)
            self.assertEqual((code, self.router.commands), (1, ["chats"]))
            self.assertIn(WG, output)
            self.assertIn(WG_WHATSAPP, output)
            self.assertNotIn(HOLIDAY, output)

    def test_unknown_name_is_refused_and_says_what_was_unreadable(self) -> None:
        self.router.answers["chats"]["unreadable"] = ["whatsapp"]
        self.router.answers["chats"]["chats"].append(chat(WG_WHATSAPP, None, "whatsapp", in_chat=None))
        code, output = self.script("delete", "Nobody")
        self.assertEqual((code, self.router.commands), (1, ["chats"]))
        self.assertIn("No chat", output)
        self.assertIn("whatsapp", output)

    # Waiting for the job

    def test_waits_until_the_job_ends_and_explains_warnings(self) -> None:
        done = {**DELETED, "warnings": ["goodbye_failed", "leave_failed"]}
        no_answer = {"error": "no_answer", "reason": "the router gives no usable answer"}
        self.router.answers["job"] = [RUNNING, no_answer, RUNNING, done]
        code, output = self.script("delete", WG, answer="yes")
        self.assertEqual((code, self.router.commands.count("job")), (0, 4))
        self.assertEqual(self.sleep.call_count, 4)
        self.assertIn("goodbye message could not be sent", output)
        self.assertIn("could not leave the group", output)
        self.assertNotIn("goodbye_failed", output)

        self.router.answers["job"] = {**RESTORED, "warnings": ["announce_failed"]}
        code, output = self.script("restore", REFERENCE, "Ferien", answer="yes")
        self.assertEqual(code, 0)
        self.assertIn("could not be told", output)

    def test_stops_waiting_for_a_stuck_job(self) -> None:
        for command, kind in ((("delete", WG), "delete"), (("restore", REFERENCE, HOLIDAY), "restore")):
            self.router.calls.clear()
            self.router.answers["job"] = [RUNNING, {**RUNNING, "kind": kind, "stuck": True}, DELETED]
            code, output = self.script(*command, answer="yes")
            self.assertEqual((code, self.router.commands.count("job")), (1, 2))
            self.assertIn("stuck", output)

    def test_waiting_has_a_limit(self) -> None:
        self.router.answers["job"] = RUNNING
        code, output = self.script("delete", WG, answer="yes")
        self.assertEqual((code, self.router.commands.count("job")), (1, group_backups.POLLS))
        self.assertIn("still running", output)

        self.router.calls.clear()
        self.router.answers["job"] = TimeoutError()
        code, output = self.script("delete", WG, answer="yes")
        self.assertEqual((code, self.router.commands.count("job")), (1, group_backups.MAX_LOST_POLLS))
        self.assertIn("does not answer", output)

    def test_failed_job(self) -> None:
        self.router.answers["job"] = {**DELETED, "status": "failed", "detail": "backup_file"}
        code, output = self.script("delete", WG, answer="yes")
        self.assertEqual(code, 1)
        self.assertIn("backup file could not be written", output)
        self.router.answers["job"] = {**RESTORED, "status": "failed", "detail": "in_use, rentals"}
        code, output = self.script("restore", REFERENCE, HOLIDAY, answer="yes")
        self.assertEqual(code, 1)
        self.assertIn("already has data (rentals)", output)

    # Refusals and lost answers

    def test_refusal_shows_the_reason(self) -> None:
        self.router.answers["amounts"] = {"error": "no_data", "reason": "nothing is stored for this chat", "part": ""}
        code, output = self.script("delete", WG)
        self.assertEqual(code, 1)
        self.assertIn("nothing is stored for this chat", output)

    def test_lost_answer_to_a_change_is_not_called_a_failure(self) -> None:
        for lost in ({"error": "no_answer", "reason": "no usable answer"}, TimeoutError(), "Password: "):
            self.router.answers["delete"] = lost
            code, output = self.script("delete", WG, answer="yes")
            self.assertEqual(code, 1)
            self.assertIn("may have started", output)

    def test_output_that_is_no_json(self) -> None:
        self.router.answers["list"] = "Password: \r\nError response from daemon: No such container: bot-router\r\n"
        code, output = self.script("list")
        self.assertEqual(code, 1)
        self.assertIn("No such container", output)

    # Backups: FR13, FR15, FR16, FR17

    def test_list_shows_every_field_and_damaged_files(self) -> None:
        code, output = self.script("list")
        self.assertEqual(code, 0)
        for text in (REFERENCE, "WG", "Signal", "chores, rentals", "3 Mar 2027, 11:15", "1 Jun 2027, 12:15",
                     "G-999999", "the file is damaged"):
            self.assertIn(text, output)

    def test_remove_shows_the_backup_first_and_knows_missing_ones(self) -> None:
        self.script("remove", REFERENCE, answer="no")
        self.assertIn("3 Mar 2027", self.question[1])
        code, output = self.script("remove", "G-222222")
        self.assertEqual((code, self.router.changed()), (1, []))
        self.assertIn("No backup G-222222", output)

    def test_preview_asks_nothing_and_changes_nothing(self) -> None:
        code, output = self.script("restore", REFERENCE, "Ferien", "--preview")
        self.assertEqual((code, self.router.calls), (0, [["chats"], ["preview", REFERENCE, HOLIDAY]]))
        for text in ("WG", "Signal", WG, "Ferien", "WhatsApp", HOLIDAY, "chores 12", "3 Mar 2027"):
            self.assertIn(text, output)

    def test_restore_shows_the_preview_before_the_question(self) -> None:
        self.router.answers["job"] = RESTORED
        code, _ = self.script("restore", REFERENCE, "Ferien", answer="yes")
        self.assertIn("chores 12", self.question[1])
        self.assertEqual(self.question[2][-1], ["preview", REFERENCE, HOLIDAY])
        self.assertEqual((code, self.router.changed()), (0, [["restore", REFERENCE, HOLIDAY, "--yes"]]))

    # Lists

    def test_chats(self) -> None:
        self.router.answers["chats"]["chats"] += [
            chat("group:left", None, "signal", in_chat=False), chat("group:busy", "Busy", "signal", job=REFERENCE),
        ]
        code, output = self.script("chats")
        self.assertEqual(code, 0)
        for text in ("WG", WG, "Ferien", HOLIDAY, "WhatsApp", DIRECT, "group:left", REFERENCE):
            self.assertIn(text, output)
        self.assertNotIn("Warning", output)
        self.router.answers["chats"]["unreadable"] = ["rentals", "whatsapp"]
        output = self.script("chats")[1]
        self.assertIn("Warning: no answer from rentals, whatsapp", output)
        self.assertIn("may be missing", output)

    def test_names_cannot_control_the_terminal(self) -> None:
        self.router.answers["chats"]["chats"][0]["name"] = "W\x1b[2J\nG"
        self.assertNotIn("\x1b", self.script("chats")[1])

    def test_log(self) -> None:
        code, output = self.script("log")
        self.assertEqual(code, 0)
        self.assertIn(f"3 Mar 2027, 11:15  {REFERENCE}  goodbye failed", output)

    # The way to the container

    def test_arguments_survive_all_shells(self) -> None:
        nasty = "group:aB+/c=='\"$(echo x) `id`;@g.us \\"
        with tempfile.TemporaryDirectory() as folder:
            docker = Path(folder) / "docker"
            docker.write_text(f"#!{sys.executable}\nimport json, sys\nprint(json.dumps({{'got': sys.argv[1:]}}))\n")
            docker.chmod(0o755)

            def run(_ssh: object, command: str, timeout: int = 0) -> tuple[int, str, str]:
                environment = {**os.environ, "PATH": f"{folder}:{os.environ['PATH']}"}
                result = subprocess.run(command, shell=True, capture_output=True, text=True, env=environment)
                return result.returncode, result.stdout, result.stderr

            with mock.patch.object(group_backups, "run", run):
                got = group_backups.call(None, "amounts", nasty)["got"]
        self.assertEqual(got, ["exec", "-i", "bot-router", "python", "operator_cli.py", "amounts", nasty])


class BackupVolumeTest(unittest.TestCase):
    """NFR2, NFR3. By text: the repo has no YAML parser."""

    def test_named_volume_in_the_router_only(self) -> None:
        compose = (HERE / "docker-compose.yml").read_text(encoding="utf-8")
        services, volumes = compose.split("\nvolumes:\n")
        blocks = dict(re.findall(r"(?ms)^  ([a-z-]+):\n(.*?)(?=^  [a-z-]+:\n|\Z)", services))
        self.assertIn("bot-router", blocks)
        self.assertEqual([name for name, block in blocks.items() if "group-backups" in block], ["bot-router"])
        self.assertIn("      - group-backups:/backups\n", blocks["bot-router"])
        self.assertIn("  group-backups:\n    name: group-backups\n", volumes)


if __name__ == "__main__":
    unittest.main()
