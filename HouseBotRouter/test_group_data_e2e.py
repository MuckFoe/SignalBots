"""Spec 016 FR5, FR7, FR12, FR16, FR21 and NFR1, end to end.

The router and all bots run as separate processes, as on the server, each with a temporary
database. People write through the webhooks; answers arrive at a fake server that plays Signal,
WhatsApp and a rental site. The children get a complete environment of their own, never read a
.env, and cannot connect to anything but this machine: an attempt is refused and fails the test.

Bots work on a clock of minutes. Nothing here waits for it: a restarted bot makes its first pass
at once, and rows are made older in the database where time has to pass.
"""

from __future__ import annotations

import base64
import contextlib
import itertools
import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from datetime import date, datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

import requests

from group_router import job_picker_text
from test_delete_command import app  # the router's module, imported without a .env

ROOT = Path(__file__).resolve().parent.parent
FOLDERS = {"chores": "HouseChoreTracker", "rentals": "HouseRentalTracker", "expenses": "HouseExpenseTracker"}
URL_SETTINGS = {"chores": "CHORE_BOT_URL", "rentals": "RENTAL_BOT_URL", "expenses": "EXPENSE_BOT_URL"}
WAIT_SECONDS = 20

BOT_NUMBER, BOT_WA_ID = "+491500000000", "491500000000@c.us"
ANNA, BEN, CARLA = "+491700000001", "+491700000002", "+491700000003"
DORA = "+491700000004"  # only writes: the bots have no row of hers besides the contact
UUIDS = {number: f"00000000-0000-4000-8000-{number[-12:]}" for number in (ANNA, BEN, CARLA, DORA)}

GROUP_A, GROUP_B, GROUP_NEW = "QWxwaGE=", "QmVydGE=", "120363000000000001@g.us"
A, B, NEW = (f"group:{group}" for group in (GROUP_A, GROUP_B, GROUP_NEW))

# Not in a restored chat: open questions, and what only the deleted group itself had.
NOT_IMPORTED = {"reset_requests"}
SHARED = {"contacts", "chat_groups", "bot_state"}
# May differ after a restore, because time went on.
MAY_DIFFER = {"chores": {"last_reminded_at", "vacation_delay_seconds"}, "trips": {"ended_notified"},
              "stay_changes": {"sent_at"}, "member_vacations": {"status", "ended_at"}}

# Runs an app.py like `python app.py`, but without .env and without a way out of this machine.
START = """
import os, runpy, socket, sys
import dotenv
dotenv.load_dotenv = lambda *args, **kwargs: False
LOCAL = {"127.0.0.1", "localhost", "", None}
def check(host):
    if host not in LOCAL:
        with open(os.environ["E2E_BLOCKED"], "a") as log:
            print(host, file=log)
        raise OSError("blocked by the test")
def guard(name):
    real = getattr(socket.socket, name)
    def guarded(self, address):
        check(address[0] if isinstance(address, tuple) else None)
        return real(self, address)
    setattr(socket.socket, name, guarded)
guard("connect")
guard("connect_ex")
lookup = socket.getaddrinfo
def getaddrinfo(host, *args, **kwargs):
    check(host)
    return lookup(host, *args, **kwargs)
socket.getaddrinfo = getaddrinfo
sys.path[0] = os.getcwd()
runpy.run_path("app.py", run_name="__main__")
"""


class FakeServer(ThreadingHTTPServer):
    """Signal, WhatsApp and a rental site."""

    daemon_threads = True

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        self.changed = threading.Condition()
        self.sent: list[tuple[str, str]] = []  # (chat, text)
        self.groups = {GROUP_A: "Haus Alpha", GROUP_B: "Haus Berta"}
        self.left: list[str] = []
        self.prices = {"see": 700, "wald": 500}
        self.unknown: list[str] = []
        threading.Thread(target=self.serve_forever, args=(0.02,), daemon=True).start()

    def answer(self, method: str, path: str, body: dict) -> tuple[int, object]:
        parts = [unquote(part) for part in path.strip("/").split("/")]
        with self.changed:
            if path == "/v2/send":
                return self._message(_group_of(body["recipients"][0]), body["message"])
            if path == "/api/sendText":
                return self._message(body["chatId"], body["text"])
            if parts[:2] == ["v1", "groups"] and method == "GET":
                return 200, [{"internal_id": group, "name": name, "member": True}
                             for group, name in self.groups.items() if "@" not in group]
            if parts[:2] == ["v1", "groups"] and parts[-1] == "quit":
                return self._leave(_group_of(parts[-2]), 204)
            if path == "/api/sessions/default/me":
                return 200, {"id": BOT_WA_ID}
            if path == "/api/default/groups":
                return 200, [{"id": group, "name": name, "participants": [{"id": BOT_WA_ID}]}
                             for group, name in self.groups.items() if "@" in group]
            if parts[:3] == ["api", "default", "groups"] and parts[-1] == "leave":
                return self._leave(parts[3], 200)
            if parts[0] == "houses" and parts[1] in self.prices:
                return 200, _house_page(parts[1], self.prices[parts[1]])
            self.unknown.append(f"{method} {path}")
            return 404, {}

    def _message(self, chat: str, text: str) -> tuple[int, object]:
        self.sent.append((chat, text))
        self.changed.notify_all()
        return 201, {}

    def _leave(self, group: str, status: int) -> tuple[int, object]:
        self.groups.pop(group)
        self.left.append(group)
        self.changed.notify_all()
        return status, {}

    def to(self, chat: str, since: int = 0) -> list[str]:
        with self.changed:
            return [text for target, text in self.sent[since:] if target == chat]

    def wait_for(self, chat: str, expected: str, since: int = 0) -> str:
        """The first message to the chat, from number `since` on, that contains `expected`."""
        def found() -> str | None:
            return next((text for text in self.to(chat, since) if expected in text), None)

        with self.changed:
            if not self.changed.wait_for(found, WAIT_SECONDS):
                raise AssertionError(f"no message with {expected!r} to {chat}, only {self.to(chat, since)}")
            return found()


class _Handler(BaseHTTPRequestHandler):
    server: FakeServer

    def _serve(self) -> None:
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        status, answer = self.server.answer(self.command, urlsplit(self.path).path, json.loads(body or "{}"))
        content = answer.encode() if isinstance(answer, str) else json.dumps(answer).encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8" if isinstance(answer, str) else "application/json")
        self.send_header("Content-Length", str(0 if status == 204 else len(content)))
        self.end_headers()
        if status != 204:
            self.wfile.write(content)

    do_GET = do_POST = _serve

    def log_message(self, *_: object) -> None:
        pass


def _group_of(api_id: str) -> str:
    return base64.b64decode(api_id.removeprefix("group.")).decode() if api_id.startswith("group.") else api_id


def _house_page(name: str, price: int) -> str:
    # Without coordinates, so that no driving time is asked for.
    rental = {"@context": "https://schema.org", "@type": "VacationRental", "name": f"Haus am {name.title()}",
              "containsPlace": {"numberOfBedrooms": 4},
              "offers": {"price": price, "priceCurrency": "EUR", "availability": "https://schema.org/InStock"}}
    return (f"<html><head><title>{rental['name']}</title><script type=\"application/ld+json\">"
            f"{json.dumps(rental)}</script></head><body><p>Mit Sauna.</p></body></html>")


def _lines(rows: list[dict], skip: set[str] = frozenset()) -> list[str]:
    """Rows in a form that can be compared, in any order."""
    return sorted(
        json.dumps({key: value for key, value in row.items() if key not in skip}, sort_keys=True, ensure_ascii=False)
        for row in rows
    )


def _free_ports(amount: int) -> list[int]:
    with contextlib.ExitStack() as stack:
        sockets = [stack.enter_context(socket.socket()) for _ in range(amount)]
        for each in sockets:
            each.bind(("127.0.0.1", 0))
        return [each.getsockname()[1] for each in sockets]


def _poll_times(now: bool) -> str:
    """For the rental bot, whose clock here is UTC: this minute and the next ones, or far from now."""
    start = datetime.now(timezone.utc) + (timedelta() if now else timedelta(hours=12))
    return ",".join((start + timedelta(minutes=minute)).strftime("%H:%M") for minute in range(3 if now else 1))


class EndToEndTestCase(unittest.TestCase):
    maxDiff = None

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.backups = self.folder / "backups"
        self.blocked = self.folder / "blocked.txt"
        self.net = FakeServer()
        self.addCleanup(self.net.server_close)
        self.addCleanup(self.net.shutdown)
        self.http = requests.Session()
        self.http.trust_env = False  # never through a proxy
        self.addCleanup(self.http.close)
        self.clock = itertools.count(time.time_ns() // 1_000_000)
        self.ports = dict(zip([*FOLDERS, "router"], _free_ports(len(FOLDERS) + 1)))
        self.processes: dict[str, subprocess.Popen] = {}
        self.addCleanup(self.stop, *self.ports)
        self.start(*self.ports)

    # Processes

    def environment(self, part: str, poll_now: bool = False) -> dict[str, str]:
        """All a process gets; what must stay off is set to empty."""
        server = f"http://127.0.0.1:{self.net.server_port}"
        return {
            "PATH": os.defpath, "HOME": str(self.folder), "TZ": "UTC", "PYTHONUTF8": "1", "NO_PROXY": "*",
            "E2E_BLOCKED": str(self.blocked),
            "SIGNAL_BOT_NUMBER": BOT_NUMBER, "SIGNAL_API_URL": server,
            "WHATSAPP_API_URL": server, "WHATSAPP_API_KEY": "test",
            "BOT_HOST": "127.0.0.1", "BOT_PORT": str(self.ports[part]),
            "DATABASE_PATH": str(self.database(part)), "BACKUP_DIRECTORY": str(self.backups),
            "BOT_REGISTRY": "", "BOT_INSTANCE_ID": "default", "BOT_INSTANCE_NAME": "Test Bot",
            "POLL_TIMES": _poll_times(poll_now), "RENTAL_OPERATOR_NUMBER": "",
            "LLM_BASE_URL": "", "LLM_MODEL": "", "LLM_SCOPES": "", "RENTAL_LLM_ENABLED": "", "RENTAL_LLM_MODEL": "",
            "RENTAL_BROWSER_ENABLED": "", "PAGE_READER_URL": "", "PAGE_READER_TOKEN": "",
            **{setting: f"http://127.0.0.1:{self.ports[bot]}" for bot, setting in URL_SETTINGS.items()},
        }

    def start(self, *parts: str, poll_now: bool = False) -> None:
        for part in parts:
            with open(self.log(part), "ab") as log:
                self.processes[part] = subprocess.Popen(
                    [sys.executable, "-c", START], cwd=ROOT / FOLDERS.get(part, "HouseBotRouter"),
                    env=self.environment(part, poll_now), stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                )
        for part in parts:
            self.wait_until(lambda: self.is_up(part), f"{part} does not start")

    def is_up(self, part: str) -> bool:
        if self.processes[part].poll() is not None:
            self.fail(f"{part} ended:\n{self.log(part).read_text()[-3000:]}")
        try:
            return self.http.get(f"http://127.0.0.1:{self.ports[part]}/health", timeout=5).ok
        except requests.ConnectionError:
            return False

    def stop(self, *parts: str) -> None:
        running = [self.processes.pop(part) for part in parts if part in self.processes]
        for process in running:
            process.kill()
        for process in running:
            process.wait()

    def log(self, part: str) -> Path:
        return self.folder / f"{part}.log"

    def wait_until(self, condition, problem: str) -> None:
        end = time.monotonic() + WAIT_SECONDS
        while not condition():
            if time.monotonic() > end:
                self.fail(problem)
            time.sleep(0.03)

    def assert_clean_run(self) -> None:
        self.assertEqual(self.blocked.read_text() if self.blocked.exists() else "", "", "tried to reach the internet")
        self.assertEqual(self.net.unknown, [])
        for part in self.ports:
            self.assertNotIn("Traceback", self.log(part).read_text(), part)

    # Databases

    def database(self, part: str) -> Path:
        return self.folder / f"{part}.db"

    def sql(self, part: str, statement: str, params: tuple = ()) -> list[dict]:
        with contextlib.closing(sqlite3.connect(self.database(part), timeout=10)) as conn, conn:
            conn.row_factory = sqlite3.Row
            return [dict(row) for row in conn.execute(statement, params)]

    def dump(self) -> dict[str, dict[str, list[str]]]:
        """Every row of every database, except the counters of SQLite."""
        return {
            part: {
                table["name"]: _lines(self.sql(part, f'SELECT * FROM "{table["name"]}"'))
                for table in self.sql(part, "SELECT name FROM sqlite_master WHERE type = 'table'")
                if table["name"] != "sqlite_sequence"
            }
            for part in self.ports
        }

    # People

    def say(self, chat: str, sender: str, text: str, expect: str) -> str:
        """Write in a group and wait for the answer that contains `expect`."""
        since = len(self.net.sent)
        timestamp = next(self.clock)
        if "@" in chat:
            path = "/webhook/whatsapp"
            body = {"event": "message", "payload": {
                "from": chat, "participant": f"{sender[1:]}@c.us", "body": text, "timestamp": timestamp}}
        else:
            path = "/webhook"
            body = {"envelope": {
                "sourceNumber": sender, "sourceUuid": UUIDS[sender], "timestamp": timestamp,
                "dataMessage": {"message": text, "groupInfo": {"groupId": chat}}}}
        response = self.http.post(f"http://127.0.0.1:{self.ports['router']}{path}", json=body, timeout=WAIT_SECONDS)
        self.assertEqual(response.json(), {"status": "processed"}, text)
        return self.net.wait_for(chat, expect, since)

    def set_up(self, chat: str, admin: str, member: str, house: str, bots: tuple[str, ...]) -> None:
        """A group with members, entries and history in each of the bots; the first one is used last."""
        names = {ANNA: "Anna", BEN: "Ben", CARLA: "Carla"}
        self.say(chat, admin, "haushalt deutsch", "Alles eingerichtet")
        self.say(chat, admin, f"name {names[admin]}", names[admin])
        self.say(chat, member, f"name {names[member]}", names[member])
        self.say(chat, admin, "admin ruhezeit 00:00-00:00", "00:00")
        self.say(chat, admin, f"aufgabe Putzen {house} jede Woche", f"Putzen {house}")
        self.say(chat, member, f"aufgabe Wischen {house} jede Woche", f"Wischen {house}")
        self.say(chat, member, f"erledigt Wischen {house}", f"Wischen {house}")

        self.say(chat, admin, "admin bot wechseln", "Welcher Bot")
        self.say(chat, admin, "ferien", "umstellen?")
        self.say(chat, admin, "ja", "Alles eingerichtet")
        start = date.today() + timedelta(days=100)
        stay = f"{start} {start + timedelta(days=7)} 4"
        url = f"http://127.0.0.1:{self.net.server_port}/houses/{house}"
        self.say(chat, admin, f"hinzufügen {url} {stay}", "Haus am")
        self.say(chat, admin, "ja", "Haus am")
        # What the page reader keeps for all chats together; it is off here.
        self.sql("rentals", "INSERT INTO page_answers (url, check_in, nights, guests, asked_scope) VALUES (?, ?, 7, 4, ?)",
                 (url, str(start), f"group:{chat}"))
        self.say(chat, member, "Notiz Haus 1: Kamin ist kaputt", "Notiz gespeichert")
        self.say(chat, admin, f"trip neu Reise {house} {start} - {start + timedelta(days=7)} 4 Gäste", f"Reise {house}")
        self.say(chat, admin, f"trip zuordnen 1 Reise {house}", f"Reise {house}")

        if "expenses" in bots:
            # No chat can choose this bot any more, but some still use it.
            self.sql("router", "UPDATE group_jobs SET job = 'expenses' WHERE scope_id = ?", (f"group:{chat}",))
            self.say(chat, admin, "sprache deutsch", "Name")
            self.say(chat, admin, names[admin], "Alles eingerichtet")
            self.say(chat, member, "beitreten", "Namen")
            self.say(chat, member, names[member], names[member])
            self.say(chat, admin, f"teilen 90,01 Einkauf {house}", f"Einkauf {house}")
            self.say(chat, member, f"begleichen {names[admin]} 10 bar", "10,00")

    def delete(self, chat: str, admin: str) -> dict:
        """Delete the group from the chat; returns its backup."""
        self.say(chat, admin, "admin gruppe löschen", "ja löschen")
        before = set(self.backups.glob("*"))
        self.say(chat, admin, "ja löschen", "gelöscht")
        self.wait_until(lambda: not self.sql("router", "SELECT * FROM group_data_jobs"), "the deletion does not end")
        new = sorted(set(self.backups.glob("*")) - before)
        self.assertEqual(len(new), 1, new)
        return json.loads(new[0].read_text())

    def operator(self, *arguments: str) -> dict:
        done = subprocess.run(
            [sys.executable, "operator_cli.py", *arguments], cwd=ROOT / "HouseBotRouter",
            env=self.environment("router"), capture_output=True, text=True, timeout=WAIT_SECONDS,
        )
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return json.loads(done.stdout)

    def restore(self, reference: str, scope: str) -> None:
        self.operator("restore", reference, scope, "--yes")
        self.wait_until(lambda: self.operator("job", reference)["status"] != "running", "the restore does not end")
        result = self.operator("job", reference)
        self.assertEqual((result["kind"], result["status"], result["warnings"]), ("restore", "done", []), result)


class EveryBotTests(EndToEndTestCase):
    def test_every_bot_can_be_backed_up_deleted_and_restored(self) -> None:
        bots = set(app.router.bot_urls)
        self.assertEqual(bots, set(FOLDERS), "a new bot needs the backup endpoints and an entry in this test")
        self.assertEqual(self.operator("chats")["unreadable"], [])

        for bot in app.router.bot_urls:
            with self.subTest(bot=bot):
                def ask(call: str, **body: object) -> dict:
                    response = self.http.post(
                        f"http://127.0.0.1:{self.ports[bot]}/internal/backup/{call}", json=body, timeout=WAIT_SECONDS)
                    self.assertEqual(response.status_code, 200, f"{call}: {response.text}")
                    return response.json()

                chat = {"scope_id": A, "group_id": GROUP_A}
                self.assertEqual(ask("count", **chat, language="de"),
                                 {"counts": {}, "total": 0, "summary": [], "language": "de"})
                part = ask("export", **chat)
                self.assertEqual(set(part), {"version", "tables", "counts", "digest"})
                self.assertEqual(ask("delete", **chat, digest=part["digest"]), {"status": "deleted"})
                self.assertEqual(
                    ask("import", part=part, from_scope=A, to_scope=B, to_group_id=GROUP_B, dry_run=True),
                    {"counts": {}, "members": []})
                for module in ("scope_backup.py", "scope_guard.py"):
                    self.assertEqual((ROOT / FOLDERS[bot] / module).read_bytes(),
                                     (ROOT / FOLDERS["chores"] / module).read_bytes(), module)
        self.assert_clean_run()


class DeletionTests(EndToEndTestCase):
    def test_a_group_in_two_bots_is_deleted_from_the_chat_and_starts_anew(self) -> None:
        self.set_up(GROUP_B, BEN, CARLA, "wald", ("chores", "rentals"))
        # The chore bot notes this by itself in its next pass, which may come during the test.
        self.sql("chores", "INSERT OR IGNORE INTO bot_state (key, value) VALUES (?, datetime('now'))",
                 (f"last_auth_reminder_at:{B}",))
        before = self.dump()

        self.set_up(GROUP_A, ANNA, BEN, "see", ("chores", "rentals"))
        self.say(GROUP_A, DORA, "hilfe", "Befehle")
        self.assertIn(DORA, json.dumps(self.dump()["rentals"]["contacts"]))
        stored = self.dump()
        backup = self.delete(GROUP_A, ANNA)

        # FR5: one file with what both bots had.
        self.assertEqual([path.name for path in self.backups.iterdir()], [f"{backup['reference']}.json"])
        self.assertEqual(set(backup["parts"]), {"router", "chores", "rentals"})
        self.assertEqual((backup["chat"]["scope_id"], backup["chat"]["name"], backup["active_job"]),
                         (A, "Haus Alpha", "rentals"))
        for bot, table, amount in (("chores", "chores", 2), ("chores", "chore_logs", 1), ("chores", "member_names", 2),
                                   ("rentals", "listings", 1), ("rentals", "trips", 1), ("rentals", "listing_fact", None)):
            rows = [row for row in stored[bot][table] if row not in before[bot][table]]
            self.assertEqual(_lines(backup["parts"][bot]["tables"][table]), rows, table)
            self.assertEqual(len(rows), amount or len(rows), table)

        # FR7: all databases are as they were before the group existed, so B is unchanged too.
        after = self.dump()
        self.assertEqual([json.loads(row)["scope_id"] for row in after["router"].pop("silenced_chats")], [A])
        self.assertEqual([json.loads(row)["event"] for row in after["router"].pop("group_data_events")], ["deleted"])
        for table in ("silenced_chats", "group_data_events"):
            self.assertEqual(before["router"].pop(table), [])
        for part in self.ports:
            # Tables made on first use may be new, but only if they are empty.
            for table in sorted({*before[part], *after[part]}):
                with self.subTest(part=part, table=table):
                    self.assertEqual(after[part].get(table, []), before[part].get(table, []))
        remains = json.dumps(after)
        for trace in (GROUP_A, ANNA, UUIDS[ANNA], "Anna", DORA, UUIDS[DORA], "houses/see", "Putzen see", "Reise see"):
            self.assertNotIn(trace, remains)
        self.assertEqual(self.net.left, [GROUP_A])

        # FR12: added again, after the minute in which late messages are ignored.
        self.net.groups[GROUP_A] = "Haus Alpha"
        self.sql("router", "DELETE FROM silenced_chats")
        self.assertEqual(self.say(GROUP_A, BEN, "hallo", "Wofür"), job_picker_text("hallo"))
        self.say(GROUP_A, BEN, "haushalt deutsch", "Alles eingerichtet")
        self.assertNotIn("Putzen", self.say(GROUP_A, BEN, "liste", ""))
        self.say(GROUP_A, BEN, "admin bot wechseln", "Welcher Bot")
        self.say(GROUP_A, BEN, "ferien", "umstellen?")
        self.say(GROUP_A, BEN, "ja", "Alles eingerichtet")
        self.say(GROUP_A, BEN, "übersicht", "noch keine Unterkünfte")
        self.assertEqual([row["sender"] for row in
                          self.sql("chores", "SELECT sender FROM chat_admins WHERE scope_id = ?", (A,))], [BEN])
        self.assert_clean_run()


class RestoreTests(EndToEndTestCase):
    def test_a_signal_group_is_restored_into_a_whatsapp_group_in_silence(self) -> None:
        bots = ("chores", "rentals", "expenses")
        self.set_up(GROUP_A, ANNA, BEN, "see", bots)
        self.set_up(GROUP_B, BEN, CARLA, "wald", bots)
        self.let_weeks_pass(A)
        backup = self.delete(GROUP_A, ANNA)
        self.assertEqual(set(backup["parts"]), {"router", *bots})

        self.net.groups[GROUP_NEW] = "Neues Haus"
        self.restore(backup["reference"], NEW)

        # FR16
        for bot in bots:
            self.assert_restored(bot, backup["parts"][bot])
        self.assertEqual(self.sql("router", "SELECT job FROM group_jobs WHERE scope_id = ?", (NEW,)),
                         [{"job": "expenses"}])
        # FR21: moved past what was missed. Without that, the next pass would remind.
        due = {row["name"]: row["last_reminded_at"] for row in backup["parts"]["chores"]["tables"]["chores"]}
        for row in self.sql("chores", "SELECT name, last_reminded_at FROM chores WHERE scope_id = ?", (NEW,)):
            self.assertNotEqual(row["last_reminded_at"], due[row["name"]], row["name"])

        # FR21: B missed the same and is told, which shows that the bots looked.
        self.let_weeks_pass(B)
        self.net.prices.update(see=800, wald=600)
        since = len(self.net.sent)
        self.next_pass()
        self.net.wait_for(GROUP_B, "Putzen wald", since)
        self.net.wait_for(GROUP_B, "Wischen wald", since)
        self.net.wait_for(GROUP_B, "600", since)
        self.wait_for_quiet()
        restored = self.net.to(GROUP_NEW)
        self.assertEqual(len(restored), 1, restored)
        self.assertIn("sind wieder da", restored[0])
        self.assertEqual(self.net.to(GROUP_A, since), [])

        # What changes from now on is told again.
        self.net.prices.update(see=900)
        self.sql("rentals", "DELETE FROM bot_state WHERE key = 'last_scheduled_poll_key'")
        self.next_pass()
        self.net.wait_for(GROUP_NEW, "900", since)

        # The people of the group find their things, under the same phone numbers.
        self.assertIn("Einkauf see", self.say(GROUP_NEW, BEN, "ausgaben", "Einkauf"))
        self.say(GROUP_NEW, ANNA, "admin bot wechseln", "Welcher Bot")
        self.say(GROUP_NEW, ANNA, "haushalt", "umstellen?")
        self.say(GROUP_NEW, ANNA, "ja", "Haushalts-Bot")
        self.assertIn("Wischen see", self.say(GROUP_NEW, BEN, "liste", "Putzen see"))
        self.assert_clean_run()

    def let_weeks_pass(self, scope: str) -> None:
        """Everything in the chat happened six weeks earlier."""
        self.sql("chores", "UPDATE chores SET created_at = datetime(created_at, '-42 days') WHERE scope_id = ?", (scope,))
        self.sql("chores", "UPDATE chore_logs SET done_at = datetime(done_at, '-42 days') WHERE scope_id = ?", (scope,))
        self.sql("chores", "INSERT OR REPLACE INTO bot_state (key, value) VALUES (?, datetime('now', '-42 days'))",
                 (f"last_auth_reminder_at:{scope}",))
        for table in ("listings", "trip_check_state"):
            self.sql("rentals", f"UPDATE {table} SET last_checked_at = datetime(last_checked_at, '-42 days') "
                                "WHERE scope_id = ?", (scope,))

    def next_pass(self) -> None:
        """The bots with a clock start again: they look for reminders and price changes at once."""
        self.stop("chores", "rentals")
        self.start("chores", "rentals", poll_now=True)

    def wait_for_quiet(self) -> None:
        """Until no message came for a moment; one pass queues all of its messages at once."""
        amount = -1
        while amount != len(self.net.sent):
            amount = len(self.net.sent)
            time.sleep(0.7)

    def assert_restored(self, bot: str, part: dict) -> None:
        """The chat has the rows of the backup, under its new id, and no others."""
        scoped = {
            table["name"] for table in self.sql(bot, "SELECT name FROM sqlite_master WHERE type = 'table'")
            if any(column["name"] == "scope_id" for column in self.sql(bot, f'PRAGMA table_info("{table["name"]}")'))
        }
        for table in sorted(scoped | set(part["tables"])):
            if table.startswith("pending_") or table in NOT_IMPORTED | SHARED:
                continue
            with self.subTest(bot=bot, table=table):
                saved = part["tables"].get(table, [])
                if table in scoped:
                    found = self.sql(bot, f'SELECT * FROM "{table}" WHERE scope_id = ?', (NEW,))
                    self.assertEqual(self.sql(bot, f'SELECT * FROM "{table}" WHERE scope_id = ?', (A,)), [])
                    self.assertEqual({row["scope_id"] for row in saved} - {A}, set())
                    saved = [{**row, "scope_id": NEW} for row in saved]
                else:  # belongs to the chat through another table, whose ids stay the same
                    found = [row for row in self.sql(bot, f'SELECT * FROM "{table}"') if row in saved]
                skip = MAY_DIFFER.get(table, set())
                self.assertEqual(_lines(found, skip), _lines(saved, skip))
        numbers = {row["number"] for row in self.sql(bot, "SELECT number FROM contacts")}
        self.assertLessEqual({row["number"] for row in part["tables"].get("contacts", [])}, numbers)


if __name__ == "__main__":
    unittest.main()
