from __future__ import annotations

import os
import queue
import threading
import time
from typing import Any, Dict, Optional

import requests
from dotenv import load_dotenv
from flask import Blueprint, Flask, jsonify, request

from backup_files import BackupError, BackupFiles
import group_data
from group_data import GroupDataStore
from group_data_jobs import GroupDataWorker, RestoreRefused
from group_names import GroupNames, rename_text
from group_router import (
    PICKABLE_JOBS,
    GroupRouter,
    error_text,
    guess_language,
    job_picker_text,
    job_selected_text,
    job_set_ack,
    language_command_for,
    parse_job_and_language,
)
from identity import IdentityStore
import job_switch
from job_switch import SwitchStore
import migrations
from migrations import MigrationStore
from router_data import SCOPE_COLUMNS, RouterData
from signal_client import SignalClient
from whatsapp_client import WhatsAppClient, is_whatsapp_target


load_dotenv()

app = Flask(__name__)

SIGNAL_BOT_NUMBER = os.getenv("SIGNAL_BOT_NUMBER", "").strip()
SIGNAL_API_URL = os.getenv("SIGNAL_API_URL", "http://localhost:8080").strip()
CHORE_BOT_URL = os.getenv("CHORE_BOT_URL", "http://chore-bot:5000").strip()
RENTAL_BOT_URL = os.getenv("RENTAL_BOT_URL", "http://rental-bot:5001").strip()
EXPENSE_BOT_URL = os.getenv("EXPENSE_BOT_URL", "http://expense-bot:5002").strip()
WHATSAPP_API_URL = os.getenv("WHATSAPP_API_URL", "http://whatsapp-api:3000").strip()
WHATSAPP_API_KEY = os.getenv("WHATSAPP_API_KEY", "").strip()
DATABASE_PATH = os.getenv("DATABASE_PATH", "/data/router.db").strip()
BACKUP_DIRECTORY = os.getenv("BACKUP_DIRECTORY", "/backups").strip()
OPERATOR_NUMBER = os.getenv("RENTAL_OPERATOR_NUMBER", "").strip()
INCOMING_MAX_AGE_SECONDS = int(os.getenv("INCOMING_MAX_AGE_SECONDS", "300").strip())

if not SIGNAL_BOT_NUMBER:
    raise RuntimeError("SIGNAL_BOT_NUMBER is required in environment variables.")

router = GroupRouter(DATABASE_PATH, CHORE_BOT_URL, RENTAL_BOT_URL, EXPENSE_BOT_URL)
migration_store = MigrationStore(DATABASE_PATH)
switch_store = SwitchStore(DATABASE_PATH)
signal = SignalClient(SIGNAL_API_URL, SIGNAL_BOT_NUMBER)
whatsapp = WhatsAppClient(WHATSAPP_API_URL, WHATSAPP_API_KEY)
identity = IdentityStore(DATABASE_PATH, whatsapp.phone_for_lid)
outbound_messages: queue.Queue[Dict[str, Any]] = queue.Queue()
seen_messages: dict[str, float] = {}
seen_messages_lock = threading.Lock()
backup_files = BackupFiles(BACKUP_DIRECTORY)
group_data_store = GroupDataStore(DATABASE_PATH)
group_names = GroupNames(DATABASE_PATH)

# A request that was running when its chat was deleted (spec 016) must not answer or leave rows
# there afterwards. Kept in memory only: a restart ends those requests too.
chat_lock = threading.RLock()
deletions: dict[str, int] = {}  # chat -> how often its data was deleted
deleted_chats: set[str] = set()  # deleted and not used again since
# Held while a queued message is sent, so that the goodbye can wait for it.
send_lock = threading.Lock()


class ChatRows(RouterData):
    """The router's rows of a chat; notes when they are deleted or restored."""

    def delete(self, scope_id: str, digest: str | None = None) -> None:
        with chat_lock:
            super().delete(scope_id, digest)
            group_names.forget(scope_id)
            deletions[scope_id] = deletions.get(scope_id, 0) + 1
            deleted_chats.add(scope_id)

    def load(
        self,
        part: dict,
        old_scope: str,
        new_scope: str,
        members: list[dict],
        language: str,
        dry_run: bool = False,
    ) -> dict[str, int]:
        with chat_lock:
            counts = super().load(part, old_scope, new_scope, members, language, dry_run)
            if not dry_run:
                deleted_chats.discard(new_scope)
        return counts

    def scopes(self) -> list[str]:
        """Every chat the router has a row of."""
        query = " UNION ".join(f"SELECT {column} FROM {table}" for table, column in SCOPE_COLUMNS.items())
        with self._transaction() as conn:
            return [row[0] for row in conn.execute(query)]


chat_rows = ChatRows(DATABASE_PATH)


def _is_closed(scope_id: str) -> bool:
    """Being deleted or restored, or deleted and silent: the chat gets no answer."""
    return group_data_store.job_for(scope_id) is not None or group_data_store.is_silenced(scope_id)


def _queue_signal_reply(
    group_id: Optional[str],
    recipient: str,
    message: str,
    attachments: list[str] | None = None,
) -> None:
    target_type, target = ("group", group_id) if group_id else ("dm", recipient)
    outbound_messages.put(
        {
            "target_type": target_type,
            "target": target,
            "message": message,
            "attachments": attachments or [],
            "deletions": deletions.get(f"{target_type}:{target}", 0),
        }
    )


def _queue_signal_replies(
    group_id: Optional[str],
    recipient: str,
    messages: str | list[str] | dict,
    attachments: list[str] | None = None,
) -> None:
    if isinstance(messages, dict):
        reply = messages.get("reply", "")
        merged_attachments = messages.get("attachments") or attachments or []
        if isinstance(reply, list):
            for index, message in enumerate(reply):
                if not message:
                    continue
                message_attachments = merged_attachments if index == len(reply) - 1 else None
                _queue_signal_reply(group_id, recipient, message, message_attachments)
            return
        if reply:
            _queue_signal_reply(group_id, recipient, reply, merged_attachments)
        return
    if isinstance(messages, str):
        if messages:
            _queue_signal_reply(group_id, recipient, messages, attachments)
        return
    for index, message in enumerate(messages):
        if message:
            message_attachments = attachments if index == len(messages) - 1 else None
            _queue_signal_reply(group_id, recipient, message, message_attachments)


def _send_next() -> None:
    item = outbound_messages.get()
    try:
        scope_id = f"{item['target_type']}:{item['target']}"
        attachments = item.get("attachments") or None
        with send_lock:
            if item["deletions"] != deletions.get(scope_id, 0) or _is_closed(scope_id):
                app.logger.info("Dropped a message to a deleted chat")
            elif is_whatsapp_target(item["target"]):
                whatsapp.send_message(item["target"], item["message"], attachments)
            elif item["target_type"] == "group":
                signal.send_group_message(item["target"], item["message"], attachments)
            else:
                signal.send_message(item["target"], item["message"], attachments)
    except Exception as exc:
        app.logger.exception("Failed sending Signal reply: %s", exc)
    finally:
        outbound_messages.task_done()


def _run_signal_send_loop() -> None:
    while True:
        _send_next()


def _drop_queued(target: str) -> None:
    """Called before the goodbye. _send_next drops what still waits for a deleted chat, so
    this only has to wait for a message that is being sent right now."""
    with send_lock:
        pass


def _extract_message_payload(body: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    envelope = body.get("envelope", {})
    if not envelope:
        params = body.get("params", {}) or {}
        envelope = params.get("envelope", {})
        if not envelope:
            result = params.get("result", {}) or {}
            envelope = result.get("envelope", {})

    source = envelope.get("sourceNumber") or envelope.get("source")
    data_message = envelope.get("dataMessage", {}) or {}
    message = data_message.get("message") or ""
    attachments = data_message.get("attachments") or []
    if not source:
        return None
    group_info = data_message.get("groupInfo", {}) or {}
    group_id = group_info.get("groupId")
    if not message and not attachments:
        # A group update (a new name, members, a picture) has no text; spec 001 FR16 answers a rename.
        if group_id and group_info.get("type") == "UPDATE" and group_info.get("groupName"):
            return {"rename": True, "source": source, "group_id": group_id, "name": group_info["groupName"]}
        return None
    timestamp = envelope.get("timestamp") or data_message.get("timestamp") or ""
    return {
        "source": source,
        "source_uuid": envelope.get("sourceUuid") or "",
        "message": message,
        "group_id": group_id,
        "timestamp": str(timestamp),
        "attachments": attachments,
        "group_name": group_info.get("groupName") or "",
    }


def _extract_whatsapp_payload(body: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if body.get("event") == "group.v2.update":  # spec 001 FR16; also new descriptions, settings
        group = (body.get("payload") or {}).get("group") or {}
        group_id, subject = group.get("id") or "", group.get("subject") or ""
        if isinstance(group_id, dict):
            group_id = group_id.get("_serialized") or ""
        if group_id.endswith("@g.us") and subject:
            return {"rename": True, "source": "", "group_id": group_id, "name": subject}
        return None
    if body.get("event") != "message":
        return None
    data = body.get("payload", {}) or {}
    if data.get("fromMe"):
        return None
    chat_id = data.get("from") or ""
    message = data.get("body") or ""
    if not message:
        return None
    if chat_id.endswith("@g.us"):
        source = data.get("participant")
        group_id = chat_id
    elif chat_id.endswith(("@c.us", "@lid")):
        source = chat_id
        group_id = None
    else:
        # status@broadcast, channels (@newsletter) and the like are not chats.
        return None
    if not source:
        return None
    return {
        "source": source,
        "message": message,
        "group_id": group_id,
        "timestamp": str(data.get("timestamp") or ""),
        "attachments": [],
    }


def _is_duplicate_message(payload: Dict[str, Any]) -> bool:
    timestamp = payload.get("timestamp")
    if not timestamp:
        return False
    now = time.time()
    attachment_ids = ",".join(
        sorted(
            str(a.get("id") or a.get("attachmentId") or "")
            for a in (payload.get("attachments") or [])
        )
    )
    key = "|".join(
        [
            payload.get("source", ""),
            payload.get("group_id") or "",
            timestamp,
            payload.get("message", ""),
            attachment_ids,
        ]
    )
    with seen_messages_lock:
        for existing_key, expires_at in list(seen_messages.items()):
            if expires_at <= now:
                del seen_messages[existing_key]
        if key in seen_messages:
            return True
        seen_messages[key] = now + 10 * 60
    return False


def _message_timestamp_seconds(payload: Dict[str, str]) -> Optional[float]:
    raw_timestamp = payload.get("timestamp", "").strip()
    if not raw_timestamp or not raw_timestamp.isdigit():
        return None
    timestamp = float(raw_timestamp)
    while timestamp > 10_000_000_000:
        timestamp /= 1000
    return timestamp


def _is_stale_message(payload: Dict[str, str]) -> bool:
    if INCOMING_MAX_AGE_SECONDS <= 0:
        return False
    message_timestamp = _message_timestamp_seconds(payload)
    if message_timestamp is None:
        return False
    return time.time() - message_timestamp > INCOMING_MAX_AGE_SECONDS


def _call_bot(job: str, path: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    response = requests.post(f"{router.bot_urls[job]}{path}", json=payload, timeout=30)
    response.raise_for_status()
    return response.json()


# Started with the send loop, at the end of this file.
group_data_worker = GroupDataWorker(
    store=group_data_store,
    files=backup_files,
    router_data=chat_rows,
    bots=router.bot_urls,
    call_bot=_call_bot,
    active_job=router.resolve_job,
    signal=signal,
    whatsapp=whatsapp,
    drop_queued=_drop_queued,
    operator_number=OPERATOR_NUMBER,
)


def _handle_migration(scope_id: str, sender: str, text: str, group_id: str) -> Optional[str]:
    code = migrations.parse_code(text)
    if code is not None:
        return _complete_migration(scope_id, sender, group_id, code, text)
    target = migrations.parse_start(text)
    if target is not None:
        return _start_migration(scope_id, sender, group_id, target, text)
    claimed_name = migrations.parse_claim(text)
    if claimed_name is not None:
        return _claim_identity(scope_id, sender, claimed_name)
    return None


def _start_migration(scope_id: str, sender: str, group_id: str, target: str, text: str) -> Optional[str]:
    job = router.resolve_job(scope_id)
    if job is None:
        return None
    info = _call_bot(job, "/internal/scope", {"scope_id": scope_id, "sender": sender})
    language = info.get("language") or migrations.code_language(text)
    platform = migrations.PLATFORM_NAMES[target]
    if migrations.platform_of(group_id) == target:
        return migrations.text(language, "already_there", platform=platform)
    if not info.get("is_admin"):
        return migrations.text(language, "not_admin")
    code = migration_store.create_code(scope_id, group_id, job, target, sender, language)
    return migrations.text(language, "start_ok", platform=platform, code=code)


def _complete_migration(scope_id: str, sender: str, group_id: str, code: str, text: str) -> str:
    row = migration_store.get_code(code)
    if row is None or group_data_store.job_for(row["from_scope"]) is not None:
        return migrations.text(migrations.code_language(text), "invalid_code")
    language = row["language"]
    platform = migrations.PLATFORM_NAMES[row["target_platform"]]
    if migrations.platform_of(group_id) != row["target_platform"]:
        return migrations.text(language, "wrong_platform", platform=platform)
    if router.resolve_job(scope_id) is not None:
        return migrations.text(language, "target_in_use")
    job = row["job"]
    try:
        result = _call_bot(
            job,
            "/internal/migrate",
            {
                "from_scope": row["from_scope"],
                "to_scope": scope_id,
                "from_group_id": row["from_group_id"],
                "to_group_id": group_id,
                "sender": sender,
            },
        )
    except requests.RequestException:
        app.logger.exception("Moving %s to %s failed", row["from_scope"], scope_id)
        return migrations.text(language, "failed")
    members = result.get("members") or []
    language = result.get("language") or language
    migration_store.finish_move(code, row["from_scope"], scope_id, job, members, language)
    # The mover already sees the claim prompt below; don't repeat it as a hint.
    migration_store.hint_once(scope_id, sender)
    _queue_signal_reply(row["from_group_id"], "", migrations.text(language, "old_notice", platform=platform))
    reply = migrations.text(language, "done")
    if members:
        reply += "\n\n" + migrations.claim_prompt(language, [member["name"] for member in members])
    return reply


def _claim_identity(scope_id: str, sender: str, name: str) -> Optional[str]:
    claims = migration_store.open_claims(scope_id)
    match = next((claim for claim in claims if claim["display_name"].casefold() == name.casefold()), None)
    if match is None:
        # Not a known old name: an ordinary message like "ich bin gleich da".
        return None
    language = match["language"]
    already = migration_store.claimed_name(scope_id, sender)
    if already:
        return migrations.text(language, "claim_already", name=already)
    job = router.resolve_job(scope_id)
    if job is None:
        return None
    _call_bot(
        job,
        "/internal/merge_member",
        {"scope_id": scope_id, "old_sender": match["old_sender"], "new_sender": sender},
    )
    migration_store.mark_claimed(scope_id, match["old_sender"], sender)
    return migrations.text(language, "claim_ok", name=match["display_name"])


def _handle_job_switch(scope_id: str, sender: str, text: str, group_id: Optional[str], job: str) -> Optional[str | list[str]]:
    """admin switch bot and its answers (spec 001 FR13). None: an ordinary message for the bot."""
    pending = switch_store.get(scope_id, sender)
    if pending is not None:
        return _continue_job_switch(pending, scope_id, sender, text, group_id)
    if not job_switch.is_start(text):
        return None
    info = _call_bot(job, "/internal/scope", {"scope_id": scope_id, "sender": sender})
    language = info.get("language") or job_switch.start_language(text)
    if group_id and not info.get("is_admin"):
        return job_switch.text(language, "not_admin")
    options = [candidate for candidate in PICKABLE_JOBS if candidate != job]
    if not options:
        return job_switch.text(language, "nothing_else")
    switch_store.start(scope_id, sender, job, language)
    return job_switch.pick_text(language, job, options)


def _continue_job_switch(pending, scope_id: str, sender: str, text: str, group_id: Optional[str]) -> Optional[str | list[str]]:
    language, old_job = pending["language"], pending["old_job"]
    old_name = job_switch.job_name(language, old_job)
    decision = job_switch.answer(text)
    if pending["new_job"] is None:
        picked, _ = parse_job_and_language(text)
        if decision is False or picked == old_job:
            switch_store.clear(scope_id)
            return job_switch.text(language, "cancelled", old=old_name)
        if picked is None:
            switch_store.clear(scope_id)  # not an answer to the question: an ordinary message
            return None
        switch_store.choose(scope_id, picked)
        return job_switch.text(language, "confirm", old=old_name, new=job_switch.job_name(language, picked))
    switch_store.clear(scope_id)
    if decision is None:
        return None
    if not decision:
        return job_switch.text(language, "cancelled", old=old_name)
    new_job = pending["new_job"]
    router.set_job(scope_id, new_job)
    replies = [job_switch.text(language, "done", new=job_switch.job_name(language, new_job))]
    try:
        # A bot this chat has not used before gets the language right away (its setup, which also
        # makes the sender its first admin). One it used before still has its settings and data.
        if not _call_bot(new_job, "/internal/scope", {"scope_id": scope_id, "sender": sender}).get("has_admins"):
            result = router.forward(new_job, scope_id, sender, language_command_for(language), group_id)
            reply = result.get("reply")
            replies.extend(reply if isinstance(reply, list) else [reply] if reply else [])
    except requests.RequestException:
        app.logger.exception("Setting up %s in %s after a switch failed", new_job, scope_id)
    return replies


def _handle_deletion(scope_id: str, sender: str, text: str, group_id: Optional[str], job: str) -> Optional[str]:
    """admin delete group and its answers (spec 016). None: an ordinary message for the bot;
    "": handled, and the worker answers."""
    if group_data.is_ask(text):
        return _ask_deletion(scope_id, sender, text, group_id, job)
    if group_data.is_confirm(text):
        deletion = group_data_store.take_request(scope_id, sender)
        if deletion is not None:
            group_data_worker.start_deletion(scope_id, group_id, deletion["language"], "chat")
            return ""
        deletion = group_data_store.get_request(scope_id)
        return group_data.text(deletion["language"], "not_requester") if deletion is not None else None
    if group_data.is_cancel(text):
        deletion = group_data_store.take_request(scope_id, sender)
        return group_data.text(deletion["language"], "cancelled") if deletion is not None else None
    return None


def _ask_deletion(scope_id: str, sender: str, text: str, group_id: Optional[str], job: str) -> str:
    language = group_data.ask_language(text)
    summary: list[str] = []
    try:
        info = _call_bot(job, "/internal/scope", {"scope_id": scope_id, "sender": sender})
        language = info.get("language") or language
        if group_id and info.get("has_admins") and not info.get("is_admin"):
            return group_data.text(language, "not_admin")
        for bot in sorted(router.bot_urls, key=lambda name: name != job):
            stored = _call_bot(
                bot, "/internal/backup/count", {"scope_id": scope_id, "group_id": group_id, "language": language}
            )
            if stored["total"]:
                summary.extend(stored["summary"])
    except requests.RequestException:
        # Without every bot the list would be incomplete, and the backup would fail anyway.
        app.logger.exception("Could not read what is stored for %s", scope_id)
        return group_data.text(language, "failed")
    group_data_store.ask(scope_id, sender, language)
    return group_data.question_text(language, summary, group_id is not None)


def _clean_up_overtaken(scope_id: str, sender: str, deletions_before: int) -> None:
    """At the end of a request: remove what it wrote after its chat was deleted."""
    with chat_lock:
        # In use again: the rows there belong to the new chat.
        if deletions.get(scope_id, 0) != deletions_before and scope_id in deleted_chats:
            chat_rows.delete(scope_id)
            group_data_store.take_request(scope_id, sender)


def _merge_aliases(job: str, scope_id: str, member: str) -> None:
    # Rows stored under another id of the same number (an older "@c.us", "@lid"
    # or Signal UUID) fold into the number once per scope.
    for alias in identity.unmerged_aliases(scope_id, member):
        try:
            _call_bot(job, "/internal/merge_member", {"scope_id": scope_id, "old_sender": alias, "new_sender": member})
        except requests.RequestException:
            app.logger.exception("Merging %s into %s in %s failed", alias, member, scope_id)
            continue
        identity.mark_merged(scope_id, alias, member)
    migration_store.claim_own(scope_id, [member, *identity.aliases(member)], member)


def _claim_hint(scope_id: str, sender: str) -> Optional[str]:
    claims = migration_store.open_claims(scope_id)
    if not claims or migration_store.claimed_name(scope_id, sender):
        return None
    if not migration_store.hint_once(scope_id, sender):
        return None
    return migrations.claim_prompt(claims[0]["language"], [claim["display_name"] for claim in claims])


def _handle_rename(group_id: str, name: str) -> tuple[dict, int]:
    """Spec 001 FR16: a set-up group that gets a new name hears that the bot noticed, in its language.
    Silent when the name is the one known, or no name was known yet (other updates look the same)."""
    scope_id = f"group:{group_id}"
    old = group_names.remember(scope_id, name)
    if old is None or old == name:
        return {"status": "noted"}, 200
    job = router.resolve_job(scope_id)
    with chat_lock:
        closed = _is_closed(scope_id)
    if job is None or closed or migration_store.is_moved(scope_id):
        return {"status": "noted"}, 200
    try:
        language = _call_bot(job, "/internal/scope", {"scope_id": scope_id, "sender": ""}).get("language")
    except requests.RequestException:
        app.logger.warning("No language for %s; the rename reply is in German", scope_id)
        language = None
    _queue_signal_replies(group_id, "", rename_text(language, name))
    return {"status": "processed"}, 200


def learn_group_names() -> None:
    """Every group's current name from Signal and WhatsApp, so the first rename after a start is
    answered too. A messenger that cannot be read is left for its own updates to fill in."""
    for messenger in (signal, whatsapp):
        try:
            groups = messenger.list_groups()
        except requests.RequestException:
            app.logger.warning("Group names of %s could not be read", type(messenger).__name__)
            continue
        for group in groups:
            if group.get("id") and group.get("name"):
                group_names.remember(f"group:{group['id']}", group["name"])


def _learn_group_names_soon() -> None:
    time.sleep(60)  # the messengers start with the stack; WhatsApp needs about a minute
    learn_group_names()


@app.get("/health")
def health() -> tuple[dict, int]:
    return {"status": "ok", "service": "router"}, 200


@app.post("/webhook")
def webhook() -> tuple[dict, int]:
    body = request.get_json(silent=True) or {}
    return _process_incoming(_extract_message_payload(body))


@app.post("/webhook/whatsapp")
def webhook_whatsapp() -> tuple[dict, int]:
    body = request.get_json(silent=True) or {}
    return _process_incoming(_extract_whatsapp_payload(body))


def _process_incoming(payload: Optional[Dict[str, Any]]) -> tuple[dict, int]:
    if payload is None:
        return {"status": "ignored"}, 200

    if payload.get("rename"):
        if payload["source"] == SIGNAL_BOT_NUMBER:
            return {"status": "ignored_self"}, 200
        return _handle_rename(payload["group_id"], payload["name"])

    sender = payload["source"]
    incoming_text = payload.get("message", "")
    incoming_attachments = payload.get("attachments") or []
    incoming_group_id = payload.get("group_id")
    if sender == SIGNAL_BOT_NUMBER:
        return {"status": "ignored_self"}, 200
    if _is_stale_message(payload):
        return {"status": "ignored_stale"}, 200
    if _is_duplicate_message(payload):
        return {"status": "ignored_duplicate"}, 200

    scope_id = f"group:{incoming_group_id}" if incoming_group_id else f"dm:{sender}"
    if incoming_group_id and payload.get("group_name"):
        group_names.remember(scope_id, payload["group_name"])  # Signal tells the name with every message

    with chat_lock:
        if _is_closed(scope_id):
            return {"status": "ignored_deleted"}, 200
        deletions_before = deletions.get(scope_id, 0)
        deleted_chats.discard(scope_id)

    def overtaken() -> bool:
        return deletions.get(scope_id, 0) != deletions_before or _is_closed(scope_id)

    def answer(messages: str | list[str] | dict) -> None:
        with chat_lock:
            if deletions.get(scope_id, 0) == deletions_before:
                _queue_signal_replies(incoming_group_id, sender, messages)

    member = sender
    try:
        if payload.get("source_uuid"):
            identity.remember(payload["source_uuid"], sender)
        # In groups the bots know a person by phone number, so the same person
        # stays one member across Signal and WhatsApp. DMs keep the chat id,
        # which is also where the bots send DM reminders.
        member = identity.canonical(sender) if incoming_group_id else sender
        job = router.resolve_job(scope_id)
        if incoming_group_id:
            if job is not None:
                _merge_aliases(job, scope_id, member)
            migration_reply = _handle_migration(scope_id, member, incoming_text, incoming_group_id)
            if migration_reply is not None:
                answer(migration_reply)
                return jsonify({"status": "processed"}), 200
        if migration_store.is_moved(scope_id):
            return {"status": "ignored_moved"}, 200
        if overtaken():
            return {"status": "ignored_deleted"}, 200

        if job is not None:
            switch_reply = _handle_job_switch(scope_id, member, incoming_text, incoming_group_id, job)
            if switch_reply is not None:
                answer(switch_reply)
                return jsonify({"status": "processed"}), 200
            deletion_reply = _handle_deletion(scope_id, member, incoming_text, incoming_group_id, job)
            if deletion_reply is not None:
                answer(deletion_reply)
                return jsonify({"status": "processed"}), 200

        if job is None:
            picked, picked_language = parse_job_and_language(incoming_text)
            if picked:
                router.set_job(scope_id, picked)
                if picked_language:
                    result = router.forward(
                        picked,
                        scope_id,
                        member,
                        language_command_for(picked_language),
                        incoming_group_id,
                    )
                    reply = result.get("reply", "") or job_selected_text(picked, picked_language)
                else:
                    reply = job_set_ack(picked, guess_language(incoming_text))
                answer(reply)
                return jsonify({"status": "processed"}), 200
            answer(job_picker_text(incoming_text))
            return jsonify({"status": "processed"}), 200

        result = router.forward(
            job, scope_id, member, incoming_text, incoming_group_id, incoming_attachments
        )
        if overtaken():
            return {"status": "ignored_deleted"}, 200
        if result.get("status") == "ignored_wrong_bot":
            return {"status": "ignored_wrong_bot"}, 200
        if result.get("action") == "delete_group":
            answer(_ask_deletion(scope_id, member, incoming_text, incoming_group_id, job))
            return jsonify({"status": "processed"}), 200
        reply = result.get("reply", "")
        attachments = result.get("attachments") or []
        if attachments:
            answer({"reply": reply, "attachments": attachments})
        else:
            answer(reply)
        hint = _claim_hint(scope_id, member)
        if hint:
            answer(hint)
        app.logger.info("Routed %s message for %s", job, scope_id)
    except Exception as exc:
        app.logger.exception("Router failed: %s", exc)
        answer(error_text(incoming_text))
    finally:
        _clean_up_overtaken(scope_id, member, deletions_before)

    return jsonify({"status": "processed"}), 200


# The operator's endpoints (spec 016), for operator_cli.py. They return names, amounts and dates,
# never rows of a backup (NFR2). Chat ids are sent in the body, so the access log has none.
operator = Blueprint("operator", __name__, url_prefix="/operator")

# How a job ended, from its last such event: event -> (kind, status).
_JOB_RESULTS = {
    "deleted": ("delete", "done"),
    "delete_failed": ("delete", "failed"),
    "restored": ("restore", "done"),
    "restore_failed": ("restore", "failed"),
}


class OperatorRefused(Exception):
    def __init__(self, code: str, reason: str, part: str = "", status: int = 409) -> None:
        super().__init__(reason)
        self.answer = {"error": code, "reason": reason, "part": part}
        self.status = status


@operator.before_request
def _only_from_inside() -> Optional[tuple[dict, int]]:
    # The address of the connection itself. Calls through the published port come from Docker's
    # gateway. Never put a proxy fix in front of this app: it would trust a header instead.
    if request.remote_addr != "127.0.0.1":
        return {"error": "forbidden", "reason": "only for calls from inside the container", "part": ""}, 403
    return None


@operator.errorhandler(OperatorRefused)
def _operator_refused(refused: OperatorRefused) -> tuple[dict, int]:
    return refused.answer, refused.status


@operator.errorhandler(RestoreRefused)
def _restore_refused(refused: RestoreRefused) -> tuple[dict, int]:
    return {"error": refused.code, "reason": refused.reason, "part": refused.part}, 409


@operator.errorhandler(BackupError)
def _backup_error(error: BackupError) -> tuple[dict, int]:
    return {"error": "backup", "reason": str(error), "part": ""}, 409


@operator.errorhandler(Exception)
def _operator_failed(error: Exception) -> tuple[dict, int]:
    app.logger.error("Operator call failed", exc_info=error)
    return {"error": "error", "reason": "unexpected error, details are in the router's log", "part": ""}, 500


def _operator_field(name: str) -> str:
    value = (request.get_json(silent=True) or {}).get(name)
    if not isinstance(value, str) or not value.strip():
        raise OperatorRefused("bad_request", f"{name} is missing", status=400)
    return value.strip()


def _operator_reference() -> str:
    return _operator_field("reference").upper()  # typed by hand


def _operator_chat() -> str:
    scope_id = _operator_field("chat")
    if not scope_id.startswith(("group:", "dm:")):
        raise OperatorRefused("bad_chat", "a chat id starts with group: or dm:", status=400)
    return scope_id


def _groups_by_chat(platform: str) -> Optional[dict[str, dict]]:
    """The messenger's groups by chat (see list_groups); None if it does not say."""
    client = whatsapp if platform == "whatsapp" else signal
    try:
        return {f"group:{group['id']}": group for group in client.list_groups()}
    except Exception:
        app.logger.exception("Could not read the %s groups", platform)
        return None


def _chat_view(scope_id: str, groups: Optional[dict[str, dict]]) -> dict:
    """name and in_chat are None when they are not known."""
    view = {"id": scope_id, "platform": migrations.platform_of(scope_id)}
    if scope_id.startswith("dm:"):
        return {**view, "name": scope_id.removeprefix("dm:"), "in_chat": True}
    group = (groups or {}).get(scope_id, {})
    unknown = groups is None or group.get("unknown", False)
    return {
        **view,
        "name": group.get("name") or None,
        "in_chat": None if unknown else bool(group),
    }


def _count_stored(bot: str, scope_id: str, language: Optional[str]) -> dict:
    """Without a language, the bot answers in the chat's own and names it."""
    group_id = scope_id.removeprefix("group:") if scope_id.startswith("group:") else None
    return _call_bot(bot, "/internal/backup/count", {"scope_id": scope_id, "group_id": group_id, "language": language})


def _amounts(scope_id: str) -> dict:
    """What every bot and the router hold for a chat, and its language."""
    active = router.resolve_job(scope_id)
    language = None
    bots = {}
    for bot in sorted(router.bot_urls, key=lambda name: name != active):
        try:
            stored = _count_stored(bot, scope_id, language)
        except requests.RequestException as error:
            app.logger.exception("Could not read what %s has stored", bot)
            raise OperatorRefused("unreachable", f"{bot} does not answer or reports an error", bot) from error
        if stored["total"]:
            bots[bot] = {key: stored[key] for key in ("total", "counts", "summary")}
        if language is None and (bot == active or stored["total"]):
            language = stored["language"]
    if not bots and not chat_rows.in_use(scope_id):
        raise OperatorRefused("no_data", "nothing is stored for this chat")
    groups = _groups_by_chat(migrations.platform_of(scope_id)) if scope_id.startswith("group:") else None
    return {
        "chat": _chat_view(scope_id, groups),
        "active_job": active,
        "language": language or "en",
        "bots": bots,
        "router": chat_rows.count(scope_id),
    }


@operator.post("/chats")
def operator_chats() -> dict:
    groups = {platform: _groups_by_chat(platform) for platform in migrations.PLATFORM_NAMES}
    unreadable = {platform for platform, names in groups.items() if names is None}
    member_of = {scope_id for names in groups.values() for scope_id in names or ()}
    chats = []
    for scope_id in sorted({*chat_rows.scopes(), *member_of}):
        bots = []
        for bot in router.bot_urls:
            # A bot that hangs would cost its time limit for every chat.
            if bot in unreadable:
                continue
            try:
                if _count_stored(bot, scope_id, None)["total"]:
                    bots.append(bot)
            except requests.RequestException:
                app.logger.exception("Could not read what %s has stored", bot)
                unreadable.add(bot)
        if bots or scope_id in member_of or chat_rows.in_use(scope_id):
            job = group_data_store.job_for(scope_id)
            chats.append(
                {
                    **_chat_view(scope_id, groups[migrations.platform_of(scope_id)]),
                    "active_job": router.get_job(scope_id),
                    "bots": bots,
                    "job": job.reference if job else None,
                }
            )
    return {"chats": chats, "unreadable": sorted(unreadable)}


@operator.post("/amounts")
def operator_amounts() -> dict:
    return _amounts(_operator_chat())


@operator.post("/delete")
def operator_delete() -> tuple[dict, int]:
    scope_id = _operator_chat()
    busy = OperatorRefused("busy", "this chat has an unfinished deletion or restore")
    if group_data_store.job_for(scope_id) is not None:
        raise busy
    stored = _amounts(scope_id)
    # Without the group list the job cannot tell whether to say goodbye, and would fail.
    if stored["chat"]["in_chat"] is None:
        raise OperatorRefused("group_list", "the messenger does not say which groups the bot is in")
    group_id = scope_id.removeprefix("group:") if scope_id.startswith("group:") else None
    reference = group_data_worker.start_deletion(scope_id, group_id, stored["language"], "operator")
    if reference is None:
        raise busy
    return {"reference": reference, "status": "running"}, 202


@operator.post("/list")
def operator_list() -> dict:
    return {"backups": backup_files.list()}


@operator.post("/preview")
def operator_preview() -> dict:
    return group_data_worker.preview_restore(_operator_reference(), _operator_chat())


@operator.post("/restore")
def operator_restore() -> tuple[dict, int]:
    reference = _operator_reference()
    preview = group_data_worker.start_restore(reference, _operator_chat())
    return {"reference": reference, "status": "running", "preview": preview}, 202


@operator.post("/remove")
def operator_remove() -> dict:
    reference = _operator_reference()
    if group_data_store.get_job(reference) is not None:
        raise OperatorRefused("busy", "this backup has an unfinished deletion or restore")
    backup_files.remove(reference)
    group_data_store.add_event("removed", reference)
    return {"reference": reference, "status": "removed"}


@operator.post("/job")
def operator_job() -> dict:
    """The latest deletion or restore of a backup. A failed goodbye, leaving or message about the
    restore is only a warning: the data is where it should be."""
    reference = _operator_reference()
    job = group_data_store.get_job(reference)
    if job is not None:
        return {
            "reference": reference, "kind": job.kind, "status": "running", "state": job.state,
            "stuck": bool(job.payload.get("stuck")),
        }
    result, early = None, []
    for event in group_data_store.events():
        if event["reference"] != reference:
            continue
        name = event["event"]
        if name in _JOB_RESULTS:
            kind, status = _JOB_RESULTS[name]
            result = {
                "reference": reference, "kind": kind, "status": status, "detail": event["detail"],
                "warnings": early if name == "restored" else [],
            }
            early = []
        elif name == "announce_failed":  # comes before "restored"
            early = [name]
        elif name in ("goodbye_failed", "leave_failed") and result:  # come after "deleted"
            result["warnings"].append(name)
    if result is None:
        raise OperatorRefused("not_found", f"no deletion or restore of {reference} is known", status=404)
    return result


@operator.post("/log")
def operator_log() -> dict:
    return {"events": group_data_store.events()}


app.register_blueprint(operator)


if __name__ == "__main__":
    host = os.getenv("BOT_HOST", "0.0.0.0")
    port = int(os.getenv("BOT_PORT", "5100"))
    send_thread = threading.Thread(target=_run_signal_send_loop, daemon=True)
    send_thread.start()
    group_data_worker.start()
    threading.Thread(target=_learn_group_names_soon, daemon=True).start()
    app.run(host=host, port=port)
