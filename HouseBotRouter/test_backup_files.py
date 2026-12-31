"""Spec 016 FR5, FR6, FR13–FR15, FR19, FR22 and NFR2: the backup files of deleted groups."""

from __future__ import annotations

import os
import stat
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import backup_files
from backup_files import BackupError, BackupFiles

NOW = datetime(2027, 3, 3, 10, 15, tzinfo=timezone.utc)
CHAT = {"scope_id": "group:abc", "group_id": "abc", "name": "WG Süd", "platform": "signal", "language": "de"}


def export(table: str, *names: str) -> dict:
    rows = [{"id": number, "name": name} for number, name in enumerate(names, 1)]
    return {"version": 1, "tables": {table: rows}, "counts": {table: len(rows)}, "digest": "d1"}


def mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


class BackupFilesTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name) / "backups"
        self.files = BackupFiles(str(self.directory))

    def create(self, now: datetime = NOW, **chat: str) -> str:
        parts = {"router": export("group_jobs", "x"), "chores": export("chores", "Müll", "Bad")}
        return self.files.create({**CHAT, **chat}, "chores", parts, now)["reference"]

    def path(self, reference: str) -> Path:
        return self.directory / f"{reference}.json"

    def names(self) -> list[str]:
        return sorted(os.listdir(self.directory))

    # Writing (FR5, FR6, NFR2)

    def test_one_file_holds_every_part(self) -> None:
        reference = self.create()
        self.assertRegex(reference, r"^G-[2-9A-HJKMNP-Z]{6}$")
        self.assertEqual(self.names(), [f"{reference}.json"])
        document = self.files.read(reference)
        self.assertEqual(document["format"], 1)
        self.assertEqual(document["chat"], CHAT)
        self.assertEqual(document["active_job"], "chores")
        self.assertEqual(document["deleted_at"], "2027-03-03T10:15:00Z")
        self.assertEqual(document["expires_at"], "2027-06-01T10:15:00Z")
        self.assertEqual(set(document["parts"]), {"router", "chores"})
        self.assertEqual(
            document["parts"]["chores"],
            {
                "version": 1,
                "tables": {"chores": [{"id": 1, "name": "Müll"}, {"id": 2, "name": "Bad"}]},
                "counts": {"chores": 2},
            },
        )

    def test_modes_also_for_a_directory_that_exists(self) -> None:
        self.directory.mkdir()
        self.directory.chmod(0o755)
        reference = self.create()
        self.assertEqual(mode(self.directory), 0o700)
        self.assertEqual(mode(self.path(reference)), 0o600)

    @unittest.skipIf(os.geteuid() == 0, "root can write everywhere")
    def test_unwritable_directory_raises(self) -> None:
        self.directory.mkdir()
        self.directory.chmod(0o500)
        self.addCleanup(self.directory.chmod, 0o700)
        with self.assertRaises(BackupError):
            self.create()
        self.assertEqual(self.names(), [])

    def test_failure_at_any_step_leaves_no_file(self) -> None:
        for step in ("fsync", "replace"):
            with self.subTest(step), patch.object(backup_files.os, step, side_effect=OSError("disk full")):
                with self.assertRaisesRegex(BackupError, "disk full"):
                    self.create()
            self.assertEqual(self.names(), [])

    def test_file_that_reads_back_differently_is_refused(self) -> None:
        with patch.object(Path, "read_bytes", return_value=b"{}"):
            with self.assertRaises(BackupError):
                self.create()
        self.assertEqual(self.names(), [])

    def test_wrong_row_count_is_refused(self) -> None:
        part = export("chores", "Müll")
        part["counts"]["chores"] = 2
        with self.assertRaisesRegex(BackupError, "chores"):
            self.files.create(CHAT, "chores", {"chores": part}, NOW)
        self.assertEqual(self.names(), [])

    def test_given_reference_is_used_but_never_overwrites(self) -> None:
        reference = self.files.new_reference()
        parts = {"chores": export("chores", "Müll")}
        self.assertEqual(self.files.create(CHAT, "chores", parts, NOW, reference)["reference"], reference)
        before = self.path(reference).read_bytes()
        with self.assertRaises(BackupError):
            self.files.create(CHAT, "chores", {}, NOW, reference)
        self.assertEqual(self.path(reference).read_bytes(), before)

    # Replacing one part (FR5, plan decision 2; FR22)

    def test_replace_part_changes_only_that_part(self) -> None:
        reference = self.create()
        before = self.files.read(reference)
        self.files.replace_part(reference, "chores", export("chores", "Müll", "Bad", "Flur"))
        after = self.files.read(reference)
        self.assertEqual(after["parts"]["chores"]["counts"], {"chores": 3})
        for key in ("reference", "deleted_at", "expires_at", "chat", "active_job"):
            self.assertEqual(after[key], before[key])
        self.assertEqual(after["parts"]["router"], before["parts"]["router"])
        self.assertEqual(self.names(), [f"{reference}.json"])

    def test_failed_replace_keeps_the_old_file(self) -> None:
        reference = self.create()
        before = self.path(reference).read_bytes()
        for step in ("fsync", "replace"):
            with self.subTest(step), patch.object(backup_files.os, step, side_effect=OSError("disk full")):
                with self.assertRaises(BackupError):
                    self.files.replace_part(reference, "chores", export("chores"))
            self.assertEqual(self.names(), [f"{reference}.json"])
            self.assertEqual(self.path(reference).read_bytes(), before)

    # Reading (FR19, NFR2)

    def test_cut_off_file_is_refused_with_reason(self) -> None:
        reference = self.create()
        raw = self.path(reference).read_bytes()
        self.path(reference).write_bytes(raw[: len(raw) // 2])
        with self.assertRaisesRegex(BackupError, "damaged or incomplete"):
            self.files.read(reference)

    def test_any_changed_character_is_refused(self) -> None:
        reference = self.create()
        path = self.path(reference)
        raw = path.read_bytes()
        for position in range(len(raw)):
            # Swapping the case also covers \u00fc and \u00FC, which parse to the same text.
            old = raw[position : position + 1]
            new = old.swapcase() if old.isalpha() else (b"1" if old != b"1" else b"2")
            path.write_bytes(raw[:position] + new + raw[position + 1 :])
            with self.subTest(position=position), self.assertRaises(BackupError):
                self.files.read(reference)

    def test_file_under_another_reference_is_refused(self) -> None:
        reference = self.create()
        other = self.files.new_reference()
        self.path(reference).rename(self.path(other))
        with self.assertRaises(BackupError):
            self.files.read(other)

    def test_unknown_format_is_refused(self) -> None:
        with patch.object(backup_files, "FORMAT", 2):
            reference = self.create()
        with self.assertRaisesRegex(BackupError, "format 2"):
            self.files.read(reference)

    def test_reference_from_outside_never_becomes_another_path(self) -> None:
        self.create()
        victim = self.directory.parent / "router.json"
        victim.write_text("{}")
        for bad in ("../router", "G-../../x", "", "G-7K3M9", "G-7K3M9Q\n", "g-7k3m9q", "G-7K3M9O", "/etc/passwd", None):
            for call in (
                self.files.read,
                self.files.remove,
                lambda ref: self.files.replace_part(ref, "chores", export("chores")),
            ):
                with self.subTest(bad), self.assertRaisesRegex(BackupError, "not a backup reference"):
                    call(bad)
        with self.assertRaisesRegex(BackupError, "not a backup reference"):
            self.files.create(CHAT, "chores", {}, NOW, "../router")
        self.assertEqual(victim.read_text(), "{}")

    def test_missing_file(self) -> None:
        with self.assertRaisesRegex(BackupError, "no backup"):
            self.files.read("G-7K3M9Q")

    # Listing (FR13)

    def test_list_shows_all_fields(self) -> None:
        self.assertEqual(self.files.list(), [])
        second = self.create(NOW + timedelta(days=1), name="Urlaub", platform="whatsapp")
        first = self.create()
        self.assertEqual(
            self.files.list(),
            [
                {
                    "reference": first,
                    "name": "WG Süd",
                    "platform": "signal",
                    "bots": ["chores"],
                    "deleted_at": "2027-03-03T10:15:00Z",
                    "expires_at": "2027-06-01T10:15:00Z",
                    "error": None,
                },
                {
                    "reference": second,
                    "name": "Urlaub",
                    "platform": "whatsapp",
                    "bots": ["chores"],
                    "deleted_at": "2027-03-04T10:15:00Z",
                    "expires_at": "2027-06-02T10:15:00Z",
                    "error": None,
                },
            ],
        )

    def test_damaged_file_is_listed_as_unreadable(self) -> None:
        good, bad = self.create(), self.create()
        for content in (b"", b"[]", b"\xff", b'{"parts": 1}', b"[" * 100_000):
            self.path(bad).write_bytes(content)
            with self.subTest(content[:10]):
                listed = self.files.list()
                self.assertEqual([entry["reference"] for entry in listed], [good, bad])
                self.assertIsNone(listed[0]["error"])
                self.assertIn("damaged", listed[1]["error"])
                self.assertIsNone(listed[1]["name"])

    # Expiry and removal (FR14, FR15)

    def test_expiry_removes_only_the_file_90_days_old(self) -> None:
        young = self.create(NOW - timedelta(days=89))
        old = self.create(NOW - timedelta(days=90))
        self.assertEqual(self.files.expire(NOW), [old])
        self.assertEqual(self.names(), [f"{young}.json"])
        self.assertEqual(self.files.expire(NOW), [])

    def test_expiry_does_not_move_when_a_part_is_replaced(self) -> None:
        reference = self.create(NOW - timedelta(days=90))
        self.files.replace_part(reference, "chores", export("chores"))
        self.assertEqual(self.files.expire(NOW), [reference])

    def test_damaged_file_expires_by_its_file_time(self) -> None:
        young, old = self.create(), self.create()
        for reference, days in ((young, 89), (old, 90)):
            self.path(reference).write_bytes(b"{")
            written = (NOW - timedelta(days=days)).timestamp()
            os.utime(self.path(reference), (written, written))
        self.assertEqual(self.files.expire(NOW), [old])
        self.assertEqual(self.names(), [f"{young}.json"])

    def test_expiry_clears_temporary_files_left_by_a_crash(self) -> None:
        reference = self.create()
        for name, age in ((".G-7K3M9Q.tmp", timedelta(hours=2)), (".G-7K3M9R.tmp", timedelta(minutes=1))):
            (self.directory / name).write_text("{")
            written = (NOW - age).timestamp()
            os.utime(self.directory / name, (written, written))
        self.assertEqual(self.files.expire(NOW), [])
        self.assertEqual(self.names(), [".G-7K3M9R.tmp", f"{reference}.json"])

    def test_one_file_that_cannot_be_removed_does_not_stop_the_others(self) -> None:
        references = sorted(self.create(NOW - timedelta(days=90)) for _ in range(2))
        unlink = Path.unlink

        def failing(path: Path, *args: object, **kwargs: object) -> None:
            if path.name == f"{references[0]}.json":
                raise OSError("busy")
            unlink(path, *args, **kwargs)

        with patch.object(Path, "unlink", failing), self.assertLogs(level="ERROR"):
            self.assertEqual(self.files.expire(NOW), [references[1]])

    def test_expiry_without_a_directory(self) -> None:
        self.assertEqual(self.files.expire(NOW), [])

    def test_remove(self) -> None:
        reference, other = self.create(NOW - timedelta(days=5)), self.create()
        self.files.remove(reference)
        self.assertFalse(self.path(reference).exists())
        self.assertEqual([entry["reference"] for entry in self.files.list()], [other])
        with self.assertRaisesRegex(BackupError, "no backup"):
            self.files.remove(reference)

    def test_damaged_file_can_be_removed(self) -> None:
        reference = self.create()
        self.path(reference).write_bytes(b"{")
        self.files.remove(reference)
        self.assertEqual(self.names(), [])


if __name__ == "__main__":
    unittest.main()
