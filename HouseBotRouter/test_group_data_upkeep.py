"""Spec 016 FR10, FR12, FR14, FR22 and NFR5: expiry of backups and end of silence."""

from __future__ import annotations

import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from backup_files import BackupFiles
from group_data import GroupDataStore
from group_data_jobs import GroupDataWorker
from group_router import GroupRouter
from identity import IdentityStore
from job_switch import SwitchStore
from migrations import MigrationStore
from router_data import RouterData
from test_group_data_jobs import GROUP, SCOPE, WA_GROUP, Crash, FakeMessenger
from test_restore_jobs import RestoringBots

START = datetime(2027, 3, 3, 10, 15, tzinfo=timezone.utc)
WA_SCOPE = f"group:{WA_GROUP}"
MINUTE, HOUR, DAY = timedelta(minutes=1), timedelta(hours=1), timedelta(days=1)


class UpkeepTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name) / "backups"
        self.db = os.path.join(temp.name, "router.db")
        self.now = START
        self.calls: list = []
        self.router = GroupRouter(self.db, "", "", "")
        IdentityStore(self.db, lambda _: None)
        SwitchStore(self.db)
        MigrationStore(self.db)
        self.store = GroupDataStore(self.db, lambda: self.now)
        self.files = BackupFiles(str(self.directory))
        self.bots = RestoringBots(self.calls)
        self.signal = FakeMessenger(self.calls, {GROUP: "Flat"})
        self.whatsapp = FakeMessenger(self.calls, {WA_GROUP: "New flat"})
        self.worker = self.new_worker()
        logging_off = patch("group_data_jobs.logger")
        logging_off.start()
        self.addCleanup(logging_off.stop)

    def new_worker(self) -> GroupDataWorker:
        return GroupDataWorker(
            store=self.store,
            files=self.files,
            router_data=RouterData(self.db),
            bots=self.router.bot_urls,
            call_bot=self.bots.call,
            active_job=self.router.get_job,
            signal=self.signal,
            whatsapp=self.whatsapp,
            drop_queued=lambda target: None,
            clock=lambda: self.now,
        )

    def back_up(self, deleted_at: datetime) -> str:
        chat = {"scope_id": SCOPE, "group_id": GROUP, "name": "Flat", "platform": "signal", "language": "en"}
        part = {"version": 1, "tables": {"chores": [{"id": 1}]}, "counts": {"chores": 1}}
        return self.files.create(chat, "chores", {"chores": part}, deleted_at)["reference"]

    def upkeep_after(self, passed: timedelta) -> None:
        self.now += passed
        self.worker.run_upkeep()

    def references(self) -> list[str]:
        return [entry["reference"] for entry in self.files.list()]

    def events(self) -> list[tuple[str, str, str]]:
        return [(event["event"], event["reference"], event["detail"]) for event in self.store.events()]

    def run_loop(self, rounds: int) -> None:
        """The real loop of the thread, a minute per round."""
        waits = []

        def wait(_seconds: float) -> None:
            waits.append(1)
            if len(waits) == rounds:
                raise Crash
            self.now += MINUTE

        with patch.object(self.worker._wake, "wait", side_effect=wait), self.assertRaises(Crash):
            self.worker.run()

    # FR14, NFR5: expiry

    def test_only_the_backup_of_90_days_expires_and_is_recorded(self) -> None:
        young, old = self.back_up(START - 89 * DAY), self.back_up(START - 90 * DAY)
        self.worker.run_upkeep()
        self.assertEqual(self.references(), [young])
        self.assertEqual(self.events(), [("expired", old, "")])

    def test_expiry_runs_at_start_and_then_every_hour(self) -> None:
        self.worker.run_upkeep()
        reference = self.back_up(self.now - 90 * DAY)
        self.upkeep_after(HOUR - MINUTE)
        self.assertEqual(self.references(), [reference])
        self.upkeep_after(MINUTE)
        self.assertEqual(self.references(), [])

    def test_a_clock_set_back_does_not_stop_the_hourly_work(self) -> None:
        self.worker.run_upkeep()
        self.back_up(START - 200 * DAY)
        self.upkeep_after(-30 * DAY)
        self.assertEqual(self.references(), [])

    def test_an_expiry_that_could_not_be_recorded_is_recorded_later(self) -> None:
        old = {self.back_up(START - 90 * DAY), self.back_up(START - 91 * DAY)}
        with patch.object(self.store, "add_event", side_effect=OSError):
            self.worker.run_upkeep()
        self.assertEqual(self.references(), [])
        self.upkeep_after(HOUR)
        self.assertEqual({reference for _, reference, _ in self.events()}, old)
        self.assertEqual(len(self.events()), 2)

    # FR22

    def test_a_restored_backup_keeps_its_file_and_expiry_date(self) -> None:
        reference = self.back_up(START)
        expires_at = self.files.list()[0]["expires_at"]
        self.now += 10 * DAY
        self.worker.start_restore(reference, WA_SCOPE)
        self.worker.run_pending()
        self.assertIn(("restored", reference, "chores"), self.events())
        self.upkeep_after(DAY)
        self.assertEqual([(e["reference"], e["expires_at"]) for e in self.files.list()], [(reference, expires_at)])
        self.upkeep_after(79 * DAY)
        self.assertEqual(self.references(), [])

    # Files of unfinished jobs

    def test_an_unfinished_deletion_keeps_its_file_until_it_is_done(self) -> None:
        self.router.set_job(SCOPE, "chores")
        self.bots.add("chores", SCOPE, chores=[{"id": 1}])
        self.bots.down.add(("delete", "chores"))
        reference = self.worker.start_deletion(SCOPE, GROUP, "en", "chat")
        self.worker.run_pending()
        self.upkeep_after(91 * DAY)
        self.assertEqual(self.references(), [reference])
        self.bots.down.clear()
        self.worker.run_pending()
        self.assertEqual(self.store.jobs(), [])
        self.upkeep_after(HOUR)
        self.assertEqual(self.references(), [])

    def test_a_newly_stuck_deletion_does_not_hold_up_other_expiries(self) -> None:
        self.back_up(START - 90 * DAY)
        self.bots.down.add(("delete", "chores"))
        reference = self.worker.start_deletion(SCOPE, GROUP, "en", "chat")
        self.worker.run_pending()
        self.worker.run_upkeep()
        self.assertEqual(self.references(), [reference])

    def test_a_restore_that_has_not_begun_keeps_its_file(self) -> None:
        reference = self.back_up(START - 90 * DAY + MINUTE)
        self.worker.start_restore(reference, WA_SCOPE)
        self.upkeep_after(MINUTE)
        self.assertEqual(self.references(), [reference])
        self.worker.run_pending()  # refused: expired meanwhile
        self.assertIn(("restore_failed", reference, "expired"), self.events())
        self.upkeep_after(HOUR)
        self.assertEqual(self.references(), [])

    # FR10, FR12: silence

    def test_left_ends_after_a_minute(self) -> None:
        self.worker.run_upkeep()
        self.store.silence(SCOPE, "left")
        self.upkeep_after(timedelta(seconds=59))
        self.assertTrue(self.store.is_silenced(SCOPE))
        self.upkeep_after(timedelta(seconds=1))
        self.assertFalse(self.store.is_silenced(SCOPE))

    def test_leave_failed_stays_while_membership_is_unknown(self) -> None:
        self.store.silence(SCOPE, "leave_failed")
        self.signal.unknown = {SCOPE.removeprefix("group:")}
        self.worker._end_silence_where_gone()
        self.assertEqual(self.store.silenced("leave_failed"), [SCOPE])

    def test_leave_failed_lasts_as_long_as_the_bot_is_a_member(self) -> None:
        self.store.silence(SCOPE, "leave_failed")
        self.worker.run_upkeep()
        self.upkeep_after(DAY)
        self.assertTrue(self.store.is_silenced(SCOPE))
        del self.signal.groups[GROUP]
        self.upkeep_after(HOUR - MINUTE)
        self.assertTrue(self.store.is_silenced(SCOPE))
        self.upkeep_after(MINUTE)
        self.assertFalse(self.store.is_silenced(SCOPE))

    def test_an_unreadable_messenger_keeps_its_entries_and_does_not_hold_up_the_other(self) -> None:
        clients = {SCOPE: self.signal, WA_SCOPE: self.whatsapp}
        for client in clients.values():
            client.groups.clear()
        for broken, client in clients.items():
            with self.subTest(broken=broken):
                for scope_id in clients:
                    self.store.silence(scope_id, "leave_failed")
                client.fail = {"list"}
                self.upkeep_after(HOUR)
                self.assertEqual(self.store.silenced("leave_failed"), [broken])
                client.fail = set()

    def test_the_group_list_is_read_once_per_messenger_and_only_if_needed(self) -> None:
        self.worker.run_upkeep()
        self.assertEqual(self.calls, [])
        for scope_id in (SCOPE, "group:gone1=", "group:gone2="):
            self.store.silence(scope_id, "leave_failed")
        self.upkeep_after(HOUR)
        self.assertEqual(self.calls, [("list", "")])
        self.assertEqual(self.store.silenced("leave_failed"), [SCOPE])

    # Failures and the loop

    def test_one_failing_kind_does_not_stop_the_others(self) -> None:
        for target, method in ((self.store, "end_left"), (self.files, "expire"), (self.store, "silenced")):
            with self.subTest(method=method):
                self.back_up(self.now - 90 * DAY)
                self.store.silence("group:late=", "left")
                self.store.silence("group:gone=", "leave_failed")
                with patch.object(target, method, side_effect=OSError):
                    self.upkeep_after(HOUR)
                done = {
                    "end_left": not self.store.is_silenced("group:late="),
                    "expire": not self.references(),
                    "silenced": not self.store.is_silenced("group:gone="),
                }
                self.assertEqual(done, {name: name != method for name in done})
                self.upkeep_after(HOUR)

    def test_the_loop_does_the_upkeep_also_when_the_jobs_fail(self) -> None:
        self.back_up(START - 90 * DAY)
        self.store.silence(SCOPE, "left")
        with patch.object(self.worker, "run_pending", side_effect=OSError) as jobs:
            self.run_loop(rounds=2)
        self.assertEqual(jobs.call_count, 2)
        self.assertEqual(self.references(), [])
        self.assertFalse(self.store.is_silenced(SCOPE))

    def test_the_loop_expires_once_an_hour(self) -> None:
        with patch.object(self.files, "expire", return_value=[]) as expire:
            self.run_loop(rounds=61)
        self.assertEqual(expire.call_count, 2)


if __name__ == "__main__":
    unittest.main()
