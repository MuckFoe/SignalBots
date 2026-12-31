"""Spec 016 FR21: after a restore no missed reminder is sent, and the next ones come on time.

The real reminder loop runs at simulated times. Where it helps, a second chat
with the same data that was never deleted shows what "on time" means.
"""

from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

_TMP = tempfile.TemporaryDirectory()
os.environ.setdefault("SIGNAL_BOT_NUMBER", "+10000000000")
os.environ.setdefault("DATABASE_PATH", os.path.join(_TMP.name, "chores.db"))
import app as chore_app  # noqa: E402  (needs the env above)
import schedule_utils  # noqa: E402
import scope_guard  # noqa: E402
import storage as storage_module  # noqa: E402
from commands import handle_command  # noqa: E402
from schedule_utils import parse_schedule  # noqa: E402

DELETED, KEPT = "ZGVsZXRlZA", "a2VwdA"
ANNA = "+491700000001"
START = datetime(2027, 2, 1, 11, 0)  # Monday, 12:00 in Berlin
DELETE = START + timedelta(days=2)
RESTORE = DELETE + timedelta(days=21)  # Wednesday 24 February, 12:00 in Berlin
_real_connect = storage_module.Storage._connect
_plain = sqlite3.connect(":memory:")


def tearDownModule() -> None:
    _plain.close()


class Clock(datetime):
    """The time for Python and SQLite alike."""

    current = START

    @classmethod
    def utcnow(cls) -> datetime:
        return cls.current


def _sql_datetime(*args: object) -> str | None:
    args = tuple(str(Clock.current) if arg == "now" else arg for arg in args)
    return _plain.execute(f"SELECT datetime({', '.join('?' * len(args))})", args).fetchone()[0]


def _connect(self: storage_module.Storage) -> sqlite3.Connection:
    conn = _real_connect(self)
    conn.execute("PRAGMA synchronous = OFF")  # thousands of short passes
    conn.create_function("datetime", -1, _sql_datetime)
    return conn


class _Stop(Exception):
    pass


class RestoreTestCase(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.sent: list[tuple[str, datetime, str]] = []
        Clock.current = START
        for scope in scope_guard.blocked():  # left by other tests; every pass would sweep them
            scope_guard.unblock(scope)
        for patcher in (
            mock.patch.object(storage_module.Storage, "_connect", _connect),
            mock.patch.object(storage_module, "datetime", Clock),
            mock.patch.object(storage_module, "local_now", lambda tz: schedule_utils.to_local(Clock.current, tz)),
            mock.patch.object(chore_app.time, "sleep", side_effect=_Stop),
            mock.patch.object(
                chore_app, "_queue_signal_reply",
                lambda group, recipient, text: self.sent.append((group, Clock.current, text)),
            ),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.storage = storage_module.Storage(os.path.join(folder.name, "c.db"))
        patcher = mock.patch.object(chore_app, "storage", self.storage)
        patcher.start()
        self.addCleanup(patcher.stop)
        for group in (DELETED, KEPT):
            self.storage.register_group(group)
            self.storage.set_language(f"group:{group}", "en")
            self.storage.set_quiet_hours(f"group:{group}", 0, 0)
            self.storage.set_bot_id(f"group:{group}", "default")
            self.storage.add_admin(f"group:{group}", ANNA)

    def add(self, name: str, schedule: str, confirm: bool, repeat: str = "8 hours", at: int | None = None) -> None:
        for group in (DELETED, KEPT):
            scope = f"group:{group}"
            self.assertTrue(self.storage.add_chore(scope, name, parse_schedule(schedule), at))
            self.storage.set_chore_confirmation(scope, name, confirm)
            self.storage.set_chore_repeat_reminder(scope, name, parse_schedule(repeat))

    def vacation(self, delay: timedelta, duration: timedelta) -> None:
        for group in (DELETED, KEPT):
            self.storage.create_member_vacation(f"group:{group}", ANNA, delay, duration)

    def run_until(self, end: datetime) -> None:
        """One pass of the real loop every hour, up to and including `end`."""
        while True:
            with mock.patch.object(chore_app.app.logger, "exception") as failed, self.assertRaises(_Stop):
                chore_app._run_reminder_loop()
            self.assertEqual(failed.call_args_list, [])
            if Clock.current >= end:
                return
            Clock.current += timedelta(hours=1)

    def move(self, restored: datetime, new_group: str = DELETED) -> None:
        old, new = f"group:{DELETED}", f"group:{new_group}"
        part = self.storage.backup_export(old, DELETED)
        self.storage.backup_delete(old, DELETED, part["digest"])
        Clock.current += timedelta(hours=1)
        self.run_until(restored)
        # The endpoint passes an aware time.
        self.storage.backup_import(part, old, new, new_group, restored.replace(tzinfo=timezone.utc))
        self.sent.clear()

    def delete_and_restore(self, deleted: datetime = DELETE, restored: datetime = RESTORE) -> None:
        """Afterwards `sent` holds only what was sent from the restore on."""
        self.run_until(deleted)
        self.move(restored)

    def times(self, group: str = DELETED) -> list[datetime]:
        return [at for to, at, _ in self.sent if to == group]

    def texts(self, group: str = DELETED) -> list[str]:
        return [text for to, _, text in self.sent if to == group]

    def assert_like_the_kept_chat(self) -> None:
        mine, kept = ([(at, text) for to, at, text in self.sent if to == group] for group in (DELETED, KEPT))
        self.assertEqual(mine, kept)
        self.assertTrue(mine)

    def value(self, column: str, table: str = "chores") -> object:
        with self.storage._connect() as conn:
            return conn.execute(
                f"SELECT {column} FROM {table} WHERE scope_id = ?", (f"group:{DELETED}",)
            ).fetchone()[0]


class RhythmTests(RestoreTestCase):
    def test_every_monday(self) -> None:
        self.add("Bins", "monday", confirm=False)
        self.delete_and_restore()
        self.run_until(RESTORE + timedelta(days=14))
        self.assertEqual(self.times(), [datetime(2027, 3, 1, 7), datetime(2027, 3, 8, 7)])
        self.assert_like_the_kept_chat()

    def test_every_seven_days(self) -> None:
        Clock.current = datetime(2027, 1, 28, 11, 0)  # a Thursday
        self.add("Plants", "every 7 days", confirm=False)
        self.delete_and_restore()
        self.run_until(RESTORE + timedelta(days=14))
        self.assertEqual(self.times(), [datetime(2027, 2, 25, 7), datetime(2027, 3, 4, 7)])
        self.assert_like_the_kept_chat()

    def test_a_naive_time_counts_as_utc(self) -> None:
        self.add("Bins", "monday", confirm=False)
        scope = f"group:{DELETED}"
        part = self.storage.backup_export(scope, DELETED)
        stored = []
        for now in (RESTORE, RESTORE.replace(tzinfo=timezone.utc)):
            self.storage.backup_delete(scope, DELETED, None)
            self.storage.backup_import(part, scope, scope, DELETED, now)
            stored.append(self.value("last_reminded_at"))
        self.assertEqual(set(stored), {"2027-02-22 07:00:00"})

    def test_own_reminder_time_on_the_day_of_the_restore(self) -> None:
        for name, schedule in (("Bins", "wednesday"), ("Plants", "every 1 days")):
            self.add(name, schedule, confirm=False, at=18 * 60)
        self.delete_and_restore()
        self.run_until(RESTORE + timedelta(hours=5))
        self.assertEqual(self.times(), [])
        self.run_until(RESTORE + timedelta(days=1, hours=6))
        # 18:00 in Berlin: both today, the daily one again tomorrow.
        self.assertEqual(self.times(), [datetime(2027, 2, 24, 17)] * 2 + [datetime(2027, 2, 25, 17)])

    def test_every_five_hours(self) -> None:
        self.add("Oven", "every 5 hours", confirm=False)
        self.delete_and_restore()
        self.run_until(RESTORE)
        self.assertEqual(self.times(), [])
        self.run_until(RESTORE + timedelta(days=1))
        self.assert_like_the_kept_chat()

    def test_a_reminder_sent_before_the_deletion_is_not_repeated(self) -> None:
        self.add("Bins", "tuesday", confirm=False)
        self.delete_and_restore(DELETE, DELETE + timedelta(days=1))
        self.assertEqual(self.value("last_reminded_at"), "2027-02-02 07:00:00")
        self.run_until(DELETE + timedelta(days=7))
        self.assertEqual(self.times(), [datetime(2027, 2, 9, 7)])

    def test_a_chore_that_is_not_due_yet_is_left_alone(self) -> None:
        self.add("Filter", "every 2 months", confirm=False)
        self.delete_and_restore()
        self.assertIsNone(self.value("last_reminded_at"))

    def test_across_the_change_to_summer_time(self) -> None:
        self.add("Bins", "monday", confirm=False)
        self.delete_and_restore(restored=datetime(2027, 3, 31, 11, 0))
        self.run_until(datetime(2027, 4, 6, 0, 0))
        self.assertEqual(self.times(), [datetime(2027, 4, 5, 6)])

    def test_another_chat_and_timezone(self) -> None:
        self.add("Bins", "monday", confirm=False)
        self.storage.set_timezone(f"group:{DELETED}", "New York")
        self.move(RESTORE, "bmV3")
        self.run_until(datetime(2027, 3, 2, 0, 0))
        self.assertEqual(self.times("bmV3"), [datetime(2027, 3, 1, 13)])


class OpenChoreTests(RestoreTestCase):
    def assert_overdue(self) -> None:
        with mock.patch("commands.datetime", Clock):
            listing = handle_command(self.storage, "list extended", ANNA, f"group:{DELETED}", DELETED)
        self.assertIn("overdue by", str(listing))

    def test_confirmation_repeats_at_the_next_repeat_time(self) -> None:
        self.add("Bins", "thursday", confirm=True)
        self.delete_and_restore()
        self.assert_overdue()
        self.run_until(RESTORE)
        self.assertEqual(self.times(), [])
        self.run_until(RESTORE + timedelta(days=1))
        self.assertEqual(
            self.times(), [datetime(2027, 2, 24, 15), datetime(2027, 2, 24, 23), datetime(2027, 2, 25, 7)]
        )
        self.assert_like_the_kept_chat()

    def test_repeats_continue_from_the_last_one_before_the_deletion(self) -> None:
        self.add("Bins", "tuesday", confirm=True, repeat="1 days")
        self.delete_and_restore()
        self.run_until(RESTORE)
        self.assertEqual(self.times(), [])
        self.run_until(RESTORE + timedelta(days=2))
        self.assertEqual(self.times(), [datetime(2027, 2, 25, 7), datetime(2027, 2, 26, 7)])

    def test_one_time_chore_sends_nothing_for_the_gap(self) -> None:
        self.add("Parcel", "once friday", confirm=True)
        self.delete_and_restore()
        self.assert_overdue()
        self.run_until(RESTORE + timedelta(hours=3))
        self.assertEqual(self.times(), [])
        # Like any open one-time chore it keeps its repeat interval from then on.
        self.run_until(RESTORE + timedelta(days=1))
        self.assert_like_the_kept_chat()

    def test_one_time_chore_added_after_its_time_of_day(self) -> None:
        self.add("Parcel", "once today", confirm=True)  # added at 12:00, due at 08:00
        self.move(START + timedelta(hours=1))
        self.run_until(START + timedelta(hours=7))
        self.assertEqual(self.times(), [])


class VacationTests(RestoreTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.add("Bins", "every 7 days", confirm=False)

    def test_started_in_the_gap(self) -> None:
        self.vacation(timedelta(days=10), timedelta(days=20))
        self.delete_and_restore()
        self.assertEqual(self.value("status", "member_vacations"), "active")
        self.run_until(START + timedelta(days=29))
        self.assertEqual(self.texts(), [])
        self.run_until(START + timedelta(days=45))
        self.assert_like_the_kept_chat()
        self.assertEqual(sum("vacation" in text for text in self.texts()), 1)  # only its end

    def test_started_in_the_gap_with_preparations_open(self) -> None:
        self.storage.add_vacation_chore(f"group:{DELETED}", "Plants")
        self.vacation(timedelta(days=10), timedelta(days=20))
        self.delete_and_restore()
        self.assertEqual(self.value("status", "member_vacations"), "prep")
        self.run_until(RESTORE + timedelta(days=1))
        self.assertEqual(self.texts(), [])

    def test_ended_in_the_gap(self) -> None:
        self.vacation(timedelta(0), timedelta(days=10))
        self.delete_and_restore()
        self.check_ended()

    def test_started_and_ended_in_the_gap(self) -> None:
        self.vacation(timedelta(days=5), timedelta(days=10))
        self.delete_and_restore()
        self.check_ended()

    def check_ended(self) -> None:
        self.assertEqual(self.value("status", "member_vacations"), "completed")
        self.assertEqual(self.value("vacation_delay_seconds"), 10 * 24 * 3600)
        self.run_until(RESTORE + timedelta(days=16))
        self.assertFalse(any("vacation" in text for text in self.texts()))
        self.assert_like_the_kept_chat()

    def test_other_chats_are_not_touched(self) -> None:
        self.vacation(timedelta(days=5), timedelta(days=30))
        scope = f"group:{DELETED}"
        part = self.storage.backup_export(scope, DELETED)
        self.storage.backup_delete(scope, DELETED, part["digest"])
        Clock.current = RESTORE
        self.storage.backup_import(part, scope, scope, DELETED, RESTORE)
        self.run_until(RESTORE)
        self.assertEqual([to for to, _, _ in self.sent], [KEPT])  # still announced there


class LinkReminderTests(RestoreTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.storage.set_auth_reminder_enabled(f"group:{DELETED}", True)

    def test_an_overdue_one_starts_anew(self) -> None:
        restored = DELETE + timedelta(days=40)
        self.delete_and_restore(restored=restored)
        self.run_until(restored + timedelta(days=24))
        self.assertEqual(self.times(), [])
        self.run_until(restored + timedelta(days=26))
        self.assertEqual(self.times(), [restored + timedelta(days=25)])

    def test_one_that_is_not_due_keeps_its_date(self) -> None:
        self.delete_and_restore()
        self.run_until(RESTORE + timedelta(days=3))
        self.assertEqual(self.times(), [START + timedelta(days=25)])


class NormalReminderTests(RestoreTestCase):
    """Spec 004 FR4, without any restore: every reminder comes at the chore's own time."""

    def test_a_vacation_that_starts_is_no_reason_to_remind(self) -> None:
        Clock.current = datetime(2027, 1, 28, 11, 0)  # a Thursday
        self.add("Plants", "every 7 days", confirm=False)
        self.vacation(timedelta(days=12), timedelta(days=3))
        self.run_until(Clock.current + timedelta(days=30))
        reminders = [at for to, at, text in self.sent if to == KEPT and "Plants" in text]
        # Nothing on the 9th, when it starts. The one of the 11th waits until it ends.
        expected = [datetime(2027, 2, 4, 7), datetime(2027, 2, 12, 11), datetime(2027, 2, 19, 7), datetime(2027, 2, 26, 7)]
        self.assertEqual(reminders, expected)

    def test_later_reminders_keep_the_chores_own_time(self) -> None:
        self.add("Bins", "every 1 days", confirm=False, at=18 * 60)
        self.run_until(START + timedelta(days=3))
        self.assertEqual(self.times(), [datetime(2027, 2, day, 17) for day in (2, 3)])

    def test_a_reminder_held_back_overnight_does_not_move_the_next_one(self) -> None:
        self.storage.set_quiet_hours(f"group:{DELETED}", 23 * 60, 7 * 60)
        self.add("Bins", "every 1 days", confirm=False, at=23 * 60 + 30)
        self.run_until(START + timedelta(days=4))
        self.assertEqual(self.times(), [datetime(2027, 2, day, 6) for day in (3, 4, 5)])


if __name__ == "__main__":
    unittest.main()
