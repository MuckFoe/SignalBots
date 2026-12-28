"""Plan sync: read the sheet, store the shifts, send change and operator notices.

FR1 (reading), FR2 (unreadable rows to the operator, once per distinct set),
FR3 (change notices), FR4 (unreachable plan: keep the last good reading, tell
the operator once), FR13 (notices go to every chat following the name),
FR33 (7 days after the last shift: delete everything, tell the operator).
See plan.md "Reading the plan", "Diff for change notices (FR3)" and
"Festival end (FR33)".
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Dict, List, Literal, Optional, Tuple

import clock
import layout
import plan_parse
from plan_parse import Shift
from sheets import SheetAuthError, SheetError
from texts import t, weekday

logger = logging.getLogger(__name__)

# Keeps a plan reading and a swap write-back from running at the same time.
plan_lock = threading.Lock()

META_FINGERPRINT = "layout_fingerprint"
META_LAYOUT = "layout_map"
META_UNREACHABLE = "plan_unreachable_notified"
META_UNREADABLE = "unreadable_signature"
META_PURGED_FOR = "purged_for"

# FR33: everything is deleted this long after the end of the last shift.
KEEP_AFTER_FESTIVAL = timedelta(days=7)


@dataclass(frozen=True)
class Change:
    plan_name: str
    kind: Literal["added", "removed", "moved"]
    old: Optional[Shift]
    new: Optional[Shift]


class _ReadingFailed(Exception):
    """The layout map could not be found or was rejected (FR4 path)."""


# --- diff --------------------------------------------------------------------

def _key(s: Shift) -> Tuple[str, datetime, datetime]:
    return (s.chore, s.start, s.end)


def _by_name(shifts: List[Shift]) -> Dict[str, Dict[tuple, Shift]]:
    out: Dict[str, Dict[tuple, Shift]] = {}
    for s in shifts:
        for name, _cell in s.names:
            out.setdefault(name, {}).setdefault(_key(s), s)
    return out


def diff(old: List[Shift], new: List[Shift]) -> List[Change]:
    """Per plan name: added, removed and moved (same chore, same date) shifts."""
    old_by, new_by = _by_name(old), _by_name(new)
    changes: List[Change] = []
    for name in sorted(set(old_by) | set(new_by)):
        before, after = old_by.get(name, {}), new_by.get(name, {})
        removed = [before[k] for k in sorted(set(before) - set(after))]
        added = [after[k] for k in sorted(set(after) - set(before))]
        for r in list(removed):
            match = next((a for a in added
                          if a.chore == r.chore and a.start.date() == r.start.date()), None)
            if match is not None:
                removed.remove(r)
                added.remove(match)
                changes.append(Change(name, "moved", r, match))
        changes.extend(Change(name, "removed", r, None) for r in removed)
        changes.extend(Change(name, "added", None, a) for a in added)
    changes.sort(key=lambda c: (c.plan_name, (c.old or c.new).start))
    return changes


# --- texts -------------------------------------------------------------------

def shift_line(s: Shift, language: str) -> str:
    """One shift as texts' shift_line, without partners."""
    start = s.start.astimezone(clock.tz())
    end = s.end.astimezone(clock.tz())
    day = f"{weekday(start.weekday(), language)} {start:%d.%m.}"
    return t("shift_line", language, day=day, start=f"{start:%H:%M}",
             end=f"{end:%H:%M}", chore=s.chore, others="")


def change_text(change: Change, own: bool, language: str) -> str:
    key = f"change_{change.kind}_{'own' if own else 'other'}"
    fields = {"name": change.plan_name}
    if change.kind == "moved":
        fields.update(old=shift_line(change.old, language), new=shift_line(change.new, language))
    else:
        fields["shift"] = shift_line(change.old or change.new, language)
    return t(key, language, **fields)


_ROW_WORD = {"de": "Zeile", "en": "row"}


def _unreadable_lines(unreadable, language: str) -> str:
    word = _ROW_WORD.get(language, _ROW_WORD["de"])
    return "\n".join(f"{u.tab}, {word} {u.row}: {u.reason}" for u in unreadable)


def _unreadable_signature(unreadable) -> str:
    items = sorted((u.tab, u.row, u.reason) for u in unreadable)
    if not items:
        return ""
    return hashlib.sha1(json.dumps(items, ensure_ascii=False).encode("utf-8")).hexdigest()


# --- operator ----------------------------------------------------------------

def _operator_language(storage, operator: str) -> str:
    for chat in storage.list_chats():
        if chat["target"] == operator:
            return chat["language"]
    return "de"


def _tell_operator(storage, operator: Optional[str], key: str, now: datetime, **fields) -> None:
    if not operator:
        logger.warning("No OPERATOR_CHAT set; operator notice %s not sent", key)
        return
    language = _operator_language(storage, operator)
    if key == "op_unreadable_rows":
        fields = {"lines": _unreadable_lines(fields["unreadable"], language)}
    storage.enqueue(operator, t(key, language, **fields), now)


# --- reading -----------------------------------------------------------------

def _layout_for(storage, values, llm) -> dict:
    fp = layout.fingerprint(values)
    if storage.get_meta(META_FINGERPRINT) == fp:
        stored = storage.get_meta(META_LAYOUT)
        if stored:
            try:
                mapping = json.loads(stored)
            except ValueError:
                mapping = None
            if isinstance(mapping, dict) and not layout.validate(mapping, values):
                return mapping
    mapping = layout.detect(values, llm)
    if mapping is None:
        raise _ReadingFailed("the local AI found no layout")
    problems = layout.validate(mapping, values)
    if problems:
        raise _ReadingFailed("layout rejected: " + "; ".join(problems[:5]))
    storage.set_meta(META_FINGERPRINT, fp)
    storage.set_meta(META_LAYOUT, json.dumps(mapping, ensure_ascii=False))
    return mapping


def _failed(storage, operator, now, error: Exception) -> None:
    logger.warning("Plan reading failed: %s", error)
    if storage.get_meta(META_UNREACHABLE) == "1":
        return
    key = "op_google_login" if isinstance(error, SheetAuthError) else "op_plan_unreachable"
    _tell_operator(storage, operator, key, now, error=str(error))
    storage.set_meta(META_UNREACHABLE, "1")


def _notify_changes(storage, changes: List[Change], now: datetime) -> int:
    sent = 0
    for change in changes:
        for chat_id in storage.followers(change.plan_name):
            chat = storage.get_chat(chat_id)
            if chat is None:
                continue
            own = chat["plan_name"] == change.plan_name
            storage.enqueue(chat["target"], change_text(change, own, chat["language"]), now)
            sent += 1
    return sent


def _operator_chat(operator: Optional[str]) -> Optional[str]:
    if operator is None:
        operator = (os.environ.get("OPERATOR_CHAT") or "").strip() or None
    return operator


def _festival_over(festival_end: Optional[datetime], now: datetime) -> bool:
    return festival_end is not None and now >= festival_end + KEEP_AFTER_FESTIVAL


def run_once(storage, sheet, llm, now: datetime, operator: Optional[str] = None) -> None:
    """One plan reading. `operator` defaults to the OPERATOR_CHAT env value."""
    operator = _operator_chat(operator)
    with plan_lock:
        try:
            values = sheet.read_all()
            mapping = _layout_for(storage, values, llm)
            result = plan_parse.parse(values, mapping, clock.tz())
        except (SheetError, _ReadingFailed) as exc:
            _failed(storage, operator, now, exc)
            return
        storage.set_meta(META_UNREACHABLE, "0")

        if result.shifts and _festival_over(max(x.end for x in result.shifts), now):
            # FR33: a finished festival's plan is not stored again.
            logger.info("Plan reading discarded: the festival ended more than 7 days ago")
            return

        signature = _unreadable_signature(result.unreadable)
        if signature != (storage.get_meta(META_UNREADABLE) or ""):
            if result.unreadable:
                _tell_operator(storage, operator, "op_unreadable_rows", now,
                               unreadable=result.unreadable)
            storage.set_meta(META_UNREADABLE, signature)

        old = storage.all_shifts()
        changes = diff(old, result.shifts) if old else []
        storage.replace_shifts(result.shifts)
        _notify_changes(storage, changes, now)


# --- festival end (FR33) -------------------------------------------------------

def purge_if_over(storage, now: datetime, operator: Optional[str] = None) -> bool:
    """Delete everything once 7 days have passed since the last shift ended.

    Only meta `purged_for=<festival end>` stays; the operator gets one notice,
    queued after the purge. The sheet is never touched. True if it purged.
    `operator` defaults to the OPERATOR_CHAT env value.
    """
    operator = _operator_chat(operator)
    with plan_lock:
        end = storage.festival_end()
        if not _festival_over(end, now):
            return False
        language = _operator_language(storage, operator) if operator else "de"
        storage.set_meta(META_PURGED_FOR, end.isoformat())
        storage.purge_all(keep_meta=(META_PURGED_FOR,))
        logger.info("Festival ended %s; all data deleted", end.isoformat())
        if operator:
            local = end.astimezone(clock.tz())
            stamp = f"{weekday(local.weekday(), language)} {local:%d.%m. %H:%M}"
            storage.enqueue(operator, t("op_purged", language, end=stamp), now)
        else:
            logger.warning("No OPERATOR_CHAT set; operator notice op_purged not sent")
        return True
