from __future__ import annotations

import os
import queue
import threading
import time
from datetime import date, datetime, timezone
from typing import Any, Dict, Optional

from dotenv import load_dotenv
from flask import Flask, request

import browser_sites
import operator_alert
from bot_registry import runtime_bot_id
from commands import (
    format_change_message,
    format_trip_over_message,
    format_unreadable_message,
    handle_command,
    text_for,
)
import requirement_check
import scope_backup
import scope_guard
import trip_planner
from poller import Poller, load_custom_hosts
from scrapers import ScraperRegistry
from signal_client import SignalClient
from storage import BACKUP, Storage
from whatsapp_client import WhatsAppClient, is_whatsapp_target


load_dotenv()

app = Flask(__name__)

SIGNAL_BOT_NUMBER = os.getenv("SIGNAL_BOT_NUMBER", "").strip()
SIGNAL_API_URL = os.getenv("SIGNAL_API_URL", "http://localhost:8080").strip()
WHATSAPP_API_URL = os.getenv("WHATSAPP_API_URL", "http://whatsapp-api:3000").strip()
WHATSAPP_API_KEY = os.getenv("WHATSAPP_API_KEY", "").strip()
DATABASE_PATH = os.getenv("DATABASE_PATH", "rentals.db").strip()
POLL_TIMES = os.getenv("POLL_TIMES", "08:00,20:00").strip()
BROWSER_TICK_SECONDS = 300  # the loader looks every 5 min; spec 015's caps decide whether it loads

if not SIGNAL_BOT_NUMBER:
    raise RuntimeError("SIGNAL_BOT_NUMBER is required in environment variables.")

operator_alert.warn_if_unconfigured()

storage = Storage(DATABASE_PATH)
registry = ScraperRegistry()
load_custom_hosts(storage, registry)
poller = Poller(storage, registry)
signal = SignalClient(SIGNAL_API_URL, SIGNAL_BOT_NUMBER)
whatsapp = WhatsAppClient(WHATSAPP_API_URL, WHATSAPP_API_KEY)
outbound_messages: queue.Queue[Dict[str, Any]] = queue.Queue()


def _parse_poll_times(raw: str) -> list[tuple[int, int]]:
    times: list[tuple[int, int]] = []
    for part in raw.split(","):
        part = part.strip()
        if not part or ":" not in part:
            continue
        hour_text, minute_text = part.split(":", 1)
        try:
            hour = int(hour_text)
            minute = int(minute_text)
        except ValueError:
            continue
        if 0 <= hour < 24 and 0 <= minute < 60:
            times.append((hour, minute))
    return times or [(8, 0), (20, 0)]


POLL_SCHEDULE = _parse_poll_times(POLL_TIMES)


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


def _notify_scope(scope_id: str, message: str) -> None:
    if scope_id.startswith("group:"):
        group_id = scope_id.replace("group:", "", 1)
        _queue_signal_reply(group_id, "", message)
        return
    if scope_id.startswith("dm:"):
        number = scope_id.replace("dm:", "", 1)
        _queue_signal_reply(None, number, message)


def _send_next() -> None:
    item = outbound_messages.get()
    try:
        scope_id = f"{item['target_type']}:{item['target']}"
        if scope_guard.is_blocked(scope_id) or scope_guard.deletions(scope_id) != item["deletions"]:
            app.logger.info("Dropped a message to a deleted chat.")
        elif is_whatsapp_target(item["target"]):
            whatsapp.send_message(item["target"], item["message"])
        elif item["target_type"] == "group":
            signal.send_group_message(item["target"], item["message"])
        else:
            signal.send_message(item["target"], item["message"])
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


def _deletion_counts() -> dict[str, int]:
    """Noted when background work starts, for _deleted_since."""
    return {row["scope_id"]: scope_guard.deletions(row["scope_id"]) for row in storage.list_all_active_listings()}


def _deleted_since(before: dict[str, int], scope_id: str) -> bool:
    """Whether the chat was deleted since then, even if it is in use again."""
    now = scope_guard.deletions(scope_id)
    return before.setdefault(scope_id, now) != now


def _poll_slot_key(now: datetime) -> str:
    return now.strftime("%Y-%m-%d %H:%M")


def _should_poll_now(now: datetime) -> bool:
    current = (now.hour, now.minute)
    if current not in POLL_SCHEDULE:
        return False
    last_key = storage.get_poll_state().get("last_scheduled_poll_key", "")
    return last_key != _poll_slot_key(now)


def _run_poll(pass_scheduled: bool = False) -> None:
    now = datetime.now()
    if pass_scheduled and not _should_poll_now(now):
        return
    if pass_scheduled:
        storage.set_poll_state("last_scheduled_poll_key", _poll_slot_key(now))

    before = _deletion_counts()
    try:
        _announce_ended_trips()
        _report(poller.poll_all(), before=before)
    finally:
        _sweep_deleted_chats()


def _report(outcomes, asked_scopes=(), first_read=False, before=None) -> None:
    """Tell each chat what a check found: changes, unreadable sites, requirement results.

    `asked_scopes` asked for this check by hand (browser_sites): they get the result even unchanged.
    `first_read` is only informational: each outcome carries its own first_read flag.
    `before` is _deletion_counts() from the start of the check: a chat deleted since then is told nothing.
    A change since before a restore is told only to a chat that asked (spec 016 FR21).
    """
    before = {} if before is None else before
    outcomes = [outcome for outcome in outcomes if not _deleted_since(before, outcome[0]["scope_id"])]
    for outcome in outcomes:
        row, changed, result = outcome
        if (changed and not getattr(outcome, "before_restore", False)) or row["scope_id"] in asked_scopes:
            _notify_scope(
                row["scope_id"],
                format_change_message(storage, row["scope_id"], row["label"], result, outcome.target,
                                      getattr(outcome, "first_read", False), changed=changed),
            )
        if getattr(outcome, "unreadable", 0):
            _notify_scope(row["scope_id"], format_unreadable_message(storage, row["scope_id"], row, outcome.unreadable))
    # Spec 014 FR15: requirement results that changed with this read.
    try:
        alerts = requirement_check.after_poll(storage, outcomes)
    except Exception:
        app.logger.exception("Requirement check after poll failed")
        alerts = []
    for scope_id, message in alerts:
        if not _deleted_since(before, scope_id):
            _notify_scope(scope_id, message)


def _announce_ended_trips() -> None:
    today = date.today()
    for trip in trip_planner.ended_trips_to_announce(storage, today):
        _notify_scope(trip.scope_id, format_trip_over_message(storage, trip.scope_id, trip))
        trip_planner.mark_ended_notified(storage, trip.scope_id, trip.id, today)


def _browser_round() -> None:
    before: dict[str, int] = {}
    try:
        before = _deletion_counts()

        def report(outcomes, asked_scopes=(), first_read=False) -> None:
            _report(outcomes, asked_scopes, first_read, before)

        browser_sites.tick(storage, poller, browser_sites.now(), report, signal_client=signal)
    except Exception as exc:
        app.logger.exception("Browser read loop error: %s", exc)
    _sweep_deleted_chats()
    try:
        if any(_deleted_since(before, scope_id) for scope_id in list(before)):
            # The answer for a house that no chat tracks any more names no chat, so the sweep
            # misses it if the chat is in use again. Deleting "no chat" clears such leftovers.
            storage.backup_delete("", None, None)
    except Exception as exc:
        app.logger.exception("Failed cleaning up after a deleted chat: %s", exc)


def _run_browser_loop() -> None:
    """Spec 015 on the watcher: read the sites only a browser can read, at their pace."""
    if not browser_sites.enabled():
        app.logger.info("Browser reads off: PAGE_READER_URL or PAGE_READER_TOKEN is not set.")
        return
    while True:
        _browser_round()
        time.sleep(BROWSER_TICK_SECONDS)


def _run_poll_loop() -> None:
    while True:
        try:
            _run_poll(pass_scheduled=True)
        except Exception as exc:
            app.logger.exception("Rental poll loop error: %s", exc)
        time.sleep(60)


@app.get("/health")
def health() -> tuple[dict, int]:
    return {"status": "ok", "service": "rental-bot"}, 200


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
    answer = _handle(scope_id, sender, message, group_id)
    if scope_guard.is_blocked(scope_id):  # deleted in the meantime
        _sweep_deleted_chats()
        return {"status": "processed", "reply": ""}, 200
    return answer, 200


def _handle(scope_id: str, sender: str, message: str, group_id: Optional[str]) -> dict:
    if group_id and storage.has_bot(scope_id):
        if storage.get_bot_id(scope_id) != runtime_bot_id():
            return {"status": "ignored_wrong_bot", "reply": ""}

    try:
        reply = handle_command(
            storage,
            registry,
            poller,
            message,
            sender=sender,
            scope_id=scope_id,
            group_id=group_id,
        )
    except Exception as exc:
        app.logger.exception("Failed handling rental command: %s", exc)
        reply = text_for(storage, scope_id, "unexpected_error")

    if isinstance(reply, dict):
        return {"status": "processed", **reply}
    return {"status": "processed", "reply": reply}


if __name__ == "__main__":
    host = os.getenv("BOT_HOST", "0.0.0.0")
    port = int(os.getenv("BOT_PORT", "5001"))
    send_thread = threading.Thread(target=_run_signal_send_loop, daemon=True)
    poll_thread = threading.Thread(target=_run_poll_loop, daemon=True)
    browser_thread = threading.Thread(target=_run_browser_loop, daemon=True)
    send_thread.start()
    poll_thread.start()
    browser_thread.start()
    app.run(host=host, port=port)
