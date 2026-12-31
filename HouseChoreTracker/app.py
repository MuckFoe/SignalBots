from __future__ import annotations

import os
import queue
import threading
import time
from datetime import datetime, timezone
from typing import Any, Dict, Optional, Union

from dotenv import load_dotenv
from flask import Flask, jsonify, request

import llm_assist
import scope_backup
import scope_guard
from bot_registry import runtime_bot_id
from commands import format_reminder, format_vacation_event, handle_command, is_not_understood_reply, text_for
from signal_client import SignalClient
from storage import BACKUP, Storage
from whatsapp_client import WhatsAppClient, is_whatsapp_target


load_dotenv()

app = Flask(__name__)

SIGNAL_BOT_NUMBER = os.getenv("SIGNAL_BOT_NUMBER", "").strip()
SIGNAL_API_URL = os.getenv("SIGNAL_API_URL", "http://localhost:8080").strip()
WHATSAPP_API_URL = os.getenv("WHATSAPP_API_URL", "http://whatsapp-api:3000").strip()
WHATSAPP_API_KEY = os.getenv("WHATSAPP_API_KEY", "").strip()
DATABASE_PATH = os.getenv("DATABASE_PATH", "chores.db").strip()

if not SIGNAL_BOT_NUMBER:
    raise RuntimeError("SIGNAL_BOT_NUMBER is required in environment variables.")

storage = Storage(DATABASE_PATH)
signal = SignalClient(SIGNAL_API_URL, SIGNAL_BOT_NUMBER)
whatsapp = WhatsAppClient(WHATSAPP_API_URL, WHATSAPP_API_KEY)
outbound_messages: queue.Queue[Dict[str, Any]] = queue.Queue()
# Messages that need the LLM while it is cold: answered from here once the model has loaded.
deferred_messages: queue.Queue[Dict[str, Any]] = queue.Queue()


class ChatDeleted(Exception):
    """The chat was deleted after the message that is being handled."""


class _MessageStorage:
    """The storage for handling one message. Refuses every use once the chat was deleted.

    The LLM can take long: by then the chat may even be in use again, and the
    old message must not change it.
    """

    def __init__(self, scope_id: str) -> None:
        self._scope_id = scope_id
        self._deletions = scope_guard.deletions(scope_id)

    def is_overtaken(self) -> bool:
        return scope_guard.deletions(self._scope_id) != self._deletions

    def __getattr__(self, name: str) -> Any:
        if self.is_overtaken():
            raise ChatDeleted
        return getattr(storage, name)


def _queue_signal_reply(group_id: Optional[str], recipient: str, message: str) -> None:
    target_type = "group" if group_id else "dm"
    outbound_messages.put(
        {
            "target_type": target_type,
            "target": group_id or recipient,
            "message": message,
            "deletions": scope_guard.deletions(f"{target_type}:{group_id or recipient}"),
        }
    )


def _queue_reply(group_id: Optional[str], recipient: str, reply: Union[str, list, dict]) -> None:
    """Sends a handle_command reply ourselves (the router is no longer waiting). Text only."""
    if isinstance(reply, dict):
        reply = reply.get("reply", "")
    for message in [reply] if isinstance(reply, str) else reply:
        if message:
            _queue_signal_reply(group_id, recipient, message)


def _answer_next_deferred() -> None:
    job = deferred_messages.get()
    chat = job["storage"]
    reply: Union[str, list, dict] = ""
    try:
        with llm_assist.cold_start_allowed():
            reply = handle_command(
                chat,  # refuses at once if the chat was deleted while the message waited
                job["message"],
                sender=job["sender"],
                scope_id=job["scope_id"],
                group_id=job["group_id"],
            )
        if isinstance(reply, dict) and reply.get("action") == "delete_group":
            # The router no longer waits for this answer, so it cannot act on it.
            reply = text_for(chat, job["scope_id"], "delete_group_command")
    except ChatDeleted:
        pass
    except Exception as exc:
        app.logger.exception("Failed handling deferred chore command: %s", exc)
        reply = text_for(storage, job["scope_id"], "unexpected_error")
    if chat.is_overtaken():
        app.logger.info("Dropped a deferred message of a deleted chat.")
    else:
        _queue_reply(job["group_id"], job["sender"], reply)
    _sweep_deleted_chats()
    if deferred_messages.empty():
        llm_assist.warming.clear()
    deferred_messages.task_done()


def _run_deferred_loop() -> None:
    while True:
        _answer_next_deferred()


def _send_next() -> None:
    item = outbound_messages.get()
    try:
        scope_id = f"{item['target_type']}:{item['target']}"
        if scope_guard.is_blocked(scope_id) or scope_guard.deletions(scope_id) != item["deletions"]:
            app.logger.info("Dropped a message to a deleted chat.")
            return
        if is_whatsapp_target(item["target"]):
            whatsapp.send_message(item["target"], item["message"])
        elif item["target_type"] == "group":
            signal.send_group_message(item["target"], item["message"])
        else:
            signal.send_message(item["target"], item["message"])
        app.logger.info("Sent Signal reply to %s.", item["target_type"])
    except Exception as exc:
        app.logger.exception("Failed sending Signal reply: %s", exc)
    finally:
        outbound_messages.task_done()


def _run_signal_send_loop() -> None:
    while True:
        _send_next()


def _sweep_deleted_chats() -> None:
    """After work that a deletion may have overtaken: delete what it wrote late."""
    try:
        scope_guard.sweep(storage.backup_delete)
    except Exception as exc:
        app.logger.exception("Failed cleaning up after a deleted chat: %s", exc)


def _send_to_scope(scope_id: str, message: str) -> None:
    """A group scope goes to its group, a direct-chat scope only to that chat."""
    if scope_id.startswith("group:"):
        _queue_signal_reply(scope_id.replace("group:", "", 1), "", message)
    elif scope_id.startswith("dm:"):
        _queue_signal_reply(None, scope_id.replace("dm:", "", 1), message)
    else:
        app.logger.warning("Not sending to unknown scope %s.", scope_id)


def _reminder_pass() -> None:
    try:
        for event in storage.process_vacation_transitions():
            scope_id = event["scope_id"]
            _send_to_scope(scope_id, format_vacation_event(storage, event))
        due_rows = storage.due_reminders()
        for row in due_rows:
            scope_id = row["scope_id"]
            if storage.is_reminders_paused(scope_id):
                continue
            local_now = storage.now_local(scope_id)
            current_minutes = local_now.hour * 60 + local_now.minute
            if storage.is_quiet_time(scope_id, current_minutes):
                continue
            reminder_text = format_reminder(
                storage,
                scope_id,
                row["name"],
                requires_confirmation=row["requires_confirmation"] == 1,
            )
            _send_to_scope(scope_id, reminder_text)
            storage.mark_reminder_sent(row["id"])
        for group_id in storage.list_groups():
            scope_id = f"group:{group_id}"
            if storage.is_reminders_paused(scope_id):
                continue
            if storage.auth_reminder_due(scope_id):
                local_now = storage.now_local(scope_id)
                current_minutes = local_now.hour * 60 + local_now.minute
                if not storage.is_quiet_time(scope_id, current_minutes):
                    _queue_signal_reply(group_id, "", text_for(storage, scope_id, "auth_reminder"))
                    storage.mark_auth_reminder_sent(scope_id)
    except Exception as exc:
        app.logger.exception("Reminder loop error: %s", exc)
    _sweep_deleted_chats()


def _run_reminder_loop() -> None:
    while True:
        _reminder_pass()
        time.sleep(60)


@app.get("/health")
def health() -> tuple[dict, int]:
    return {"status": "ok", "service": "chore-bot"}, 200


@app.post("/internal/scope")
def internal_scope() -> tuple[dict, int]:
    body = request.get_json(silent=True) or {}
    scope_id = body.get("scope_id", "").strip()
    sender = body.get("sender", "").strip()
    if not scope_id:
        return {"error": "scope_id required"}, 400
    return {
        "scope_id": scope_id,
        "has_admins": storage.has_admins(scope_id),
        "is_ready": storage.is_group_ready(scope_id),
        "is_admin": bool(sender) and storage.is_admin(scope_id, sender),
        "language": storage.get_language(scope_id) if storage.has_language(scope_id) else None,
    }, 200


@app.post("/internal/migrate")
def internal_migrate() -> tuple[dict, int]:
    body = request.get_json(silent=True) or {}
    old_scope = body.get("from_scope", "").strip()
    new_scope = body.get("to_scope", "").strip()
    sender = body.get("sender", "").strip()
    new_group_id = body.get("to_group_id")
    if not old_scope or not new_scope or not sender:
        return {"error": "from_scope, to_scope and sender required"}, 400
    if storage.has_admins(new_scope):
        return {"error": "target scope already in use"}, 409
    with scope_guard.reopening(new_scope):
        storage.move_scope(old_scope, new_scope, body.get("from_group_id"), new_group_id)
        if new_group_id:
            storage.register_group(new_group_id)
        storage.add_admin(new_scope, sender)
    return {
        "status": "moved",
        "language": storage.get_language(new_scope),
        "members": storage.migration_members(new_scope),
    }, 200


@app.post("/internal/merge_member")
def internal_merge_member() -> tuple[dict, int]:
    body = request.get_json(silent=True) or {}
    scope_id = body.get("scope_id", "").strip()
    old_sender = body.get("old_sender", "").strip()
    new_sender = body.get("new_sender", "").strip()
    if not scope_id or not old_sender or not new_sender:
        return {"error": "scope_id, old_sender and new_sender required"}, 400
    storage.merge_member(scope_id, old_sender, new_sender)
    return {"status": "merged"}, 200


@app.post("/internal/backup/count")
def internal_backup_count() -> tuple[dict, int]:
    body = request.get_json(silent=True) or {}
    scope_id = (body.get("scope_id") or "").strip()
    if not scope_id:
        return {"error": "scope_id required"}, 400
    language = body.get("language") or storage.get_language(scope_id)
    counts = storage.backup_count(scope_id, body.get("group_id"))
    return {
        "counts": counts,
        "total": scope_backup.total(counts),
        "summary": scope_backup.summarize(BACKUP, counts, language),
        "language": language,
    }, 200


@app.post("/internal/backup/export")
def internal_backup_export() -> tuple[dict, int]:
    body = request.get_json(silent=True) or {}
    scope_id = (body.get("scope_id") or "").strip()
    if not scope_id:
        return {"error": "scope_id required"}, 400
    return storage.backup_export(scope_id, body.get("group_id")), 200


@app.post("/internal/backup/delete")
def internal_backup_delete() -> tuple[dict, int]:
    body = request.get_json(silent=True) or {}
    scope_id = (body.get("scope_id") or "").strip()
    group_id = body.get("group_id")
    if not scope_id:
        return {"error": "scope_id required"}, 400
    try:
        with scope_guard.deleting(scope_id) as already_deleted:
            # A repeated delete must not answer "changed": the router would
            # replace the good backup with an export of the emptied chat.
            if already_deleted or not storage.backup_count(scope_id, group_id):
                digest = None
            else:
                digest = body.get("digest")
            storage.backup_delete(scope_id, group_id, digest)
    except scope_backup.Changed:
        return {"error": "changed"}, 409
    return {"status": "deleted"}, 200


@app.post("/internal/backup/import")
def internal_backup_import() -> tuple[dict, int]:
    body = request.get_json(silent=True) or {}
    from_scope = (body.get("from_scope") or "").strip()
    to_scope = (body.get("to_scope") or "").strip()
    if not from_scope or not to_scope:
        return {"error": "from_scope and to_scope required"}, 400
    now = datetime.now(timezone.utc)
    arguments = (body.get("part"), from_scope, to_scope, body.get("to_group_id"), now)
    try:
        if body.get("dry_run"):
            return storage.backup_import(*arguments, dry_run=True), 200
        with scope_guard.reopening(to_scope):
            return storage.backup_import(*arguments), 200
    except scope_backup.InUse:
        return {"error": "in_use"}, 409
    except scope_backup.Refused as refused:
        return {"error": "refused", "reason": refused.reason}, 422


@app.post("/internal/handle")
def internal_handle() -> tuple[dict, int]:
    body = request.get_json(silent=True) or {}
    scope_id = body.get("scope_id", "").strip()
    sender = body.get("sender", "").strip()
    message = body.get("message", "")
    group_id = body.get("group_id")
    if not scope_id or not sender:
        return {"error": "scope_id and sender required"}, 400

    with scope_guard.reopening(scope_id):
        storage.register_contact(sender)
        if group_id:
            storage.register_group(group_id)
        chat = _MessageStorage(scope_id)
    answer = _handle(chat, scope_id, sender, message, group_id)
    if chat.is_overtaken():  # deleted in the meantime, perhaps in use again
        _sweep_deleted_chats()
        return {"status": "processed", "reply": ""}, 200
    return answer, 200


def _handle(chat: _MessageStorage, scope_id: str, sender: str, message: str, group_id: Optional[str]) -> dict:
    if group_id and storage.has_bot(scope_id):
        if storage.get_bot_id(scope_id) != runtime_bot_id():
            return {"status": "ignored_wrong_bot", "reply": ""}

    try:
        reply = handle_command(
            chat,
            message,
            sender=sender,
            scope_id=scope_id,
            group_id=group_id,
        )
    except llm_assist.ModelCold:
        first = not llm_assist.warming.is_set()
        llm_assist.warming.set()
        deferred_messages.put(
            {"storage": chat, "scope_id": scope_id, "sender": sender, "message": message, "group_id": group_id}
        )
        app.logger.info("LLM cold, deferred a message in %s.", scope_id)
        reply = text_for(storage, scope_id, "llm_warming") if first else ""
    except ChatDeleted:
        reply = ""
    except Exception as exc:
        app.logger.exception("Failed handling chore command: %s", exc)
        reply = text_for(storage, scope_id, "unexpected_error")
    else:
        if is_not_understood_reply(reply):
            app.logger.warning("Not understood in %s: %r", scope_id, message)

    if isinstance(reply, dict):
        return {"status": "processed", **reply}
    return {"status": "processed", "reply": reply}


if __name__ == "__main__":
    host = os.getenv("BOT_HOST", "0.0.0.0")
    port = int(os.getenv("BOT_PORT", "5000"))
    send_thread = threading.Thread(target=_run_signal_send_loop, daemon=True)
    reminder_thread = threading.Thread(target=_run_reminder_loop, daemon=True)
    send_thread.start()
    reminder_thread.start()
    threading.Thread(target=_run_deferred_loop, daemon=True).start()
    app.run(host=host, port=port)
