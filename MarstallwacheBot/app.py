"""MarstallwacheBot: the router contract (Flask) and the three loops.

Endpoints (same contract as the other bots): GET /health, POST /internal/scope,
POST /internal/handle. Direct chats only: a message with group_id gets an empty reply.

Loops (daemon threads, started only by start_loops):
- send loop: oldest pending outbox row -> WhatsApp if the target has "@", else Signal;
  "failed" after MAX_SEND_ATTEMPTS (Reliability NFR; the outbox is in SQLite).
- plan loop: one plan reading at start, then every PLAN_POLL_MINUTES, plus the
  festival-over check (FR33).
- reminder loop: every REMINDER_INTERVAL_SECONDS (Timeliness NFR); also lets swap
  requests run out (reminders.run_once calls swaps.expire).
Each loop's body is a step function so tests can run one step.
"""
from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Mapping, Optional

from dotenv import load_dotenv
from flask import Flask, request

import clock
import dialogue
import plan_sync
import reminders
from config import Config, load_config
from llm import LlmClient
from sheets import GoogleSheetClient
from signal_client import SignalClient
from storage import Storage
from whatsapp_client import WhatsAppClient, is_whatsapp_target

SERVICE_NAME = "marstallwache-bot"
MAX_SEND_ATTEMPTS = 3
REMINDER_INTERVAL_SECONDS = 30
SEND_IDLE_SECONDS = 2
SEND_RETRY_SECONDS = 10

app = Flask(__name__)


@dataclass
class Bot:
    cfg: Config
    storage: Any
    sheet: Any
    intent_llm: Any
    layout_llm: Any
    signal: Any
    whatsapp: Any


_bot: Optional[Bot] = None


def configure(cfg: Config, *, storage, sheet, intent_llm, layout_llm, signal, whatsapp) -> Bot:
    """Set the bot the endpoints use (tests pass fakes here)."""
    global _bot
    clock.configure(cfg.festival_tz)
    _bot = Bot(cfg, storage, sheet, intent_llm, layout_llm, signal, whatsapp)
    return _bot


def build_bot(cfg: Config, env: Optional[Mapping[str, str]] = None) -> Bot:
    """The real bot: storage, Google sheet, two LLM clients and the two senders."""
    env = os.environ if env is None else env
    signal_number = (env.get("SIGNAL_BOT_NUMBER") or "").strip()
    if not signal_number:
        raise RuntimeError("SIGNAL_BOT_NUMBER is required in environment variables.")
    signal_url = (env.get("SIGNAL_API_URL") or "").strip() or "http://localhost:8080"
    whatsapp_url = (env.get("WHATSAPP_API_URL") or "").strip() or "http://whatsapp-api:3000"
    whatsapp_key = (env.get("WHATSAPP_API_KEY") or "").strip()
    return configure(
        cfg,
        storage=Storage(cfg.database_path),
        sheet=GoogleSheetClient(cfg.festival_sheet_id, cfg.google_token_file),
        intent_llm=LlmClient(cfg.llm_base_url, cfg.llm_model, cfg.llm_timeout_seconds,
                             reasoning_effort="none"),
        layout_llm=LlmClient(cfg.llm_base_url, cfg.llm_model, cfg.layout_timeout_seconds,
                             reasoning_effort=cfg.layout_reasoning),
        signal=SignalClient(signal_url, signal_number),
        whatsapp=WhatsAppClient(whatsapp_url, whatsapp_key),
    )


# --- endpoints ---------------------------------------------------------------------

@app.get("/health")
def health() -> tuple[dict, int]:
    return {"status": "ok", "service": SERVICE_NAME}, 200


@app.post("/internal/scope")
def internal_scope() -> tuple[dict, int]:
    body = request.get_json(silent=True) or {}
    scope_id = (body.get("scope_id") or "").strip()
    if not scope_id:
        return {"error": "scope_id required"}, 400
    chat = _bot.storage.get_chat(scope_id)
    return {
        "scope_id": scope_id,
        "has_admins": bool(chat and chat["accepted"]),
        "is_ready": bool(chat and chat["plan_name"]),
        "is_admin": False,
        "language": chat["language"] if chat else None,
    }, 200


@app.post("/internal/handle")
def internal_handle() -> tuple[dict, int]:
    body = request.get_json(silent=True) or {}
    scope_id = (body.get("scope_id") or "").strip()
    sender = (body.get("sender") or "").strip()
    message = body.get("message") or ""
    if not scope_id or not sender:
        return {"error": "scope_id and sender required"}, 400
    if body.get("group_id"):
        return {"status": "processed", "reply": ""}, 200   # direct chats only
    bot = _bot
    try:
        reply = dialogue.handle_message(bot.storage, bot.sheet, bot.intent_llm, scope_id,
                                        message, clock.now(), keyword=bot.cfg.festival_keyword)
    except Exception as exc:
        app.logger.exception("Failed handling festival message: %s", exc)
        reply = ""
    return {"status": "processed", "reply": reply or ""}, 200


# --- loop steps --------------------------------------------------------------------

def send_step(bot: Bot) -> bool:
    """Send the oldest pending outbox row. False if there was none."""
    row = bot.storage.next_outbox()
    if row is None:
        return False
    target, text = row["target"], row["text"]
    try:
        if is_whatsapp_target(target):
            bot.whatsapp.send_message(target, text)
        else:
            bot.signal.send_message(target, text)
    except Exception as exc:
        final = row["attempts"] + 1 >= MAX_SEND_ATTEMPTS
        attempts = bot.storage.mark_outbox_failed(row["id"], final=final)
        app.logger.warning("Sending outbox row %s failed (attempt %s%s): %s", row["id"],
                           attempts, ", giving up" if final else "", exc)
        return True
    bot.storage.mark_outbox_sent(row["id"])
    return True


def plan_step(bot: Bot, now: datetime) -> None:
    """One plan reading, then the festival-over check (FR33)."""
    operator = bot.cfg.operator_chat
    try:
        plan_sync.run_once(bot.storage, bot.sheet, bot.layout_llm, now, operator=operator)
    except Exception as exc:
        app.logger.exception("Plan reading failed: %s", exc)
    try:
        plan_sync.purge_if_over(bot.storage, now, operator=operator)
    except Exception as exc:
        app.logger.exception("Festival-over check failed: %s", exc)


def reminder_step(bot: Bot, now: datetime) -> int:
    return reminders.run_once(bot.storage, now)


def plan_interval_seconds(cfg: Config) -> int:
    return max(1, cfg.plan_poll_minutes) * 60


# --- loops ---------------------------------------------------------------------------

def _send_loop(bot: Bot) -> None:
    while True:
        try:
            pending = bot.storage.next_outbox()
            sent = send_step(bot)
            retry = sent and pending is not None and \
                (bot.storage.outbox_row(pending["id"]) or {}).get("status") == "pending"
        except Exception as exc:
            app.logger.exception("Send loop error: %s", exc)
            sent, retry = False, True
        if retry:
            time.sleep(SEND_RETRY_SECONDS)
        elif not sent:
            time.sleep(SEND_IDLE_SECONDS)


def _plan_loop(bot: Bot) -> None:
    while True:
        plan_step(bot, clock.now())
        time.sleep(plan_interval_seconds(bot.cfg))


def _reminder_loop(bot: Bot) -> None:
    while True:
        try:
            reminder_step(bot, clock.now())
        except Exception as exc:
            app.logger.exception("Reminder loop error: %s", exc)
        time.sleep(REMINDER_INTERVAL_SECONDS)


def start_loops(bot: Bot) -> None:
    for target in (_send_loop, _plan_loop, _reminder_loop):
        threading.Thread(target=target, args=(bot,), daemon=True, name=target.__name__).start()


if __name__ == "__main__":
    load_dotenv()
    bot = build_bot(load_config())
    start_loops(bot)
    host = os.getenv("BOT_HOST", "0.0.0.0")
    port = int(os.getenv("BOT_PORT", "5003"))
    app.run(host=host, port=port)
