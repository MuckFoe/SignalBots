"""The reminder loop: what is due, write to the outbox, mark as sent.

FR13, FR17, FR18, FR20. app.py calls run_once(storage, clock.now()) every 30 s.
A reminder is due for (chat, followed name, shift, rule) when
due <= now < shift start; reminders_sent makes it go out once, also across
restarts and late catch-ups (Reliability NFR). Each round also lets unanswered
swap requests run out (swaps.expire, FR28).
"""
from __future__ import annotations

from datetime import datetime

import schedule
import swaps
import texts
from plan_parse import Shift


def shift_key(shift: Shift) -> str:
    """chore|start|end: a moved shift gets new reminders."""
    return f"{shift.chore}|{shift.start.isoformat()}|{shift.end.isoformat()}"


def shift_line(shift: Shift, plan_name: str, language: str) -> str:
    """One shift for plan_name, with the others on it (texts "shift_line")."""
    others = [n for n, _ in shift.names if n != plan_name]
    if others:
        tail = texts.t("others_with", language, names=", ".join(others))
    else:
        tail = texts.t("others_none", language)
    return texts.t("shift_line", language,
                   day=texts.weekday(shift.start.weekday(), language),
                   start=shift.start.strftime("%H:%M"), end=shift.end.strftime("%H:%M"),
                   chore=shift.chore, others=tail)


def reminder_text(shift: Shift, plan_name: str, chat: dict) -> str:
    language = chat["language"]
    line = shift_line(shift, plan_name, language)
    if plan_name == chat.get("plan_name"):
        return texts.t("reminder_own", language, shift=line)
    return texts.t("reminder_other", language, name=plan_name, shift=line)


def run_once(storage, now: datetime) -> int:
    """Queue every reminder due at `now` that was not sent yet; return how many.

    Also expires swap requests whose earlier shift has begun (FR28).
    """
    swaps.expire(storage, now)
    queued = 0
    for chat in storage.list_chats(accepted_only=True):
        if chat["paused"]:
            continue
        rules = chat["schedule"] if chat["schedule"] is not None else schedule.DEFAULT_RULES
        for plan_name in storage.follows(chat["chat_id"]):
            for shift in storage.shifts_for_name(plan_name):
                if now >= shift.start:
                    continue
                for rule, due in schedule.due_times(rules, shift.start):
                    if due > now:
                        continue
                    if storage.mark_reminder_sent(chat["chat_id"], plan_name,
                                                  shift_key(shift), rule, now):
                        storage.enqueue(chat["target"], reminder_text(shift, plan_name, chat), now)
                        queued += 1
    return queued
