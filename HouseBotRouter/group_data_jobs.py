"""The worker that deletes and restores a chat's data (spec 016).

One thread runs the unfinished jobs of GroupDataStore, one after the other. A job's state is
stored before each step, so a new process goes on where the last one stopped.

Deletion:

    confirmed   nothing is removed yet; any error ends the job and everything stays
    removing    the backup is checked; from here the job only goes forward, retried every minute
    goodbye     stored before the goodbye is sent, so a restart never sends a second one
    leaving     groups only

Restore:

    checking    the target is ignored from here on, so it stays as empty as it was checked to be
    importing   something may be imported; a failure or a restart undoes it, retried every minute
    announcing  all is back; stored before the message is sent, so a restart never sends it twice

Between the jobs the same thread does the upkeep: it removes expired backups and ends the silence
of chats the bot has left.

Bots, messengers and the outgoing queue are passed in. The router must ignore a chat while it
has a job or a silence entry.
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import threading
from collections.abc import Callable, Iterable
from contextlib import suppress
from datetime import datetime, timedelta, timezone

import requests

from backup_files import KEEP_DAYS, ROUTER_PART, BackupError, BackupFiles
from group_data import GroupDataStore, Job, goodbye_text, restored_text, text
from migrations import platform_of
from router_data import VERSION as ROUTER_VERSION
from router_data import Changed, Refused, RouterData
from whatsapp_client import is_whatsapp_target

RETRY_SECONDS = 60
_UPKEEP_EVERY = timedelta(hours=1)
# New exports in a row when a chat's data keeps changing; after that the job waits for its retry.
_DELETE_ATTEMPTS = 3
# Rows about people, not chats: they can still be there after a chat's own rows are gone.
_PEOPLE_TABLES = {"known_numbers", "contacts"}

# The ids a direct chat can have: a phone number or UUID on Signal, two kinds on WhatsApp.
_DIRECT_CHAT_RE = re.compile(r"dm:(?:\+\d+|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}|\d+@(?:c\.us|lid))")
# With these answers to an import, that part is certainly not in the target.
_NOT_IMPORTED = {"in_use", "refused"}
_ROUTER_REASONS = {
    "version": "this version of the router cannot read it",
    "counts": "its number of rows is wrong",
    "table": "it has an unknown table",
    "column": "it has an unknown column",
    "conflict": "some of its rows exist already",
}

logger = logging.getLogger(__name__)


class RestoreRefused(Exception):
    """A restore cannot be done. `reason` is an English sentence part for the operator, without
    chat ids or contents. `code` is one of: backup, expired, bad_target, group_list, not_member,
    busy, in_use, unknown_bot, unreachable, refused, error. `part` is the bot concerned, or "router"."""

    def __init__(self, code: str, reason: str, part: str = "") -> None:
        super().__init__(reason)
        self.code = code
        self.reason = reason
        self.part = part

    @property
    def detail(self) -> str:
        """For the operator's log."""
        return f"{self.code}, {self.part}" if self.part else self.code


class GroupDataWorker:
    def __init__(
        self,
        *,
        store: GroupDataStore,
        files: BackupFiles,
        router_data: RouterData,
        bots: Iterable[str],
        call_bot: Callable[[str, str, dict], dict],
        active_job: Callable[[str], str | None],
        signal,
        whatsapp,
        drop_queued: Callable[[str], None],
        operator_number: str = "",
        clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ) -> None:
        """call_bot(job, path, payload) raises requests.RequestException on an error status.
        drop_queued(target) drops the waiting messages to a group id or direct chat id."""
        self._store = store
        self._files = files
        self._router_data = router_data
        self._bots = bots
        self._call_bot = call_bot
        self._active_job = active_job
        self._signal = signal
        self._whatsapp = whatsapp
        self._drop_queued = drop_queued
        self._operator_number = operator_number
        self._clock = clock
        self._wake = threading.Event()
        self._last_hourly: datetime | None = None
        self._expired: list[str] = []  # removed, but not recorded yet

    def start(self) -> None:
        threading.Thread(target=self.run, name="group-data", daemon=True).start()

    def run(self) -> None:
        while True:
            for work in (self.run_pending, self.run_upkeep):
                try:
                    work()
                except Exception:
                    logger.exception("Group data worker failed")
            self._wake.wait(RETRY_SECONDS)
            self._wake.clear()

    def start_deletion(self, scope_id: str, group_id: str | None, language: str, source: str) -> str | None:
        """Store a confirmed deletion and wake the worker. source: "chat" or "operator".
        Returns the backup reference, or None if the chat already has an unfinished job."""
        reference = self._files.new_reference()
        if not self._store.create_job(reference, "delete", "confirmed", scope_id, group_id, language, source):
            return None
        self._wake.set()
        return reference

    def preview_restore(self, reference: str, scope_id: str) -> dict:
        """What a restore into this chat would do; changes nothing. Raises RestoreRefused.

        Keys: reference, deleted_at, expires_at, active_job, source, target, and counts: the
        rows to be imported as {bot or "router": {table: amount}}."""
        if self._store.job_for(scope_id) or self._store.get_job(reference):
            raise _busy()
        return self._check_restore(reference, scope_id)[1]

    def start_restore(self, reference: str, scope_id: str) -> dict:
        """Check everything, store the restore and wake the worker. Returns the preview.
        Raises RestoreRefused. The result is the event "restored" or "restore_failed"."""
        preview = self.preview_restore(reference, scope_id)
        language = preview["source"]["language"]
        if not self._store.create_job(
            reference, "restore", "checking", scope_id, _group_id(scope_id), language, "operator"
        ):
            raise _busy()
        self._wake.set()
        return preview

    def run_pending(self) -> None:
        """Take every unfinished job as far as it goes now."""
        for job in self._store.jobs():
            try:
                if job.kind == "delete":
                    self._run_deletion(job)
                elif job.kind == "restore":
                    self._run_restore(job)
            except Exception:
                logger.exception("Job %s stopped; it is tried again", job.reference)

    def run_upkeep(self) -> None:
        """End short silences; at start and then every hour also expire backups and check the
        groups the bot could not leave."""
        tasks = [self._store.end_left]
        now = self._clock()
        # Below zero: the clock was set back.
        if self._last_hourly is None or not timedelta(0) <= now - self._last_hourly < _UPKEEP_EVERY:
            self._last_hourly = now
            tasks += [self._expire_backups, self._end_silence_where_gone]
        for task in tasks:
            try:
                task()
            except Exception:
                logger.exception("Upkeep of group data failed")

    # Upkeep

    def _expire_backups(self) -> None:
        now = self._clock()
        if any(_may_need_expired_file(job, now) for job in self._store.jobs()):
            logger.warning("No backup expires now: an unfinished deletion or restore may need its file")
        else:
            self._expired += self._files.expire(now)
        while self._expired:
            self._store.add_event("expired", self._expired[0])
            self._expired.pop(0)

    def _end_silence_where_gone(self) -> None:
        silenced = {scope_id: _group_id(scope_id) for scope_id in self._store.silenced("leave_failed")}
        for client in (self._signal, self._whatsapp):
            scopes = {
                scope_id: group for scope_id, group in silenced.items() if group and self._messenger(group) is client
            }
            if not scopes:
                continue
            try:
                # Includes groups the bot may still be in: those stay silent too.
                groups = {group["id"] for group in client.list_groups()}
            except Exception:
                logger.exception("Could not read the group list; its silenced chats stay silent")
                continue
            for scope_id, group in scopes.items():
                if group not in groups:
                    self._store.end_silence(scope_id)

    # Deletion

    def _run_deletion(self, job: Job) -> None:
        state, payload = job.state, job.payload
        if state == "confirmed":
            payload = self._back_up(job)
            if payload is None:
                return
            state = "removing"
        if state == "removing":
            if not self._remove(job, payload):
                return
            self._store.add_event("deleted", job.reference, ", ".join(payload["bots"]))
            if not payload["in_chat"]:
                self._store.end_job(job.reference)
                return
            self._store.set_state(job.reference, "goodbye")
            self._say_goodbye(job, payload["expires_at"])
        if job.group_id:
            self._store.set_state(job.reference, "leaving")
            self._leave(job)
        self._store.end_job(job.reference)

    def _back_up(self, job: Job) -> dict | None:
        """Write the backup and store the job as `removing`. None: that failed and the job is over."""
        step = "group_list"
        try:
            in_chat, name = self._look_up_chat(job)
            active = self._active_job(job.scope_id)
            exports = {}
            for step in [*self._bots, ROUTER_PART]:
                exports[step] = self._export(job, step)
            step = "backup_file"
            # Left over if the process stopped right after writing it; the data may have changed since.
            with suppress(BackupError):
                self._files.remove(job.reference)
            chat = {
                "scope_id": job.scope_id,
                "group_id": job.group_id,
                "name": name,
                "platform": platform_of(_target(job)),
                "language": job.language,
            }
            parts = {part: export for part, export in exports.items() if export["counts"]}
            document = self._files.create(chat, active, parts, self._clock(), reference=job.reference)
            payload = {
                # The bot in use first, so its reminders stop first; the router's rows last.
                "todo": sorted(exports, key=lambda part: (part == ROUTER_PART, part != active)),
                "digests": {part: export["digest"] for part, export in exports.items()},
                "bots": sorted(set(parts) - {ROUTER_PART}),
                "expires_at": document["expires_at"],
                "in_chat": in_chat,
                "trying": None,
                "gone": [],
                "stuck": False,
            }
            self._store.set_state(job.reference, "removing", payload)
            return payload
        except Exception:
            logger.exception("Deletion %s failed at %s; nothing was removed", job.reference, step)
        self._give_up(job, step)
        return None

    def _look_up_chat(self, job: Job) -> tuple[bool, str]:
        """Whether the bot can still speak there, and the chat's name."""
        if job.group_id is None:
            return True, _target(job)
        name = self._groups(job.group_id).get(job.group_id)
        # A command from the chat itself shows that the bot is in it.
        return name is not None or job.source == "chat", name or job.group_id

    def _give_up(self, job: Job, step: str) -> None:
        with suppress(BackupError):
            self._files.remove(job.reference)
        self._store.add_event("delete_failed", job.reference, step)
        # Before the message: a restart must not delete after "all your data is still here".
        self._store.end_job(job.reference)
        if job.source == "chat":
            try:
                self._send(job, text(job.language, "failed"))
            except Exception:
                logger.exception("Could not tell the chat that deletion %s failed", job.reference)
        else:
            self._tell_operator(
                f"Deletion {job.reference} failed ({step}). Nothing was removed. Details are in the router's log."
            )

    def _remove(self, job: Job, payload: dict) -> bool:
        """Remove what is left to do. False: something failed, to be tried again."""
        while payload["todo"]:
            part = payload["todo"][0]
            try:
                self._remove_part(job, payload, part)
            except Exception:
                logger.exception("Deletion %s: removing the data of %s failed", job.reference, part)
                self._store_stuck(job, "removing", payload, "removal_failed", part)
                self._tell_operator_once(
                    job,
                    f"Deletion {job.reference} is stuck: the data of {part} could not be removed. "
                    "The backup exists and the chat gets no answers. I try again every minute.",
                )
                return False
        return True

    def _remove_part(self, job: Job, payload: dict, part: str) -> None:
        for _ in range(_DELETE_ATTEMPTS):
            # Still set from an earlier try: its answer never came, so it may have worked.
            unclear = payload["trying"] == part
            payload["trying"] = part
            self._store.set_state(job.reference, "removing", payload)
            if self._delete(job, part, payload["digests"][part]):
                payload["todo"].remove(part)
                payload["trying"] = None
                self._store.set_state(job.reference, "removing", payload)
                return
            export = self._export(job, part)
            if unclear and self._was_removed(job, part, export):
                payload["gone"].append(part)
            # What came after the removal must not replace the real data in the backup.
            if part not in payload["gone"]:
                self._files.replace_part(job.reference, part, export)
                if part != ROUTER_PART and export["counts"]:
                    payload["bots"] = sorted({*payload["bots"], part})
            payload["digests"][part] = export["digest"]
            payload["trying"] = None
            self._store.set_state(job.reference, "removing", payload)
        raise RuntimeError(f"the data of {part} keeps changing")

    def _was_removed(self, job: Job, part: str, export: dict) -> bool:
        """A removal takes all rows or none, so one row of the backup that is still there means none."""
        saved = _rows(self._files.read(job.reference)["parts"].get(part, {}))
        return bool(saved) and saved.isdisjoint(_rows(export))

    def _store_stuck(self, job: Job, state: str, payload: dict, event: str, part: str) -> None:
        if not payload["stuck"]:
            payload["stuck"] = True
            self._store.set_state(job.reference, state, payload)
            self._store.add_event(event, job.reference, part)

    def _tell_operator_once(self, job: Job, message: str) -> None:
        if not job.operator_told and self._tell_operator(message):
            self._store.mark_operator_told(job.reference)

    def _say_goodbye(self, job: Job, expires_at: str) -> None:
        try:
            self._drop_queued(_target(job))
            self._send(job, goodbye_text(job.language, job.reference, expires_at, job.group_id is not None))
        except Exception:
            # Not sent again: it may have arrived all the same.
            logger.exception("Could not send the goodbye of deletion %s", job.reference)
            self._store.add_event("goodbye_failed", job.reference)

    def _leave(self, job: Job) -> None:
        accepted = True
        try:
            self._messenger(job.group_id).leave_group(job.group_id)
        except Exception:
            accepted = False
            logger.exception("Could not leave the group of deletion %s", job.reference)
        # Asked either way: WhatsApp can accept the call although the bot stays in the group.
        if self._may_be_member(job.group_id, if_unknown=not accepted):
            self._store.silence(job.scope_id, "leave_failed")
            self._store.add_event("leave_failed", job.reference)
            self._tell_operator(
                f"Deletion {job.reference}: the data is removed, but I could not leave the group. "
                "I stay silent there. Please remove me from the group."
            )
            return
        self._store.silence(job.scope_id, "left")

    # Restore

    def _run_restore(self, job: Job) -> None:
        if job.state == "importing":
            self._undo_restore(job, job.payload)
            return
        payload = job.payload
        if job.state == "checking":
            payload = {"imported": [], "failure": "interrupted", "reason": "the router was restarted", "stuck": False}
            try:
                # Again: the chat may have been set up just before the job was stored.
                document, _ = self._check_restore(job.reference, job.scope_id)

                def note(parts: list[str]) -> None:
                    payload["imported"] = parts
                    self._store.set_state(job.reference, "importing", payload)

                self._import_parts(document, job.scope_id, note)
            except Exception as error:
                logger.exception("Restore %s failed", job.reference)
                if not isinstance(error, RestoreRefused):
                    error = RestoreRefused("error", "unexpected error, details are in the router's log")
                payload.update(failure=error.detail, reason=error.reason)
                self._undo_restore(job, payload)
                return
            self._store.set_state(job.reference, "announcing")
            try:
                self._send(job, restored_text(job.language, document["deleted_at"]))
            except Exception:
                # Not sent again: it may have arrived all the same.
                logger.exception("Could not tell the chat about restore %s", job.reference)
                self._store.add_event("announce_failed", job.reference)
        # Only now: a refused restore leaves a silenced chat silent.
        self._store.end_silence(job.scope_id)
        bots = [part for part in payload["imported"] if part != ROUTER_PART]
        self._store.add_event("restored", job.reference, ", ".join(sorted(bots)))
        self._store.end_job(job.reference)

    def _check_restore(self, reference: str, scope_id: str) -> tuple[dict, dict]:
        """The backup and the preview, or RestoreRefused. Changes nothing."""
        try:
            document = self._files.read(reference)
        except BackupError as error:
            raise RestoreRefused("backup", str(error)) from error
        if datetime.fromisoformat(document["expires_at"].replace("Z", "+00:00")) <= self._clock():
            raise RestoreRefused("expired", "the backup has expired")
        name = self._target_name(scope_id)
        for part in sorted(set(document["parts"]) - {ROUTER_PART} - set(self._bots)):
            raise RestoreRefused("unknown_bot", f"the backup has data of {part}, a bot that no longer runs here", part)
        # Every bot, also those that are not in the backup.
        for bot in self._bots:
            payload = {"scope_id": scope_id, "group_id": _group_id(scope_id)}
            if self._ask_bot(bot, "/internal/backup/count", payload)["total"]:
                raise _in_use(bot)
        if self._router_data.in_use(scope_id):
            raise _in_use(ROUTER_PART)
        chat = document["chat"]
        return document, {
            "reference": reference,
            "deleted_at": document["deleted_at"],
            "expires_at": document["expires_at"],
            "active_job": document["active_job"],
            "source": {key: chat[key] for key in ("scope_id", "name", "platform", "language")},
            "target": {"scope_id": scope_id, "name": name, "platform": platform_of(scope_id)},
            "counts": self._import_parts(document, scope_id),
        }

    def _target_name(self, scope_id: str) -> str:
        group_id = _group_id(scope_id)
        if group_id is None:
            # Nobody can be asked whether a direct chat exists.
            if not _DIRECT_CHAT_RE.fullmatch(scope_id):
                raise RestoreRefused("bad_target", "the target is not the id of a group or direct chat")
            return scope_id.removeprefix("dm:")
        try:
            groups = self._groups(group_id)
        except Exception as error:
            raise RestoreRefused("group_list", "the messenger does not say which groups the bot is in") from error
        if group_id not in groups:
            raise RestoreRefused("not_member", "the bot is not in the target group")
        return groups[group_id] or group_id

    def _import_parts(
        self, document: dict, scope_id: str, note: Callable[[list[str]], None] | None = None
    ) -> dict[str, dict[str, int]]:
        """Import all parts, the router's rows last; returns the amounts. Without `note` it is a dry
        run. note(parts) is called before each import with the parts that may be in the target then."""
        members, done, counts = [], [], {}
        for part in [*(bot for bot in self._bots if bot in document["parts"]), ROUTER_PART]:
            if note:
                note([*done, part])
            try:
                if part == ROUTER_PART:
                    counts[part] = self._import_router_part(document, scope_id, members, dry_run=note is None)
                else:
                    answer = self._import_bot_part(document, scope_id, part, dry_run=note is None)
                    counts[part] = answer["counts"]
                    if part == document["active_job"]:
                        members = answer["members"]
            except RestoreRefused as refused:
                if note and refused.code in _NOT_IMPORTED:
                    note(done)
                raise
            done = [*done, part]
        return counts

    def _import_bot_part(self, document: dict, scope_id: str, bot: str, dry_run: bool) -> dict:
        return self._ask_bot(
            bot,
            "/internal/backup/import",
            {
                "part": document["parts"][bot],
                "from_scope": document["chat"]["scope_id"],
                "to_scope": scope_id,
                "to_group_id": _group_id(scope_id),
                "dry_run": dry_run,
            },
        )

    def _import_router_part(self, document: dict, scope_id: str, members: list[dict], dry_run: bool) -> dict[str, int]:
        # Also without a part: a target that had moved away must answer again.
        part = document["parts"].get(ROUTER_PART) or {"version": ROUTER_VERSION, "tables": {}, "counts": {}}
        chat = document["chat"]
        try:
            return self._router_data.load(
                part, chat["scope_id"], scope_id, members, chat["language"], dry_run=dry_run
            )
        except Refused as refused:
            if refused.reason == "in_use":
                raise _in_use(ROUTER_PART) from refused
            reason = _ROUTER_REASONS.get(refused.reason, refused.reason)
            raise RestoreRefused("refused", f"the router's part cannot be imported: {reason}", ROUTER_PART) from refused
        except sqlite3.Error as error:  # rolled back
            raise RestoreRefused("refused", "the router's database cannot be written", ROUTER_PART) from error

    def _ask_bot(self, bot: str, path: str, payload: dict) -> dict:
        try:
            return self._call_bot(bot, path, payload)
        except requests.RequestException as error:
            status = error.response.status_code if error.response is not None else None
            if status == 409:
                raise _in_use(bot) from error
            if status == 422:
                reason = error.response.json().get("reason")
                raise RestoreRefused("refused", f"{bot} cannot import its part: {reason}", bot) from error
            raise RestoreRefused("unreachable", f"{bot} does not answer or reports an error", bot) from error

    def _undo_restore(self, job: Job, payload: dict) -> None:
        """Empty the target again. Only where something may be imported: a bot that refused because
        the chat is in use holds data that is not from this restore."""
        if payload["imported"]:
            self._store.set_state(job.reference, "importing", payload)
        stuck = None
        for part in list(payload["imported"]):
            try:
                self._delete(job, part, None)
            except Exception:
                logger.exception("Restore %s: undoing the import of %s failed", job.reference, part)
                stuck = stuck or part
                continue
            payload["imported"].remove(part)
            self._store.set_state(job.reference, "importing", payload)
        if stuck:
            self._store_stuck(job, "importing", payload, "undo_failed", stuck)
            self._tell_operator_once(
                job,
                f"Restore {job.reference} failed: {payload['reason']}. The data already imported into {stuck} "
                "could not be removed again. The chat gets no answers until that is done. I try again every minute.",
            )
            return
        self._store.add_event("restore_failed", job.reference, payload["failure"])
        self._store.end_job(job.reference)
        if not job.operator_told:
            self._tell_operator(f"Restore {job.reference} failed: {payload['reason']}. Nothing was changed.")

    # Bots and the router's own rows

    def _export(self, job: Job, part: str) -> dict:
        if part == ROUTER_PART:
            return self._router_data.export(job.scope_id)
        return self._call_bot(part, "/internal/backup/export", {"scope_id": job.scope_id, "group_id": job.group_id})

    def _delete(self, job: Job, part: str, digest: str | None) -> bool:
        """False: the data is not what was exported; nothing was deleted. No digest: delete anyway."""
        try:
            if part == ROUTER_PART:
                self._router_data.delete(job.scope_id, digest)
            else:
                payload = {"scope_id": job.scope_id, "group_id": job.group_id, "digest": digest}
                self._call_bot(part, "/internal/backup/delete", payload)
        except Changed:
            return False
        except requests.HTTPError as error:
            if error.response is not None and error.response.status_code == 409:
                return False
            raise
        return True

    # Messengers

    def _messenger(self, target: str):
        return self._whatsapp if is_whatsapp_target(target) else self._signal

    def _groups(self, group_id: str) -> dict[str, str]:
        """Names by id of the groups the bot is in, on the messenger of this group.

        Raises when the messenger does not tell whether the bot is in this group.
        """
        groups = self._messenger(group_id).list_groups()
        if any(group["id"] == group_id and group.get("unknown") for group in groups):
            raise requests.RequestException("The messenger does not tell whether the bot is in this group")
        return {group["id"]: group["name"] for group in groups if not group.get("unknown")}

    def _may_be_member(self, group_id: str, if_unknown: bool = True) -> bool:
        try:
            return group_id in self._groups(group_id)
        except Exception:
            logger.exception("Could not read the group list")
            return if_unknown

    def _send(self, job: Job, message: str) -> None:
        target = _target(job)
        if job.group_id and not is_whatsapp_target(target):
            self._signal.send_group_message(target, message)
        else:
            self._messenger(target).send_message(target, message)

    def _tell_operator(self, message: str) -> bool:
        """To the log and, if a number is set, as a message. False: the message did not get out."""
        logger.warning("%s", message)
        if not self._operator_number:
            return True
        try:
            self._messenger(self._operator_number).send_message(self._operator_number, message)
        except Exception:
            logger.exception("Could not send a message to the operator")
            return False
        return True


def _busy() -> RestoreRefused:
    return RestoreRefused("busy", "this chat or this backup has an unfinished deletion or restore")


def _in_use(part: str) -> RestoreRefused:
    where = "a bot is chosen there" if part == ROUTER_PART else f"{part} has data there"
    return RestoreRefused("in_use", f"the target chat is in use: {where}", part)


def _group_id(scope_id: str) -> str | None:
    return scope_id.removeprefix("group:") if scope_id.startswith("group:") else None


def _may_need_expired_file(job: Job, now: datetime) -> bool:
    """A deletion's file is never older than its job, so only a very old job can lose it."""
    if job.kind == "restore":
        return job.state == "checking"
    return datetime.fromisoformat(job.created_at.replace("Z", "+00:00")) + timedelta(days=KEEP_DAYS) <= now


def _target(job: Job) -> str:
    """Where messages to the chat go: the group id, or the person of a direct chat."""
    return job.group_id or job.scope_id.removeprefix("dm:")


def _rows(part: dict) -> set[str]:
    return {
        json.dumps([table, row], sort_keys=True)
        for table, rows in part.get("tables", {}).items()
        if table not in _PEOPLE_TABLES
        for row in rows
    }
