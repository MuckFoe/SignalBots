"""Spec 016 FR16–FR20 and FR22: preview and restore, with fake bots and messengers."""

from __future__ import annotations

import copy
import os
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import requests

from backup_files import BackupFiles
from group_data import GroupDataStore
from group_data_jobs import GroupDataWorker, RestoreRefused
from group_router import GroupRouter
from identity import IdentityStore
from job_switch import SwitchStore
from migrations import MigrationStore
from router_data import RouterData
from test_group_data_jobs import ANNA, GROUP, OPERATOR, SCOPE, WA_GROUP, Crash, FakeBots, FakeMessenger

DELETED = datetime(2027, 3, 3, 10, 15, tzinfo=timezone.utc)
WA_SCOPE = f"group:{WA_GROUP}"
CHORES = {"chores": [{"id": 1, "name": "Kitchen"}], "members": [{"sender": ANNA, "name": "Anna"}]}
LISTINGS = {"listings": [{"id": 7, "url": "https://example.org"}]}


class RestoringBots(FakeBots):
    """Adds count, import and the delete without digest, with the answers of the real bots."""

    def __init__(self, calls: list) -> None:
        super().__init__(calls)
        self.refuse: dict[str, str] = {}
        self.refuse_real: dict[str, str] = {}
        self.before_import = lambda job: None
        self.after_import = lambda job: None
        self.bodies: list[dict] = []

    def call(self, job: str, path: str, payload: dict) -> dict:
        action = path.removeprefix("/internal/backup/")
        if action == "delete" and payload["digest"] is None:
            self.calls.append(("undo", job))
            if ("undo", job) in self.down:
                raise requests.ConnectionError("bot is down")
            self.data[job].pop(payload["scope_id"], None)
            return {"status": "deleted"}
        if action not in ("count", "import"):
            return super().call(job, path, payload)
        dry_run = payload.get("dry_run", False)
        self.calls.append(("dry_run" if dry_run else action, job))
        if (action, job) in self.down or (dry_run and ("dry_run", job) in self.down):
            raise requests.ConnectionError("bot is down")
        if action == "count":
            counts = {table: len(rows) for table, rows in self.data[job].get(payload["scope_id"], {}).items()}
            return {"counts": counts, "total": sum(counts.values()), "summary": [], "language": "en"}
        if not dry_run:
            self.before_import(job)
        self.bodies.append(payload)
        if self.data[job].get(payload["to_scope"]):
            self._fail(409, '{"error": "in_use"}')
        reason = self.refuse.get(job) or (not dry_run and self.refuse_real.get(job))
        if reason:
            self._fail(422, '{"error": "refused", "reason": "%s"}' % reason)
        tables = copy.deepcopy(payload["part"]["tables"])
        if not dry_run:
            self.data[job][payload["to_scope"]] = tables
            self.after_import(job)
        return {"counts": payload["part"]["counts"], "members": tables.get("members", [])}

    def _fail(self, status: int, body: str) -> None:
        response = requests.Response()
        response.status_code = status
        response._content = body.encode()
        raise requests.HTTPError(str(status), response=response)


class RestoreTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name) / "backups"
        self.db = os.path.join(temp.name, "router.db")
        self.now = DELETED
        self.calls: list = []
        self.router = GroupRouter(self.db, "", "", "")
        self.identity = IdentityStore(self.db, lambda _: None)
        SwitchStore(self.db)
        self.migrations = MigrationStore(self.db)
        self.store = GroupDataStore(self.db, lambda: self.now)
        self.files = BackupFiles(str(self.directory))
        self.router_data = RouterData(self.db)
        self.bots = RestoringBots(self.calls)
        self.signal = FakeMessenger(self.calls, {GROUP: "Flat"})
        self.whatsapp = FakeMessenger(self.calls, {WA_GROUP: "New flat"})
        self.worker = self.new_worker()
        logging_off = patch("group_data_jobs.logger")
        self.logger = logging_off.start()
        self.addCleanup(logging_off.stop)

        self.router.set_job(SCOPE, "chores")
        self.bots.add("chores", SCOPE, **copy.deepcopy(CHORES))
        self.bots.add("rentals", SCOPE, **copy.deepcopy(LISTINGS))
        self.reference = self.delete(SCOPE, GROUP)

    def new_worker(self) -> GroupDataWorker:
        return GroupDataWorker(
            store=self.store,
            files=self.files,
            router_data=self.router_data,
            bots=self.router.bot_urls,
            call_bot=self.bots.call,
            active_job=self.router.get_job,
            signal=self.signal,
            whatsapp=self.whatsapp,
            drop_queued=lambda target: None,
            operator_number=OPERATOR,
            clock=lambda: self.now,
        )

    def delete(self, scope_id: str, group_id: str | None) -> str:
        """Delete a chat, then forget everything the deletion itself did."""
        reference = self.worker.start_deletion(scope_id, group_id, "en", "chat")
        self.worker.run_pending()
        self.assertEqual(self.store.jobs(), [])
        self.signal.groups[GROUP] = "Flat"  # the bot is added again
        self.now += timedelta(days=10)
        with sqlite3.connect(self.db) as conn:
            conn.execute("DELETE FROM group_data_events")
        for log in (self.calls, self.signal.sent, self.whatsapp.sent):
            log.clear()
        return reference

    def restore(self, scope_id: str = WA_SCOPE) -> None:
        self.worker.start_restore(self.reference, scope_id)
        self.worker.run_pending()

    def crash_in(self, target: object, method: str) -> None:
        with patch.object(target, method, side_effect=Crash), self.assertRaises(Crash):
            self.worker.run_pending()
        self.worker = self.new_worker()

    def refused(self, code: str, scope_id: str = WA_SCOPE, reference: str | None = None) -> str:
        """Preview and restore both refuse and change nothing. Returns the reason."""
        before = self.snapshot()
        for start in (self.worker.preview_restore, self.worker.start_restore):
            with self.assertRaises(RestoreRefused) as caught:
                start(reference or self.reference, scope_id)
            self.assertEqual(caught.exception.code, code)
            self.assertTrue(caught.exception.reason)
        self.worker.run_pending()
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.signal.sent + self.whatsapp.sent, [])
        return caught.exception.reason

    def snapshot(self, events: bool = True) -> tuple:
        with sqlite3.connect(self.db) as conn:
            router = [line for line in conn.iterdump() if events or "group_data_events" not in line]
        files = {path.name: path.read_bytes() for path in self.directory.iterdir()}
        return copy.deepcopy(self.bots.data), router, files

    def rows(self, table: str, scope_id: str = WA_SCOPE) -> list[dict]:
        return self.router_data.export(scope_id)["tables"].get(table, [])

    def events(self) -> list[tuple[str, str]]:
        return [(event["event"], event["detail"]) for event in self.store.events()]

    def to_operator(self) -> list[str]:
        return [text for to, text in self.signal.sent if to == OPERATOR]

    # FR17: preview

    def test_preview_shows_everything_and_changes_nothing(self) -> None:
        before = self.snapshot()
        preview = self.worker.preview_restore(self.reference, WA_SCOPE)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(
            preview,
            {
                "reference": self.reference,
                "deleted_at": "2027-03-03T10:15:00Z",
                "expires_at": "2027-06-01T10:15:00Z",
                "active_job": "chores",
                "source": {"scope_id": SCOPE, "name": "Flat", "platform": "signal", "language": "en"},
                "target": {"scope_id": WA_SCOPE, "name": "New flat", "platform": "whatsapp"},
                "counts": {
                    "chores": {"chores": 1, "members": 1},
                    "rentals": {"listings": 1},
                    "router": {"group_jobs": 1, "migration_claims": 1},
                },
            },
        )
        self.assertNotIn("import", [action for action, _ in self.calls])
        self.assertEqual(self.signal.sent + self.whatsapp.sent, [])

    # FR16, FR20, FR22

    def test_restore_into_a_new_group_on_the_other_messenger(self) -> None:
        file = self.snapshot()[2]
        self.restore()
        self.assertEqual(self.bots.rows(WA_SCOPE), {"chores": CHORES, "rentals": LISTINGS})
        self.assertEqual(self.bots.rows(SCOPE), {})
        self.assertEqual(self.router.get_job(WA_SCOPE), "chores")
        [claim] = self.migrations.open_claims(WA_SCOPE)
        self.assertEqual((claim["old_sender"], claim["display_name"], claim["language"]), (ANNA, "Anna", "en"))
        body = self.bots.bodies[-1]
        self.assertEqual((body["from_scope"], body["to_scope"], body["to_group_id"]), (SCOPE, WA_SCOPE, WA_GROUP))
        self.assertEqual(self.whatsapp.sent, [(WA_GROUP, "✅ Your data from 3 March 2027 is back. You can carry on as before.")])
        self.assertEqual(self.signal.sent, [])
        self.assertEqual(self.store.jobs(), [])
        self.assertEqual(self.events(), [("restored", "chores, rentals")])
        self.assertEqual(self.snapshot()[2], file)
        self.assertEqual(self.files.list()[0]["expires_at"], "2027-06-01T10:15:00Z")

    def test_every_dry_run_comes_before_the_first_import(self) -> None:
        self.worker.start_restore(self.reference, WA_SCOPE)
        self.calls.clear()
        self.worker.run_pending()
        actions = [action for action, _ in self.calls if action in ("dry_run", "import")]
        self.assertEqual(actions, ["dry_run", "dry_run", "import", "import"])

    def test_restore_into_the_same_group_ends_its_silence(self) -> None:
        self.store.silence(SCOPE, "leave_failed")
        self.restore(SCOPE)
        self.assertFalse(self.store.is_silenced(SCOPE))
        self.assertEqual(self.router.get_job(SCOPE), "chores")
        self.assertEqual(self.migrations.open_claims(SCOPE), [])
        self.assertEqual(len(self.signal.sent), 1)

    def test_direct_chat(self) -> None:
        scope = f"dm:{ANNA}"
        self.router.set_job(scope, "chores")
        self.bots.add("chores", scope, chores=[{"id": 9}])
        self.reference = self.delete(scope, None)
        self.restore(scope)
        self.assertEqual(self.bots.rows(scope), {"chores": {"chores": [{"id": 9}]}})
        self.assertEqual([to for to, _ in self.signal.sent], [ANNA])

    def test_backup_without_a_router_part(self) -> None:
        self.bots.add("chores", SCOPE, chores=[{"id": 2}])
        self.reference = self.delete(SCOPE, GROUP)
        self.assertNotIn("router", self.files.read(self.reference)["parts"])
        self.restore()
        self.assertEqual(self.bots.rows(WA_SCOPE), {"chores": {"chores": [{"id": 2}]}})
        self.assertEqual(self.events(), [("restored", "chores")])

    def test_group_that_had_moved_away_answers_again(self) -> None:
        with sqlite3.connect(self.db) as conn:
            conn.execute("INSERT INTO moved_scopes (scope_id, moved_to) VALUES (?, '')", (WA_SCOPE,))
        self.restore()
        self.assertFalse(self.migrations.is_moved(WA_SCOPE))

    def test_known_number_in_the_target_does_not_block(self) -> None:
        self.identity.mark_merged(WA_SCOPE, "uuid-anna", ANNA)
        self.restore()
        self.assertEqual(self.router.get_job(WA_SCOPE), "chores")

    def test_bot_not_in_the_target_group(self) -> None:
        self.whatsapp.groups.clear()
        self.refused("not_member")

    def test_unreadable_group_list(self) -> None:
        self.whatsapp.fail.add("list")
        self.refused("group_list")

    def test_only_the_target_must_tell_whether_the_bot_is_in_it(self) -> None:
        target = WA_SCOPE.removeprefix("group:")
        self.whatsapp.unknown = {target}
        self.refused("group_list")
        self.whatsapp.groups["120363999@g.us"] = "Old group"
        self.whatsapp.unknown = {"120363999@g.us"}
        self.restore()

    def test_malformed_target(self) -> None:
        for target in ("", "Flat", "dm:", "dm:Anna", "dm:123@g.us", GROUP):
            with self.subTest(target):
                self.refused("bad_target", target)

    # FR18: the target is in use

    def test_target_used_by_a_bot_of_the_backup(self) -> None:
        self.router.set_job(WA_SCOPE, "chores")
        self.bots.add("chores", WA_SCOPE, chores=[{"id": 50}])
        self.refused("in_use")

    def test_target_used_by_another_bot(self) -> None:
        self.bots.add("expenses", WA_SCOPE, expenses=[{"id": 50}])
        self.refused("in_use")

    def test_target_with_only_a_chosen_bot(self) -> None:
        self.router.set_job(WA_SCOPE, "expenses")
        self.refused("in_use")

    def test_target_or_backup_with_an_unfinished_job(self) -> None:
        self.store.create_job("G-222222", "delete", "removing", "group:x", "x", "en", "chat", {})
        self.store.create_job(self.reference, "delete", "removing", "group:y", "y", "en", "chat", {})
        with patch.object(self.worker, "run_pending"):
            self.signal.groups["x"] = "X"
            self.refused("busy", "group:x")
            self.refused("busy")

    def test_target_set_up_after_the_restore_was_started(self) -> None:
        self.store.silence(WA_SCOPE, "leave_failed")
        self.worker.start_restore(self.reference, WA_SCOPE)
        self.bots.add("chores", WA_SCOPE, chores=[{"id": 50}])
        self.worker.run_pending()
        self.assertEqual(self.bots.rows(WA_SCOPE), {"chores": {"chores": [{"id": 50}]}})
        self.assertTrue(self.store.is_silenced(WA_SCOPE))
        self.assertEqual(self.store.jobs(), [])
        self.assertEqual(self.events(), [("restore_failed", "in_use, chores")])
        self.assertEqual(self.whatsapp.sent, [])
        self.assertEqual(len(self.to_operator()), 1)

    # FR19: unusable backups

    def test_cut_off_file(self) -> None:
        path = self.directory / f"{self.reference}.json"
        path.write_bytes(path.read_bytes()[:200])
        self.assertIn("damaged", self.refused("backup"))

    def test_no_such_backup(self) -> None:
        self.refused("backup", reference="G-222222")
        self.refused("backup", reference="../etc")

    def test_expired_backup_that_is_still_there(self) -> None:
        self.now = DELETED + timedelta(days=90)
        self.refused("expired")

    def test_bot_that_no_longer_exists(self) -> None:
        with patch.dict(self.router.bot_urls):
            del self.router.bot_urls["rentals"]
            self.assertIn("rentals", self.refused("unknown_bot"))

    def test_second_bot_refuses_in_the_dry_run(self) -> None:
        self.bots.refuse["rentals"] = "unknown version 7"
        reason = self.refused("refused")
        self.assertIn("rentals", reason)
        self.assertIn("unknown version 7", reason)
        self.assertNotIn("import", [action for action, _ in self.calls])

    def test_router_part_of_another_version(self) -> None:
        document = self.files.read(self.reference)
        self.files.replace_part(self.reference, "router", {**document["parts"]["router"], "version": 9})
        self.assertIn("router", self.refused("refused"))

    def test_bot_unreachable(self) -> None:
        for step, bot in (("count", "expenses"), ("dry_run", "rentals")):
            with self.subTest(step):
                self.bots.down = {(step, bot)}
                self.assertIn(bot, self.refused("unreachable"))

    # Undo

    def assert_undone(self, before: tuple, failure: str) -> None:
        self.assertEqual(self.snapshot(events=False), before)
        self.assertEqual(self.store.jobs(), [])
        self.assertEqual(self.events()[-1], ("restore_failed", failure))
        self.assertEqual(self.whatsapp.sent, [])
        self.assertEqual(len(self.to_operator()), 1)
        self.assertIn(self.reference, self.to_operator()[0])

    def test_second_import_fails_after_the_first(self) -> None:
        before = self.snapshot(events=False)
        self.bots.refuse_real["rentals"] = "id taken"
        self.restore()
        self.assert_undone(before, "refused, rentals")
        self.assertIn("id taken", self.to_operator()[0])
        # The bot that refused has nothing of this restore.
        self.assertEqual([job for action, job in self.calls if action == "undo"], ["chores"])

    def test_lost_answer_of_an_import_that_happened(self) -> None:
        before = self.snapshot(events=False)

        def lose_answer(job: str) -> None:
            if job == "rentals":
                raise requests.ReadTimeout("no answer")

        self.bots.after_import = lose_answer
        self.restore()
        self.assert_undone(before, "unreachable, rentals")

    def test_undo_keeps_data_that_came_in_between(self) -> None:
        def someone_was_faster(job: str) -> None:
            if job == "rentals":
                self.bots.add("rentals", WA_SCOPE, listings=[{"id": 99}])

        self.bots.before_import = someone_was_faster
        self.restore()
        self.assertEqual(self.bots.rows(WA_SCOPE), {"rentals": {"listings": [{"id": 99}]}})
        self.assertEqual(self.events(), [("restore_failed", "in_use, rentals")])

    def test_router_import_fails_last(self) -> None:
        self.identity.mark_merged(WA_SCOPE, "uuid-anna", ANNA)
        before = self.snapshot(events=False)
        self.worker.start_restore(self.reference, WA_SCOPE)
        load = self.router_data.load

        def fail(*args, dry_run: bool = False):
            if not dry_run:
                raise sqlite3.OperationalError("disk is full")
            return load(*args, dry_run=dry_run)

        with patch.object(self.router_data, "load", fail):
            self.worker.run_pending()
        self.assert_undone(before, "refused, router")

    def test_undo_is_retried_until_the_bot_answers(self) -> None:
        before = self.snapshot(events=False)
        self.bots.refuse_real["rentals"] = "id taken"
        self.bots.down.add(("undo", "chores"))
        self.restore()
        self.worker.run_pending()
        self.worker = self.new_worker()
        self.worker.run_pending()
        self.assertEqual(self.store.job_for(WA_SCOPE).state, "importing")
        self.assertEqual(len(self.to_operator()), 1)
        self.assertEqual(self.events(), [("undo_failed", "chores")])
        self.bots.down.clear()
        self.worker.run_pending()
        self.assert_undone(before, "refused, rentals")

    def test_undo_clears_the_other_bots_although_one_is_down(self) -> None:
        self.bots.down.add(("undo", "rentals"))
        with patch.object(self.router_data, "load", side_effect=[{}, {}, sqlite3.OperationalError]):
            self.restore()
        self.assertEqual(set(self.bots.rows(WA_SCOPE)), {"rentals"})

    # Restarts

    def test_restart_while_importing_undoes(self) -> None:
        before = self.snapshot(events=False)
        self.worker.start_restore(self.reference, WA_SCOPE)

        def die(job: str) -> None:
            if job == "rentals":
                raise Crash

        self.bots.after_import = die
        with self.assertRaises(Crash):
            self.worker.run_pending()
        self.worker = self.new_worker()
        self.worker.run_pending()
        self.assert_undone(before, "interrupted")

    def test_restart_after_the_router_rows_were_imported_undoes(self) -> None:
        before = self.snapshot(events=False)
        self.worker.start_restore(self.reference, WA_SCOPE)
        load = self.router_data.load

        def load_and_die(*args, dry_run: bool = False):
            counts = load(*args, dry_run=dry_run)
            if not dry_run:
                raise Crash
            return counts

        with patch.object(self.router_data, "load", load_and_die), self.assertRaises(Crash):
            self.worker.run_pending()
        self.worker = self.new_worker()
        self.worker.run_pending()
        self.assert_undone(before, "interrupted")

    def test_restart_while_checking_starts_over(self) -> None:
        self.worker.start_restore(self.reference, WA_SCOPE)
        self.crash_in(self.files, "read")
        self.worker.run_pending()
        self.assertEqual(self.events(), [("restored", "chores, rentals")])

    def test_restart_while_the_message_is_sent_sends_no_second_one(self) -> None:
        self.store.silence(WA_SCOPE, "leave_failed")
        self.worker.start_restore(self.reference, WA_SCOPE)
        self.crash_in(self.whatsapp, "send_message")
        self.worker.run_pending()
        self.assertEqual(self.whatsapp.sent, [])
        self.assertEqual(set(self.bots.rows(WA_SCOPE)), {"chores", "rentals"})
        self.assertFalse(self.store.is_silenced(WA_SCOPE))
        self.assertEqual(self.events(), [("restored", "chores, rentals")])
        self.assertEqual(self.store.jobs(), [])

    def test_failed_message_does_not_undo_the_restore(self) -> None:
        self.whatsapp.fail.add("send")
        self.restore()
        self.assertEqual(set(self.bots.rows(WA_SCOPE)), {"chores", "rentals"})
        self.assertEqual(self.events(), [("announce_failed", ""), ("restored", "chores, rentals")])

    # NFR5

    def test_events_do_not_identify_the_chat(self) -> None:
        self.restore()
        for private in (GROUP, WA_GROUP, "Flat", "New flat", ANNA):
            self.assertNotIn(private, str(self.store.events()))


if __name__ == "__main__":
    unittest.main()
