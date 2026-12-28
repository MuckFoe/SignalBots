"""Swaps and hand-overs between helpers (FR25-FR29, FR13, FR14).

``draft`` turns a ``swap`` intent into the exact statement the helper confirms
(FR25), or a numbered choice that ``choose`` continues. ``request`` stores the
pending swap and asks every chat following the other name except the asking
chat (FR26, FR14). ``answer`` takes the first yes or no: a yes writes the swap
back into the sheet under ``plan_sync.plan_lock`` (FR27) or marks it failed
(FR29). ``expire`` drops unanswered requests once the earlier shift begins
(FR28); the reminder loop calls it.
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Dict, List, Literal, Optional

import names
import texts
from plan_parse import Shift, replace_name, split_names
from plan_sync import plan_lock
from sheets import SheetError

logger = logging.getLogger(__name__)

DraftKind = Literal["statement", "choose_own", "choose_person", "choose_other", "refused"]


@dataclass
class DraftResult:
    """What to tell the helper after a swap intent or a numbered choice.

    kind      statement: ``text`` is the exact swap and asks to confirm;
              ``draft`` is ready for ``request``.
              choose_own / choose_person / choose_other: ``text`` lists numbered
              options; keep ``state`` (JSON-safe) and pass it to ``choose``.
              refused: ``text`` says why; nothing was drafted.
    """
    kind: DraftKind
    text: str
    draft: Optional[dict] = None
    state: dict = field(default_factory=dict)


class SwapGone(Exception):
    """A shift of the draft is no longer in the plan reading; nothing was sent."""


# --- formatting ----------------------------------------------------------------

def shift_line(shift: Shift, language: str) -> str:
    """One shift without partners, e.g. 'Sa 14:00–16:00 Tor'."""
    return texts.t("shift_line", language, day=texts.weekday(shift.start.weekday(), language),
                   start=shift.start.strftime("%H:%M"), end=shift.end.strftime("%H:%M"),
                   chore=shift.chore, others="")


def _numbered(items: List[str], language: str) -> str:
    return "\n".join(texts.t("numbered_line", language, n=i, item=item)
                     for i, item in enumerate(items, 1))


# --- draft ---------------------------------------------------------------------

def _language(storage, chat_id: str) -> str:
    chat = storage.get_chat(chat_id)
    return chat["language"] if chat else texts.DEFAULT_LANGUAGE


def _fits(shift: Shift, chore: Optional[str], day: Optional[str], now: datetime) -> bool:
    if shift.start <= now:
        return False
    if day and shift.start.date().isoformat() != day:
        return False
    if chore:
        want, have = names.fold(chore), names.fold(shift.chore)
        if want != have and want not in have:
            return False
    return True


def draft(storage, chat_id: str, intent, now: datetime) -> "DraftResult":
    """Turn a ``swap`` intent into a statement to confirm or a numbered choice (FR25)."""
    state = {
        "chore": intent.chore,
        "day": intent.day.isoformat() if isinstance(intent.day, date) else None,
        "person": intent.person,
        "other_chore": intent.other_chore,
        "other_day": intent.other_day.isoformat() if isinstance(intent.other_day, date) else None,
        "from_shift": None,
        "to_name": None,
        "to_shift": None,
        "step": None,
        "choices": [],
    }
    return _resolve(storage, chat_id, state, now)


def choose(storage, chat_id: str, state: dict, number: int, now: datetime) -> "DraftResult":
    """Continue a numbered choice from ``draft`` with the helper's 1-based ``number``."""
    lang = _language(storage, chat_id)
    choices = state.get("choices") or []
    step = state.get("step")
    if not 1 <= number <= len(choices) or step not in ("choose_own", "choose_person",
                                                       "choose_other"):
        return DraftResult(step or "refused", texts.t("choice_invalid", lang, max=len(choices)),
                           state=state)
    picked = choices[number - 1]
    nxt = dict(state, step=None, choices=[])
    key = {"choose_own": "from_shift", "choose_person": "to_name",
           "choose_other": "to_shift"}[step]
    nxt[key] = picked
    return _resolve(storage, chat_id, nxt, now)


def _resolve(storage, chat_id: str, state: dict, now: datetime) -> DraftResult:
    lang = _language(storage, chat_id)
    chat = storage.get_chat(chat_id)
    own = chat["plan_name"] if chat else None
    if not own:
        return DraftResult("refused", texts.t("swap_no_own_shift", lang))

    if not state["from_shift"]:
        mine = [s for s in storage.shifts_for_name(own)
                if _fits(s, state["chore"], state["day"], now)]
        if not mine:
            return DraftResult("refused", texts.t("swap_no_own_shift", lang))
        if len(mine) > 1:
            st = dict(state, step="choose_own", choices=[s.id for s in mine])
            return DraftResult("choose_own", texts.t(
                "swap_choose_own", lang, lines=_numbered([shift_line(s, lang) for s in mine], lang)),
                state=st)
        state = dict(state, from_shift=mine[0].id)

    if not state["to_name"]:
        others = [n for n in storage.plan_names() if n != own]
        hits = names.match(state["person"] or "", others)
        if not hits:
            return DraftResult("refused", texts.t("person_not_found", lang,
                                                    name=state["person"] or ""))
        if len(hits) > 1:
            st = dict(state, step="choose_person", choices=hits)
            return DraftResult("choose_person", texts.t(
                "follow_candidates", lang, lines=_numbered(hits, lang)), state=st)
        state = dict(state, to_name=hits[0])

    to_name = state["to_name"]
    wants_swap = bool(state["other_chore"] or state["other_day"])
    if wants_swap and not state["to_shift"]:
        fitting = [s for s in storage.shifts_for_name(to_name)
                   if s.id != state["from_shift"]
                   and _fits(s, state["other_chore"], state["other_day"], now)]
        theirs = [s for s in fitting if not _on(s, own)]
        if fitting and not theirs:
            return DraftResult("refused", texts.t("swap_you_already_on", lang, name=to_name))
        if not theirs:
            return DraftResult("refused", texts.t("swap_other_not_found", lang, name=to_name))
        if len(theirs) > 1:
            st = dict(state, step="choose_other", choices=[s.id for s in theirs])
            return DraftResult("choose_other", texts.t(
                "swap_choose_other", lang, name=to_name,
                lines=_numbered([shift_line(s, lang) for s in theirs], lang)), state=st)
        state = dict(state, to_shift=theirs[0].id)

    mine_shift = storage.shift_by_id(state["from_shift"])
    their_shift = storage.shift_by_id(state["to_shift"]) if state["to_shift"] else None
    if mine_shift is None or (state["to_shift"] and their_shift is None):
        return DraftResult("refused", texts.t("swap_no_own_shift", lang))
    if _on(mine_shift, to_name):
        return DraftResult("refused", texts.t("swap_already_on", lang, name=to_name))
    if their_shift is not None and _on(their_shift, own):
        return DraftResult("refused", texts.t("swap_you_already_on", lang, name=to_name))
    result = {"from_name": own, "from_shift": mine_shift.id,
              "to_name": to_name, "to_shift": their_shift.id if their_shift else None}
    if their_shift is None:
        text = texts.t("swap_statement_handover", lang, my_shift=shift_line(mine_shift, lang),
                       other=to_name)
    else:
        text = texts.t("swap_statement", lang, my_shift=shift_line(mine_shift, lang),
                       their_shift=shift_line(their_shift, lang), other=to_name)
    return DraftResult("statement", text, draft=result, state=dict(state, step=None, choices=[]))


# --- request -------------------------------------------------------------------

def _on(shift: Shift, plan_name: str) -> bool:
    """True if plan_name is already on the shift (B1: never put a name twice on one)."""
    wanted = plan_name.strip().casefold()
    return any(n.strip().casefold() == wanted for n, _ in shift.names)


def _cell(shift: Shift, plan_name: str) -> Optional[str]:
    for name, cell in shift.names:
        if name == plan_name:
            return cell
    return None


def _snap(shift: Shift, plan_name: str) -> dict:
    return {"chore": shift.chore, "start": shift.start.isoformat(),
            "end": shift.end.isoformat(), "cell": _cell(shift, plan_name)}


def request(storage, chat_id: str, draft: dict, now: datetime) -> int:
    """Store a pending swap and ask every chat following the other name (FR26, FR14).

    Raises SwapGone (nothing stored or sent) when a shift of the draft no longer
    holds the expected name in the plan reading.
    """
    from_name, to_name = draft["from_name"], draft["to_name"]
    mine = storage.shift_by_id(draft["from_shift"])
    theirs = storage.shift_by_id(draft["to_shift"]) if draft.get("to_shift") else None
    if mine is None or _cell(mine, from_name) is None:
        raise SwapGone(draft["from_shift"])
    if draft.get("to_shift") and (theirs is None or _cell(theirs, to_name) is None):
        raise SwapGone(draft["to_shift"])

    snapshot = {"from": _snap(mine, from_name),
                "to": _snap(theirs, to_name) if theirs else None}
    deadline = min(s.start for s in (mine, theirs) if s is not None)
    swap_id = storage.insert_swap(chat_id, from_name, mine.id, to_name,
                                  theirs.id if theirs else None, snapshot, deadline, now)

    for follower in storage.followers(to_name):
        if follower == chat_id:          # a household asking itself: not its to answer
            continue
        chat = storage.get_chat(follower)
        if chat is None:
            continue
        lang = chat["language"]
        own = chat["plan_name"] == to_name
        fields = {"requester": from_name, "my_shift": shift_line(mine, lang)}
        if theirs is None:
            key = "swap_request_handover_own" if own else "swap_request_handover_other"
        else:
            key = "swap_request_own" if own else "swap_request_other"
            fields["their_shift"] = shift_line(theirs, lang)
        if not own:
            fields["name"] = to_name
        storage.enqueue(chat["target"], texts.t(key, lang, **fields), now)
    return swap_id


# --- answer --------------------------------------------------------------------

AnswerResult = Literal["applied", "declined", "failed", "gone", "refused"]


def _tell(storage, chat_ids: List[str], key: str, now: datetime, **fields) -> None:
    """Send texts[key] once to each chat in chat_ids, in that chat's language."""
    seen = set()
    for chat_id in chat_ids:
        if chat_id in seen:
            continue
        seen.add(chat_id)
        chat = storage.get_chat(chat_id)
        if chat is None:
            continue
        storage.enqueue(chat["target"], texts.t(key, chat["language"], **fields), now)


def _both_sides(storage, swap: dict) -> List[str]:
    """The asking chat plus every chat following either name (FR13)."""
    return ([swap["requester_chat"]] + storage.followers(swap["from_name"])
            + storage.followers(swap["to_name"]))


def _operator_language(storage, operator: str) -> str:
    for chat in storage.list_chats():
        if chat["target"] == operator:
            return chat["language"]
    return texts.DEFAULT_LANGUAGE


def _tell_operator(storage, operator: Optional[str], now: datetime, **fields) -> None:
    if operator is None:
        operator = (os.environ.get("OPERATOR_CHAT") or "").strip() or None
    if not operator:
        logger.warning("No OPERATOR_CHAT set; swap failure notice not sent")
        return
    storage.enqueue(operator, texts.t("op_swap_failed", _operator_language(storage, operator),
                                      **fields), now)


def _write_back(storage, sheet, swap: dict) -> Optional[str]:
    """Check the sheet and the bot's shifts still match, then write the swap.

    Returns None on success, otherwise why it failed (nothing was written then).
    """
    from_name, to_name = swap["from_name"], swap["to_name"]
    sides = [(swap["from_shift"], swap["snapshot"]["from"], from_name, to_name)]
    if swap["to_shift"]:
        sides.append((swap["to_shift"], swap["snapshot"]["to"], to_name, from_name))
    for shift_id, _, old, new in sides:
        shift = storage.shift_by_id(shift_id)
        if shift is None or _cell(shift, old) is None:
            return f"shift {shift_id} of {old} is no longer in the plan reading"
        if _on(shift, new):
            return f"{new} is already on shift {shift_id}"
    try:
        current = sheet.read_cells([snap["cell"] for _, snap, _, _ in sides])
        values: Dict[str, str] = {}
        for _, snap, old, new in sides:
            value = current.get(snap["cell"], "")
            wanted = old.strip().casefold()
            in_cell = [n.strip().casefold() for n in split_names(value)]
            if wanted not in in_cell:
                return f"{snap['cell']} holds '{value}' instead of {old}"
            if new.strip().casefold() in in_cell:
                return f"{snap['cell']} already holds {new}: '{value}'"
            values[snap["cell"]] = replace_name(value, old, new)
        sheet.write_cells(values)
    except SheetError as exc:
        return str(exc)
    storage.rename_assignments([(shift_id, old, new) for shift_id, _, old, new in sides])
    return None


def answer(storage, sheet, chat_id: str, swap_id: int, accept: bool, now: datetime,
           operator: Optional[str] = None) -> AnswerResult:
    """Answer an open swap request from chat_id; the first answer wins (FR27–FR29, FR14).

    Only a chat following the other name may answer, and never the asking chat
    itself ("refused", nothing changes). A request already answered, expired or
    past its deadline is "gone". Everyone concerned is told through the outbox;
    `operator` defaults to the OPERATOR_CHAT env value (FR29 notice).
    """
    swap = storage.get_swap(swap_id)
    if swap is None or swap["status"] != "pending" or now >= swap["deadline"]:
        return "gone"
    if chat_id == swap["requester_chat"] or chat_id not in storage.followers(swap["to_name"]):
        return "refused"
    from_name, to_name = swap["from_name"], swap["to_name"]

    if not accept:
        if not storage.set_swap_status(swap_id, "declined", chat_id):
            return "gone"
        _tell(storage, [swap["requester_chat"]], "swap_declined", now, other=to_name)
        _tell(storage, [chat_id], "swap_declined_ack", now, requester=from_name)
        return "declined"

    with plan_lock:
        swap = storage.get_swap(swap_id)
        if swap["status"] != "pending":
            return "gone"
        error = _write_back(storage, sheet, swap)
        if error is None:
            if not storage.set_swap_status(swap_id, "accepted", chat_id):
                logger.warning("Swap %s was written but is no longer pending", swap_id)
        elif not storage.set_swap_status(swap_id, "failed", chat_id):
            return "gone"

    if error is not None:
        logger.warning("Swap %s failed: %s", swap_id, error)
        _tell(storage, _both_sides(storage, swap), "swap_failed", now, a=from_name, b=to_name)
        _tell_operator(storage, operator, now, a=from_name, b=to_name, error=error)
        return "failed"

    mine = storage.shift_by_id(swap["from_shift"])
    for chat in map(storage.get_chat, dict.fromkeys(_both_sides(storage, swap))):
        if chat is None:
            continue
        lang = chat["language"]
        if swap["to_shift"]:
            theirs = storage.shift_by_id(swap["to_shift"])
            text = texts.t("swap_applied", lang, a=to_name, shift_a=shift_line(mine, lang),
                           b=from_name, shift_b=shift_line(theirs, lang))
        else:
            text = texts.t("swap_applied_handover", lang, a=from_name, b=to_name,
                           shift_b=shift_line(mine, lang))
        storage.enqueue(chat["target"], text, now)
    return "applied"


# --- expiry --------------------------------------------------------------------

def expire(storage, now: datetime) -> int:
    """Drop pending requests whose earlier shift has begun and tell the asker (FR28)."""
    if not plan_lock.acquire(blocking=False):
        return 0                         # a write-back is running; next round catches up
    try:
        gone = storage.expire_swaps(now)
    finally:
        plan_lock.release()
    for swap in gone:
        _tell(storage, [swap["requester_chat"]], "swap_expired", now, other=swap["to_name"])
    return len(gone)
