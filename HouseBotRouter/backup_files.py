"""Backup files of deleted groups (spec 016): one checked JSON file per deletion.

A file is written under a temporary name, read back and checked before it gets its real
name, so a file with a real name was complete when it was written. It is stored in one exact
JSON form; any other bytes count as damage.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import secrets
import threading
from collections.abc import Mapping
from contextlib import suppress
from datetime import datetime, timedelta, timezone
from pathlib import Path

FORMAT = 1
KEEP_DAYS = 90
ROUTER_PART = "router"

# No 0/O, 1/I/L: the operator types references by hand.
_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
_REFERENCE_RE = re.compile(rf"G-[{_ALPHABET}]{{6}}")
_TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
_CHAT_KEYS = {"scope_id", "group_id", "name", "platform", "language"}
_STALE_TEMPORARY = timedelta(hours=1)
_DAMAGED = "the backup file is damaged or incomplete"

logger = logging.getLogger(__name__)


class BackupError(Exception):
    """A backup could not be written, read or removed. The text is the reason, for the operator."""


class BackupFiles:
    def __init__(self, directory: str) -> None:
        self.directory = Path(directory)
        self._lock = threading.RLock()

    def new_reference(self) -> str:
        while True:
            reference = "G-" + "".join(secrets.choice(_ALPHABET) for _ in range(6))
            if not self._path(reference).exists():
                return reference

    def create(
        self, chat: Mapping, active_job: str | None, parts: Mapping[str, Mapping], now: datetime,
        reference: str | None = None,
    ) -> dict:
        """Write and check a new backup; `parts` are the exports by bot name. Returns the document."""
        with self._lock:
            reference = reference or self.new_reference()
            if self._path(reference).exists():
                raise BackupError(f"backup {reference} already exists")
            document = {
                "format": FORMAT,
                "reference": reference,
                "deleted_at": _stamp(now),
                "expires_at": _stamp(now + timedelta(days=KEEP_DAYS)),
                "chat": dict(chat),
                "active_job": active_job,
                "parts": {name: _part(export) for name, export in parts.items()},
            }
            return self._write(document)

    def replace_part(self, reference: str, name: str, export: Mapping) -> dict:
        """Put a newer export of one bot into an existing backup. On failure a complete file stays."""
        with self._lock:
            document = self.read(reference)
            document["parts"][name] = _part(export)
            return self._write(document)

    def read(self, reference: str) -> dict:
        """The checked document. Raises BackupError with the reason if anything is wrong with it."""
        path = self._path(reference)
        try:
            raw = path.read_bytes()
        except FileNotFoundError:
            raise BackupError(f"there is no backup {reference}") from None
        except OSError as error:
            raise BackupError(f"the backup file cannot be read: {error}") from error
        return _check(raw, reference)

    def list(self) -> list[dict]:
        """The fields of FR13, oldest first. Unreadable files come last, with the reason in `error`."""
        entries = []
        for reference in self._references():
            entry = dict.fromkeys(("reference", "name", "platform", "bots", "deleted_at", "expires_at", "error"))
            entry["reference"] = reference
            try:
                document = self.read(reference)
            except BackupError as error:
                entry["error"] = str(error)
            else:
                entry.update(
                    name=document["chat"]["name"],
                    platform=document["chat"]["platform"],
                    bots=sorted(set(document["parts"]) - {ROUTER_PART}),
                    deleted_at=document["deleted_at"],
                    expires_at=document["expires_at"],
                )
            entries.append(entry)
        return sorted(entries, key=lambda entry: (entry["error"] is not None, entry["deleted_at"] or ""))

    def expire(self, now: datetime) -> list[str]:
        """Remove every backup that is 90 days old; returns their references."""
        removed = []
        with self._lock:
            for reference in self._references():
                try:
                    if self._expires_at(reference) <= now:
                        self._path(reference).unlink()
                        removed.append(reference)
                except OSError:
                    logger.exception("Could not expire backup %s", reference)
            # A crash while writing leaves group data under a temporary name.
            for path in self.directory.glob(".G-*.tmp"):
                with suppress(OSError):
                    if _modified(path) + _STALE_TEMPORARY <= now:
                        path.unlink()
        return removed

    def remove(self, reference: str) -> None:
        """Remove a backup, readable or not."""
        with self._lock:
            try:
                self._path(reference).unlink()
            except FileNotFoundError:
                raise BackupError(f"there is no backup {reference}") from None
            except OSError as error:
                raise BackupError(f"the backup file cannot be removed: {error}") from error

    def _path(self, reference: str) -> Path:
        if not isinstance(reference, str) or not _REFERENCE_RE.fullmatch(reference):
            raise BackupError(f"{reference!r} is not a backup reference")
        return self.directory / f"{reference}.json"

    def _references(self) -> list[str]:
        return sorted(path.stem for path in self.directory.glob("G-*.json") if _REFERENCE_RE.fullmatch(path.stem))

    def _expires_at(self, reference: str) -> datetime:
        try:
            return _parse(self.read(reference)["expires_at"])
        except BackupError:
            # Damaged files hold group data too. Their own dates cannot be trusted.
            return _modified(self._path(reference)) + timedelta(days=KEEP_DAYS)

    def _write(self, document: dict) -> dict:
        reference = document["reference"]
        target = self._path(reference)
        temporary = self.directory / f".{reference}.tmp"
        is_new = not target.exists()
        try:
            document = {**document, "sha256": _checksum(document)}
            raw = _canonical(document)
            self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            # A mounted volume starts readable for everyone. Only take rights away here.
            self.directory.chmod(self.directory.stat().st_mode & 0o700)
            descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with open(descriptor, "wb") as file:
                file.write(raw)
                file.flush()
                os.fsync(file.fileno())
            written = temporary.read_bytes()
            if written != raw:
                raise BackupError("the backup file does not read back as it was written")
            checked = _check(written, reference)
            os.replace(temporary, target)
            self._sync_directory()
            return checked
        except (OSError, TypeError, ValueError, BackupError) as error:
            with suppress(OSError):
                temporary.unlink(missing_ok=True)
            if is_new:
                with suppress(OSError):
                    target.unlink(missing_ok=True)
            if isinstance(error, BackupError):
                raise
            raise BackupError(f"the backup cannot be written: {error}") from error

    def _sync_directory(self) -> None:
        """Makes the new name survive a power cut."""
        descriptor = os.open(self.directory, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def _part(export: Mapping) -> dict:
    return {key: export[key] for key in ("version", "tables", "counts")}


def _canonical(document: Mapping) -> bytes:
    return json.dumps(document, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")


def _checksum(document: Mapping) -> str:
    return hashlib.sha256(_canonical({key: value for key, value in document.items() if key != "sha256"})).hexdigest()


def _check(raw: bytes, reference: str) -> dict:
    try:
        document = json.loads(raw)
        intact = (
            isinstance(document, dict)
            and document.get("sha256") == _checksum(document)
            and _canonical(document) == raw
        )
    except (ValueError, RecursionError):
        intact = False
    if not intact:
        raise BackupError(_DAMAGED)
    if document.get("format") != FORMAT:
        raise BackupError(f"backup format {document.get('format')} is not supported")
    if document.get("reference") != reference:
        raise BackupError(f"the file {reference} holds another backup")
    try:
        _parse(document["deleted_at"])
        _parse(document["expires_at"])
        missing = _CHAT_KEYS - set(document["chat"])
        if missing:
            raise BackupError(f"the backup lacks {', '.join(sorted(missing))} of the chat")
        for name, part in document["parts"].items():
            tables, counts = part["tables"], part["counts"]
            for table in sorted(set(tables) | set(counts)):
                if len(tables.get(table, ())) != counts.get(table, 0):
                    raise BackupError(f"the number of rows in {name}/{table} does not match its count")
    except (KeyError, TypeError, ValueError, AttributeError) as error:
        raise BackupError(_DAMAGED) from error
    return document


def _stamp(moment: datetime) -> str:
    if moment.tzinfo is None:
        raise ValueError("a backup needs a time with a time zone")
    return moment.astimezone(timezone.utc).strftime(_TIME_FORMAT)


def _parse(stamp: str) -> datetime:
    return datetime.strptime(stamp, _TIME_FORMAT).replace(tzinfo=timezone.utc)


def _modified(path: Path) -> datetime:
    return datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
