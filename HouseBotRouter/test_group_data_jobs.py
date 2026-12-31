"""Spec 016 FR5–FR10, FR23 and NFR5: the deletion job, with fake bots and messengers."""

from __future__ import annotations

import copy
import hashlib
import json
import os
import tempfile
import threading
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import requests

from backup_files import BackupFiles
from group_data import GroupDataStore
from group_data_jobs import GroupDataWorker
from group_router import GroupRouter
from identity import IdentityStore
from job_switch import SwitchStore
from migrations import MigrationStore
from router_data import RouterData

NOW = datetime(2027, 3, 3, 10, 15, tzinfo=timezone.utc)
GROUP, SCOPE = "abc=", "group:abc="
WA_GROUP = "123@g.us"
ANNA = "+491700000001"
OPERATOR = "+491700000099"


class Crash(BaseException):
    """The process dies here: no handler of the worker may catch it."""


def digest(tables: dict) -> str:
    return hashlib.sha256(json.dumps(tables, sort_keys=True).encode()).hexdigest()


class FakeBots:
    """The three bots behind /internal/backup/*; like the real ones, a digest that does not match gives 409."""

    def __init__(self, calls: list) -> None:
        self.calls = calls
        self.data = {"chores": {}, "rentals": {}, "expenses": {}}
        self.down: set[tuple[str, str]] = set()
        self.stuck_scope = ""
        self.before_delete = lambda job: None
        self.after_delete = lambda job: None

    def add(self, job: str, scope_id: str, **tables: list) -> None:
        self.data[job][scope_id] = tables

    def rows(self, scope_id: str) -> dict:
        return {job: chats[scope_id] for job, chats in self.data.items() if chats.get(scope_id)}

    def call(self, job: str, path: str, payload: dict) -> dict:
        action = path.removeprefix("/internal/backup/")
        self.calls.append((action, job))
        if (action, job) in self.down:
            raise requests.ConnectionError("bot is down")
        scope_id = payload["scope_id"]
        if action == "export":
            tables = copy.deepcopy(self.data[job].get(scope_id, {}))
            counts = {table: len(rows) for table, rows in tables.items()}
            return {"version": 1, "tables": tables, "counts": counts, "digest": digest(tables)}
        assert action == "delete", path
        if scope_id == self.stuck_scope:
            raise requests.ConnectionError("bot is down")
        self.before_delete(job)
        if digest(self.data[job].get(scope_id, {})) != payload["digest"]:
            response = requests.Response()
            response.status_code = 409
            raise requests.HTTPError("409", response=response)
        self.data[job].pop(scope_id, None)
        self.after_delete(job)
        return {"status": "deleted"}


class FakeMessenger:
    def __init__(self, calls: list, groups: dict[str, str]) -> None:
        self.calls = calls
        self.groups = groups
        self.sent: list[tuple[str, str]] = []
        self.fail: set[str] = set()
        self.unknown: set[str] = set()  # groups that do not tell whether the bot is in them

    def _do(self, action: str, target: str = "") -> None:
        self.calls.append((action, target))
        if action in self.fail:
            raise requests.ConnectionError(f"{action} failed")

    def send_message(self, target: str, message: str, attachments: list | None = None) -> None:
        self._do("send", target)
        self.sent.append((target, message))

    def send_group_message(self, group_id: str, message: str, attachments: list | None = None) -> None:
        self.send_message(group_id, message)

    def leave_group(self, group_id: str) -> None:
        self._do("leave", group_id)
        if group_id not in self.groups:
            raise requests.HTTPError("not a member")
        del self.groups[group_id]

    def list_groups(self) -> list[dict]:
        self._do("list")
        return [
            {"id": group_id, "name": name, **({"unknown": True} if group_id in self.unknown else {})}
            for group_id, name in self.groups.items()
        ]


class RecordingFiles(BackupFiles):
    def __init__(self, directory: str, calls: list) -> None:
        super().__init__(directory)
        self.calls = calls

    def create(self, *args, **kwargs) -> dict:
        document = super().create(*args, **kwargs)
        self.calls.append(("checked", document["reference"]))
        return document


class DeletionJobTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name) / "backups"
        self.db = os.path.join(temp.name, "router.db")
        self.calls: list = []
        self.router = GroupRouter(self.db, "", "", "")
        self.identity = IdentityStore(self.db, lambda _: None)
        SwitchStore(self.db)
        MigrationStore(self.db)
        self.store = GroupDataStore(self.db, lambda: NOW)
        self.files = RecordingFiles(str(self.directory), self.calls)
        self.bots = FakeBots(self.calls)
        self.signal = FakeMessenger(self.calls, {GROUP: "WG Süd", "other": "Other"})
        self.whatsapp = FakeMessenger(self.calls, {WA_GROUP: "Ferien"})
        self.router.set_job(SCOPE, "rentals")
        self.bots.add("chores", SCOPE, chores=[{"id": 1, "name": "Müll"}, {"id": 2, "name": "Bad"}])
        self.bots.add("rentals", SCOPE, listings=[{"id": 7, "url": "https://example.org"}])
        self.worker = self.new_worker()

        logging_off = patch("group_data_jobs.logger")
        self.logger = logging_off.start()
        self.addCleanup(logging_off.stop)

    def new_worker(self, operator: str = OPERATOR) -> GroupDataWorker:
        return GroupDataWorker(
            store=self.store,
            files=self.files,
            router_data=RouterData(self.db),
            bots=self.router.bot_urls,
            call_bot=self.bots.call,
            active_job=self.router.get_job,
            signal=self.signal,
            whatsapp=self.whatsapp,
            drop_queued=lambda target: self.calls.append(("drop", target)),
            operator_number=operator,
            clock=lambda: NOW,
        )

    def delete(self, scope_id: str = SCOPE, group_id: str | None = GROUP, language: str = "de", source: str = "chat") -> str:
        reference = self.worker.start_deletion(scope_id, group_id, language, source)
        self.worker.run_pending()
        return reference

    def crash_in(self, target: object, method: str) -> None:
        """Run the job until the process dies in `method`, then start a new worker."""
        with patch.object(target, method, side_effect=Crash), self.assertRaises(Crash):
            self.worker.run_pending()
        self.worker = self.new_worker()

    def to(self, target: str) -> list[str]:
        return [text for client in (self.signal, self.whatsapp) for to, text in client.sent if to == target]

    def backups(self) -> list[str]:
        return sorted(os.listdir(self.directory)) if self.directory.exists() else []

    def events(self) -> list[tuple[str, str]]:
        return [(event["event"], event["detail"]) for event in self.store.events()]

    def assert_all_removed(self, scope_id: str = SCOPE) -> None:
        self.assertEqual(self.bots.rows(scope_id), {})
        self.assertIsNone(self.router.get_job(scope_id))
        self.assertIsNone(self.store.job_for(scope_id))

    def assert_untouched(self) -> None:
        self.assertEqual(set(self.bots.rows(SCOPE)), {"chores", "rentals"})
        self.assertEqual(self.router.get_job(SCOPE), "rentals")
        self.assertIn(GROUP, self.signal.groups)
        self.assertFalse(self.store.is_silenced(SCOPE))
        self.assertIsNone(self.store.job_for(SCOPE))
        self.assertEqual(self.backups(), [])

    # FR5: one checked file with everything, before anything goes

    def test_one_checked_backup_before_the_first_removal(self) -> None:
        before = copy.deepcopy(self.bots.rows(SCOPE))
        reference = self.delete()
        self.assertEqual(self.backups(), [f"{reference}.json"])
        document = self.files.read(reference)
        self.assertEqual(set(document["parts"]), {"router", "chores", "rentals"})
        for job, tables in before.items():
            self.assertEqual(document["parts"][job]["tables"], tables)
        self.assertEqual(document["active_job"], "rentals")
        self.assertEqual(
            document["chat"],
            {"scope_id": SCOPE, "group_id": GROUP, "name": "WG Süd", "platform": "signal", "language": "de"},
        )
        deletes = [call for call in self.calls if call[0] == "delete"]
        self.assertLess(self.calls.index(("checked", reference)), self.calls.index(deletes[0]))
        # Every bot is cleared, the one in use first.
        self.assertEqual([job for _, job in deletes], ["rentals", "chores", "expenses"])
        self.assert_all_removed()

    def test_start_only_stores_the_job(self) -> None:
        reference = self.worker.start_deletion(SCOPE, GROUP, "de", "chat")
        self.assertEqual(self.calls, [])
        self.assertEqual(self.store.job_for(SCOPE).reference, reference)
        self.assertIsNone(self.worker.start_deletion(SCOPE, GROUP, "de", "operator"))

    def test_other_chats_keep_their_data(self) -> None:
        self.router.set_job("group:other", "chores")
        self.bots.add("chores", "group:other", chores=[{"id": 3, "name": "Flur"}])
        self.delete()
        self.assertEqual(self.bots.rows("group:other"), {"chores": {"chores": [{"id": 3, "name": "Flur"}]}})
        self.assertEqual(self.router.get_job("group:other"), "chores")

    def test_data_changed_after_the_export_gets_into_the_file(self) -> None:
        new = {"id": 3, "name": "Fenster"}

        def add_once(job: str) -> None:
            rows = self.bots.data["chores"][SCOPE]["chores"] if job == "chores" else []
            if job == "chores" and new not in rows:
                rows.append(new)

        self.bots.before_delete = add_once
        reference = self.delete()
        document = self.files.read(reference)
        self.assertIn(new, document["parts"]["chores"]["tables"]["chores"])
        self.assertIn("rentals", document["parts"])
        self.assertEqual(self.backups(), [f"{reference}.json"])
        self.assert_all_removed()

    def test_first_data_of_a_bot_after_the_export_gets_into_the_file(self) -> None:
        def add_once(job: str) -> None:
            if job == "expenses" and self.calls.count(("delete", "expenses")) == 1:
                self.bots.add("expenses", SCOPE, expenses=[{"id": 1}])

        self.bots.before_delete = add_once
        reference = self.delete()
        self.assertEqual(self.files.read(reference)["parts"]["expenses"]["tables"], {"expenses": [{"id": 1}]})
        self.assert_all_removed()

    def test_router_rows_changed_after_the_export_get_into_the_file(self) -> None:
        self.bots.after_delete = lambda job: self.identity.mark_merged(SCOPE, "uuid-anna", ANNA)
        reference = self.delete()
        self.assertIn("merged_aliases", self.files.read(reference)["parts"]["router"]["tables"])
        self.assert_all_removed()

    def test_data_that_keeps_changing_is_never_removed_without_a_backup(self) -> None:
        rows = self.bots.data["rentals"][SCOPE]["listings"]
        self.bots.before_delete = lambda job: rows.append({"id": len(rows) + 10})
        reference = self.delete()
        self.assertEqual(self.store.get_job(reference).state, "removing")
        self.assertEqual(len(self.to(OPERATOR)), 1)
        self.bots.before_delete = lambda job: None
        self.worker.run_pending()
        self.assertEqual(self.files.read(reference)["parts"]["rentals"]["tables"]["listings"], rows)
        self.assert_all_removed()

    # FR6: without a backup nothing changes

    def test_unwritable_backup_directory(self) -> None:
        self.directory.write_text("a file where the directory should be")
        self.delete()
        self.directory.unlink()
        self.assert_untouched()
        self.assertEqual(len(self.to(GROUP)), 1)
        self.assertIn("Das Löschen hat nicht geklappt", self.to(GROUP)[0])
        self.assertEqual(self.events(), [("delete_failed", "backup_file")])

    def test_bot_unreachable_at_the_export(self) -> None:
        self.bots.down.add(("export", "expenses"))
        self.delete()
        self.assert_untouched()
        self.assertIn("Das Löschen hat nicht geklappt", self.to(GROUP)[0])
        self.assertEqual(self.events(), [("delete_failed", "expenses")])
        self.assertNotIn("delete", [action for action, _ in self.calls])

    def test_failure_is_final_even_if_it_cannot_be_said(self) -> None:
        self.bots.down.add(("export", "chores"))
        self.signal.fail.add("send")
        self.delete()
        self.bots.down.clear()
        self.worker.run_pending()
        self.assert_untouched()

    def test_restart_before_the_file_was_written(self) -> None:
        self.worker.start_deletion(SCOPE, GROUP, "de", "chat")
        self.crash_in(self.files, "create")
        self.worker.run_pending()
        self.assertEqual(len(self.backups()), 1)
        self.assert_all_removed()

    def test_restart_after_the_file_was_written(self) -> None:
        reference = self.worker.start_deletion(SCOPE, GROUP, "de", "chat")
        self.crash_in(self.store, "set_state")
        self.assertEqual(self.backups(), [f"{reference}.json"])
        self.bots.data["chores"][SCOPE]["chores"].append({"id": 3, "name": "Neu"})
        self.worker.run_pending()
        self.assertEqual(self.backups(), [f"{reference}.json"])
        self.assertEqual(len(self.files.read(reference)["parts"]["chores"]["tables"]["chores"]), 3)
        self.assert_all_removed()

    # FR8: a removal that started is finished

    def test_second_bot_fails_and_a_new_worker_finishes(self) -> None:
        self.bots.down.add(("delete", "chores"))
        reference = self.delete()
        self.assertEqual(set(self.bots.rows(SCOPE)), {"chores"})
        self.assertEqual(self.store.job_for(SCOPE).state, "removing")
        self.assertEqual(self.to(GROUP), [])
        self.assertIn(GROUP, self.signal.groups)
        self.worker.run_pending()
        self.worker = self.new_worker()
        self.worker.run_pending()
        self.assertEqual(len(self.to(OPERATOR)), 1)
        self.assertIn(reference, self.to(OPERATOR)[0])

        self.bots.down.clear()
        self.worker.run_pending()
        self.assert_all_removed()
        self.assertEqual(set(self.files.read(reference)["parts"]), {"router", "chores", "rentals"})
        self.assertEqual(len(self.to(OPERATOR)), 1)
        self.assertEqual(len(self.to(GROUP)), 1)
        self.assertEqual(self.events(), [("removal_failed", "chores"), ("deleted", "chores, rentals")])

    def test_operator_message_is_repeated_until_it_got_through(self) -> None:
        self.bots.down.add(("delete", "chores"))
        self.signal.fail.add("send")
        self.delete()
        self.assertEqual(self.events(), [("removal_failed", "chores")])
        self.signal.fail.clear()
        self.worker.run_pending()
        self.worker.run_pending()
        self.assertEqual(len(self.to(OPERATOR)), 1)
        self.assertEqual(self.events(), [("removal_failed", "chores")])

    def test_without_an_operator_number_it_goes_to_the_log(self) -> None:
        self.worker = self.new_worker(operator="")
        self.bots.down.add(("delete", "chores"))
        reference = self.delete()
        self.assertEqual(self.signal.sent, [])
        self.assertIn(reference, str(self.logger.warning.call_args_list))

    def test_lost_answer_does_not_empty_the_backup(self) -> None:
        def lose_answer(job: str) -> None:
            if job == "rentals":
                self.bots.after_delete = lambda job: None
                raise requests.ReadTimeout("no answer")

        self.bots.after_delete = lose_answer
        reference = self.delete()
        self.assertEqual(self.store.job_for(SCOPE).state, "removing")
        # The bot was still busy and wrote something for the deleted chat.
        self.bots.add("rentals", SCOPE, bot_log=[{"id": 1}])
        self.worker.run_pending()
        self.assertEqual(list(self.files.read(reference)["parts"]["rentals"]["tables"]), ["listings"])
        self.assert_all_removed()

    def test_unanswered_delete_that_never_happened_is_exported_again(self) -> None:
        self.bots.down.add(("delete", "chores"))
        reference = self.delete()
        self.bots.down.clear()
        self.bots.data["chores"][SCOPE]["chores"].append({"id": 3, "name": "Neu"})
        self.worker.run_pending()
        self.assertEqual(len(self.files.read(reference)["parts"]["chores"]["tables"]["chores"]), 3)
        self.assert_all_removed()

    def test_crash_after_the_router_rows_went_keeps_them_in_the_backup(self) -> None:
        scope = f"dm:{ANNA}"
        self.identity.remember("uuid-anna", ANNA)
        self.router.set_job(scope, "chores")
        # Anna is also in another chat, so her known number stays and is exported again.
        self.identity.mark_merged("group:other", "uuid-anna", ANNA)
        reference = self.worker.start_deletion(scope, None, "de", "chat")
        delete = RouterData.delete

        def delete_and_die(*args) -> None:
            delete(*args)
            raise Crash

        with patch.object(RouterData, "delete", delete_and_die), self.assertRaises(Crash):
            self.worker.run_pending()
        self.worker = self.new_worker()
        self.worker.run_pending()
        self.assertIn("group_jobs", self.files.read(reference)["parts"]["router"]["tables"])
        self.assert_all_removed(scope)

    def test_one_stuck_job_does_not_hold_up_the_next(self) -> None:
        self.bots.stuck_scope = SCOPE
        self.worker.start_deletion(SCOPE, GROUP, "de", "chat")
        self.router.set_job(f"group:{WA_GROUP}", "chores")
        self.delete(f"group:{WA_GROUP}", WA_GROUP, "en")
        self.assertEqual([job.scope_id for job in self.store.jobs()], [SCOPE])
        self.assertNotIn(WA_GROUP, self.whatsapp.groups)

    # FR9: one goodbye, then out

    def test_german_group_gets_one_goodbye_and_the_bot_leaves(self) -> None:
        reference = self.delete()
        self.assertEqual(len(self.to(GROUP)), 1)
        self.assertIn(reference, self.to(GROUP)[0])
        self.assertIn("1. Juni 2027", self.to(GROUP)[0])
        self.assertIn("gelöscht", self.to(GROUP)[0])
        self.assertNotIn(GROUP, self.signal.groups)
        self.assertEqual(self.calls[-4:], [("drop", GROUP), ("send", GROUP), ("leave", GROUP), ("list", "")])
        self.assertEqual(self.store.silenced("left"), [SCOPE])
        self.assertEqual(self.to(OPERATOR), [])
        self.assertEqual(self.events(), [("deleted", "chores, rentals")])

    def test_whatsapp_group(self) -> None:
        scope = f"group:{WA_GROUP}"
        self.router.set_job(scope, "chores")
        reference = self.delete(scope, WA_GROUP, "en")
        self.assertEqual(self.files.read(reference)["chat"]["platform"], "whatsapp")
        self.assertEqual(self.files.read(reference)["chat"]["name"], "Ferien")
        self.assertIn("1 June 2027", self.to(WA_GROUP)[0])
        self.assertNotIn(WA_GROUP, self.whatsapp.groups)

    def test_restart_after_the_goodbye_sends_no_second_one(self) -> None:
        self.worker.start_deletion(SCOPE, GROUP, "de", "chat")
        self.crash_in(self.signal, "leave_group")
        self.assertEqual(len(self.to(GROUP)), 1)
        self.worker.run_pending()
        self.assertEqual(len(self.to(GROUP)), 1)
        self.assertNotIn(GROUP, self.signal.groups)
        self.assert_all_removed()

    def test_crash_while_the_goodbye_is_sent_sends_no_second_one(self) -> None:
        self.worker.start_deletion(SCOPE, GROUP, "de", "chat")
        self.crash_in(self.signal, "send_group_message")
        self.worker.run_pending()
        self.assertEqual(self.to(GROUP), [])
        self.assertNotIn(GROUP, self.signal.groups)

    def test_failed_goodbye_does_not_stop_the_leaving(self) -> None:
        self.signal.fail.add("send")
        self.delete()
        self.assertNotIn(GROUP, self.signal.groups)
        self.assert_all_removed()
        self.assertIn(("goodbye_failed", ""), self.events())

    def test_restart_after_leaving_is_not_a_failure(self) -> None:
        self.worker.start_deletion(SCOPE, GROUP, "de", "chat")
        self.crash_in(self.store, "silence")
        self.assertNotIn(GROUP, self.signal.groups)
        self.worker.run_pending()
        self.assertEqual(self.store.silenced("left"), [SCOPE])
        self.assertEqual(self.to(OPERATOR), [])

    # FR10: silence afterwards

    def test_direct_chat_gets_nothing_after_the_goodbye(self) -> None:
        scope = f"dm:{ANNA}"
        self.router.set_job(scope, "chores")
        self.bots.add("chores", scope, chores=[{"id": 9}])
        reference = self.delete(scope, None)
        self.assertEqual(len(self.to(ANNA)), 1)
        self.assertEqual(self.calls[-2:], [("drop", ANNA), ("send", ANNA)])
        self.assertFalse(self.store.is_silenced(scope))
        self.assertEqual(self.files.read(reference)["chat"]["name"], ANNA)
        self.assert_all_removed(scope)

    def test_group_the_bot_cannot_leave(self) -> None:
        self.signal.fail.add("leave")
        reference = self.delete()
        self.assertEqual(self.store.silenced("leave_failed"), [SCOPE])
        self.assertEqual(len(self.to(GROUP)), 1)
        self.assertEqual(len(self.to(OPERATOR)), 1)
        self.assertIn(reference, self.to(OPERATOR)[0])
        self.assertIn(("leave_failed", ""), self.events())
        self.assert_all_removed()

    def test_leave_that_was_accepted_but_did_not_happen(self) -> None:
        self.signal.leave_group = lambda group_id: None
        self.delete()
        self.assertEqual(self.store.silenced("leave_failed"), [SCOPE])
        self.assertEqual(self.store.silenced("left"), [])
        self.assertEqual(len(self.to(GROUP)), 1)
        self.assertEqual(len(self.to(OPERATOR)), 1)

    def test_accepted_leave_counts_when_the_group_list_cannot_be_read(self) -> None:
        self.worker.start_deletion(SCOPE, GROUP, "de", "chat")
        self.crash_in(self.signal, "leave_group")
        self.signal.fail.add("list")
        self.worker.run_pending()
        self.assertEqual(self.store.silenced("left"), [SCOPE])
        self.assertEqual(self.to(OPERATOR), [])

    def test_unclear_membership_after_a_failed_leave_counts_as_not_left(self) -> None:
        self.worker.start_deletion(SCOPE, GROUP, "de", "chat")
        self.crash_in(self.signal, "leave_group")
        self.signal.fail.update({"leave", "list"})
        self.worker.run_pending()
        self.assertEqual(self.store.silenced("leave_failed"), [SCOPE])

    # FR23: started by the operator

    def test_operator_deletion_says_goodbye_and_leaves(self) -> None:
        self.delete(source="operator")
        self.assertEqual(len(self.to(GROUP)), 1)
        self.assertNotIn(GROUP, self.signal.groups)
        self.assert_all_removed()

    def test_operator_deletion_of_a_group_the_bot_already_left(self) -> None:
        del self.signal.groups[GROUP]
        reference = self.delete(source="operator")
        self.assertEqual(self.signal.sent, [])
        self.assertNotIn(("leave", GROUP), self.calls)
        self.assertEqual(self.backups(), [f"{reference}.json"])
        self.assertEqual(self.files.read(reference)["chat"]["name"], GROUP)
        self.assertFalse(self.store.is_silenced(SCOPE))
        self.assert_all_removed()

    def test_operator_deletion_with_unreadable_group_list_changes_nothing(self) -> None:
        self.signal.fail.add("list")
        reference = self.delete(source="operator")
        self.assert_untouched()
        self.assertEqual(self.to(GROUP), [])
        self.assertIn(reference, self.to(OPERATOR)[0])
        self.assertEqual(self.events(), [("delete_failed", "group_list")])

    # NFR5 and the thread

    def test_events_do_not_identify_the_chat(self) -> None:
        self.delete()
        self.assertNotIn(GROUP, str(self.store.events()))
        self.assertNotIn("WG Süd", str(self.store.events()))

    def test_waits_a_minute_between_attempts(self) -> None:
        with patch.object(self.worker, "run_pending"), patch.object(self.worker, "_wake") as wake:
            wake.wait.side_effect = Crash
            with self.assertRaises(Crash):
                self.worker.run()
        wake.wait.assert_called_once_with(60)

    def test_thread_survives_an_error_and_starts_a_new_job_at_once(self) -> None:
        done = threading.Event()
        tried = threading.Event()
        end_job, jobs = self.store.end_job, self.store.jobs

        def failing_once() -> list:
            if not tried.is_set():
                tried.set()
                raise RuntimeError("database is locked")
            return jobs()

        def end(reference: str) -> None:
            end_job(reference)
            done.set()

        with patch.object(self.store, "jobs", failing_once), patch.object(self.store, "end_job", end):
            self.worker.start()
            self.assertTrue(tried.wait(5))
            self.worker.start_deletion(SCOPE, GROUP, "de", "chat")
            self.assertTrue(done.wait(5))
        self.assert_all_removed()


if __name__ == "__main__":
    unittest.main()
