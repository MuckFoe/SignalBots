"""One incoming message of a direct chat -> the replies (plan.md "dialogue.py").

Order inside ``handle_message``:

1. Chat not accepted: a language command from the router (sets the language,
   greets and asks for the keyword; FR6, FR30), the keyword (accept, ask for
   the plan name; FR5, FR7), anything else gets the kind refusal (FR7).
2. Help and language commands that need no AI ("hilfe", "english",
   "English please"; FR30, FR31) are answered at once, also while joining;
   an open dialogue stays as it is, so the helper can still answer it.
3. Open ``dialogue`` row: its handler in ``DIALOGUE_HANDLERS`` reads the answer
   (yes/no, a number or a name). A handler that returns ``None`` did not get an
   answer: the row is dropped and the text is read as a new request. A handler
   that had to interpret the text already (``confirm_schedule``) leaves the
   intent in ``ctx.intent`` so the local AI is asked only once.
4. Open swap requests to answer (FR27, FR28, FR14): a plain yes/no from a
   chat that follows the asked name (own or a household's) answers the one
   open request; with several, a numbered list comes first
   (``choose_swap_answer``). The notices then go through the outbox.
5. ``_handle_request``: a chat without a plan name is still joining, so the
   text is a name (FR8); everything else is read by ``intents.interpret`` and
   handed to its handler in ``INTENT_HANDLERS``. A kind without a handler gets
   ``unclear`` (FR24).

Reminder schedules (FR15-FR19): a ``confirm_schedule`` row with
``{"rules": [...]}`` waits for yes/no; with ``{"rules": None}`` it waits for a
schedule in the helper's own words (after the FR9 question, or after an answer
the bot could not read). While a schedule is expected, an ``unclear`` reading
asks again with one example (FR16) and changes nothing.

Swaps (FR25, FR26): a ``swap`` intent goes to ``swaps.draft``; numbered
choices wait in ``choose_shift`` (own shift) or ``choose_swap_target`` (the
other person or their shift), the exact statement in ``confirm_swap``, and
"ja" sends it with ``swaps.request``. The request question ends in "(ja/nein)",
so it replaces any dialogue left open in the asked chats: their next yes/no
answers the request.

Leaving (FR32) is confirmed first; "ja" releases the plan name, drops the
follows, schedule, dialogue and the chat's own pending swap requests and marks
the chat not accepted, so nothing more is sent and a new message is asked for
the keyword again.

Later slices add a dialogue kind by writing a handler
``(ctx, payload) -> list[str] | None`` and registering it in
``DIALOGUE_HANDLERS``, and an intent kind by writing a handler
``(ctx, intent) -> list[str]`` and registering it in ``INTENT_HANDLERS``.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, Dict, List, Literal, Optional

import names
import schedule
import swaps
from intents import Intent, interpret, short_command
from texts import t, weekday

DialogueKind = Literal["await_name", "confirm_name", "choose_name", "confirm_follow",
                       "choose_follow", "confirm_schedule", "choose_shift", "choose_swap_target",
                       "confirm_swap", "choose_swap_answer", "confirm_leave"]

DEFAULT_KEYWORD = "Marstallwache"

Reply = List[str]


@dataclass
class Context:
    storage: Any
    sheet: Any
    llm: Any
    chat_id: str
    chat: dict
    text: str
    now: datetime
    command: Optional[Intent]   # short_command(text): yes/no/number and the like
    intent: Optional[Intent] = None   # interpret(text), once a dialogue handler needed it

    @property
    def language(self) -> str:
        return self.chat["language"]

    def t(self, key: str, **fields: Any) -> str:
        return t(key, self.language, **fields)

    def ask(self, kind: str, payload: Any) -> None:
        self.storage.set_dialogue(self.chat_id, kind, payload, self.now)

    def done(self) -> None:
        self.storage.clear_dialogue(self.chat_id)

    def reload(self) -> None:
        self.chat = self.storage.get_chat(self.chat_id)


# --- keyword and router language commands ---------------------------------------

def _normalise_keyword(text: str) -> str:
    """Same normalisation as the router's contains_keyword: lower case, no spaces or hyphens."""
    return re.sub(r"[\s\-]+", "", (text or "").lower())


def contains_keyword(text: str, keyword: str) -> bool:
    wanted = _normalise_keyword(keyword)
    return bool(wanted) and wanted in _normalise_keyword(text)


_LANGUAGE_WORDS = {"en": "en", "english": "en", "englisch": "en",
                   "de": "de", "deutsch": "de", "german": "de"}
_LANGUAGE_COMMAND = re.compile(r"^(?:(?:language|sprache)\s+)?([a-z]+)$")
_PLEASE = {"please", "bitte", "pls"}


def language_command(text: str) -> Optional[str]:
    """'language en', 'sprache deutsch', 'english', 'English please' -> 'en'/'de'; else None."""
    words = [w for w in (text or "").casefold().replace(",", " ").split()
             if w.strip(".!") not in _PLEASE]
    found = _LANGUAGE_COMMAND.match(" ".join(words).strip(".!"))
    if not found:
        return None
    word = found.group(1)
    if word in ("en", "de") and not text.strip().casefold().startswith(("language", "sprache")):
        return None   # a bare "de"/"en" is too short to be sure
    return _LANGUAGE_WORDS.get(word)


def _keyword() -> str:
    return (os.environ.get("FESTIVAL_KEYWORD") or "").strip() or DEFAULT_KEYWORD


# --- entry point -----------------------------------------------------------------

def handle_message(storage, sheet, llm, chat_id: str, text: str, now: datetime,
                   keyword: Optional[str] = None) -> Reply:
    text = text or ""
    if storage.get_chat(chat_id) is None:
        target = chat_id[3:] if chat_id.startswith("dm:") else chat_id
        storage.create_chat(chat_id, target, now)
    ctx = Context(storage, sheet, llm, chat_id, storage.get_chat(chat_id), text, now,
                  short_command(text, now.date()))

    if not ctx.chat["accepted"]:
        return _not_accepted(ctx, keyword or _keyword())

    quick = _help_or_language(ctx)
    if quick is not None:
        return INTENT_HANDLERS[quick.kind](ctx, quick)

    open_dialogue = storage.get_dialogue(chat_id)
    if open_dialogue is not None:
        handler = DIALOGUE_HANDLERS.get(open_dialogue["kind"])
        reply = handler(ctx, open_dialogue["payload"]) if handler else None
        if reply is not None:
            return reply
        ctx.done()

    if ctx.command is not None and ctx.command.kind in ("yes", "no"):
        reply = _answer_open_requests(ctx, ctx.command.kind == "yes")
        if reply is not None:
            return reply

    return _handle_request(ctx)


def _not_accepted(ctx: Context, keyword: str) -> Reply:
    language = language_command(ctx.text)
    if language is not None:
        ctx.storage.set_language(ctx.chat_id, language)
        ctx.reload()
        return [ctx.t("greeting")]
    if contains_keyword(ctx.text, keyword):
        ctx.storage.accept_chat(ctx.chat_id)
        ctx.ask("await_name", {})
        return [ctx.t("accepted")]
    return [ctx.t("keyword_wrong")]


def _help_or_language(ctx: Context) -> Optional[Intent]:
    """A help or language command that needs no AI, else None."""
    if ctx.command is not None and ctx.command.kind in ("help", "language"):
        return ctx.command
    language = language_command(ctx.text)
    return Intent(kind="language", language=language) if language else None


def _handle_request(ctx: Context) -> Reply:
    if ctx.chat["plan_name"] is None:
        return _name_given(ctx)
    intent = ctx.intent or _interpret(ctx)
    handler = INTENT_HANDLERS.get(intent.kind)
    if handler is None:
        return [ctx.t("unclear")]
    return handler(ctx, intent)


def _interpret(ctx: Context) -> Intent:
    return interpret(ctx.text, ctx.now.date(), ctx.storage.festival_days(), ctx.llm)


# --- shift lines -------------------------------------------------------------------

def _line_fields(shift, plan_name: str, language: str) -> dict:
    others = [n for n, _cell in shift.names if n != plan_name]
    return {"day": weekday(shift.start.weekday(), language),
            "start": shift.start.strftime("%H:%M"), "end": shift.end.strftime("%H:%M"),
            "chore": shift.chore,
            "others": (t("others_with", language, names=", ".join(others)) if others
                       else t("others_none", language))}


def shift_line(shift, plan_name: str, language: str) -> str:
    """'Sa 14:00–16:00 Tor, mit Clara' for plan_name's shift (others on it named)."""
    return t("shift_line", language, **_line_fields(shift, plan_name, language))


def shift_line_other(shift, plan_name: str, language: str) -> str:
    """'Ben: Sa 14:00–16:00 Tor, mit Clara' for a followed name's shift."""
    return t("shift_line_other", language, name=plan_name,
             **_line_fields(shift, plan_name, language))


def _numbered(items: List[str], language: str) -> str:
    return "\n".join(t("numbered_line", language, n=i, item=item)
                     for i, item in enumerate(items, start=1))


# --- joining: name flow (FR8-FR10) ----------------------------------------------------

def _name_given(ctx: Context, keep_if_unknown: bool = True) -> Optional[Reply]:
    """Match the text against the plan names and ask accordingly.

    No match: say so (and keep waiting for a name) or, with keep_if_unknown
    False, return None so the caller drops its dialogue.
    """
    found = names.match(ctx.text, ctx.storage.plan_names())
    if not found:
        if not keep_if_unknown:
            return None
        ctx.ask("await_name", {})
        return [ctx.t("name_not_found", name=ctx.text.strip())]
    if len(found) == 1:
        ctx.ask("confirm_name", {"name": found[0]})
        return [ctx.t("confirm_name", name=found[0])]
    ctx.ask("choose_name", {"names": found})
    return [ctx.t("name_candidates", lines=_numbered(found, ctx.language))]


def _claim(ctx: Context, plan_name: str) -> Reply:
    if not ctx.storage.claim_name(ctx.chat_id, plan_name):
        ctx.ask("confirm_follow", {"name": plan_name})
        return [ctx.t("name_taken", name=plan_name)]
    ctx.done()
    shifts = ctx.storage.shifts_for_name(plan_name)
    lines = ("\n".join(shift_line(s, plan_name, ctx.language) for s in shifts) if shifts
             else ctx.t("no_shifts"))
    ctx.ask("confirm_schedule", {"rules": None})   # FR9: the claim text asks when to remind
    return [ctx.t("claimed", name=plan_name, shifts=lines)]


def _on_await_name(ctx: Context, payload: dict) -> Optional[Reply]:
    return _name_given(ctx)


def _on_confirm_name(ctx: Context, payload: dict) -> Optional[Reply]:
    kind = ctx.command.kind if ctx.command else None
    if kind == "yes":
        return _claim(ctx, payload["name"])
    if kind == "no":
        ctx.ask("await_name", {})
        return [ctx.t("ask_name_again")]
    return _name_given(ctx, keep_if_unknown=False)


def _on_choose_name(ctx: Context, payload: dict) -> Optional[Reply]:
    choices = payload["names"]
    kind = ctx.command.kind if ctx.command else None
    if kind == "number":
        if 1 <= ctx.command.number <= len(choices):
            return _claim(ctx, choices[ctx.command.number - 1])
        return [ctx.t("choice_invalid", max=len(choices))]
    if kind == "no":
        ctx.ask("await_name", {})
        return [ctx.t("ask_name_again")]
    return _name_given(ctx, keep_if_unknown=False)


def _follow(ctx: Context, plan_name: str) -> Reply:
    ctx.storage.add_follow(ctx.chat_id, plan_name)
    ctx.done()
    return [ctx.t("follow_done", name=plan_name)]


def _on_confirm_follow(ctx: Context, payload: dict) -> Optional[Reply]:
    kind = ctx.command.kind if ctx.command else None
    if kind == "yes":
        return _follow(ctx, payload["name"])
    if kind == "no":
        ctx.done()
        return [ctx.t("cancelled")]
    return None


def _on_choose_follow(ctx: Context, payload: dict) -> Optional[Reply]:
    choices = payload["names"]
    kind = ctx.command.kind if ctx.command else None
    if kind == "number":
        if 1 <= ctx.command.number <= len(choices):
            return _follow(ctx, choices[ctx.command.number - 1])
        return [ctx.t("choice_invalid", max=len(choices))]
    if kind == "no":
        ctx.done()
        return [ctx.t("cancelled")]
    return None


# --- households: follow / unfollow (FR11, FR12) ----------------------------------------

def _intent_follow(ctx: Context, intent: Intent) -> Reply:
    found = names.match(intent.person or "", ctx.storage.plan_names())
    if not found:
        return [ctx.t("person_not_found", name=intent.person)]
    if len(found) == 1:
        ctx.ask("confirm_follow", {"name": found[0]})
        return [ctx.t("confirm_follow", name=found[0])]
    ctx.ask("choose_follow", {"names": found})
    return [ctx.t("follow_candidates", lines=_numbered(found, ctx.language))]


def _intent_unfollow(ctx: Context, intent: Intent) -> Reply:
    own = ctx.chat["plan_name"]
    followed = ctx.storage.follows(ctx.chat_id)
    found = names.match(intent.person or "", sorted(set(followed) | {own}))
    if own in found:
        return [ctx.t("unfollow_own", name=own)]
    if len(found) != 1:
        if found:   # several followed names fit: ask instead of guessing
            return [ctx.t("unclear")]
        return [ctx.t("not_following", name=intent.person)]
    ctx.storage.remove_follow(ctx.chat_id, found[0])
    return [ctx.t("unfollow_done", name=found[0])]


# --- reminder schedules, pause, resume (FR15, FR16, FR19, FR20) -------------------------

def _ask_schedule_confirm(ctx: Context, rules: List[dict]) -> Reply:
    ctx.ask("confirm_schedule", {"rules": rules})
    return [ctx.t("schedule_confirm", schedule=schedule.describe(rules, ctx.language))]


def _intent_set_schedule(ctx: Context, intent: Intent) -> Reply:
    return _ask_schedule_confirm(ctx, [dict(r) for r in intent.schedule])


_OK_WORDS = {"ok", "okay", "oki", "passt", "gut"}


def _on_confirm_schedule(ctx: Context, payload: dict) -> Optional[Reply]:
    rules = payload.get("rules")
    kind = ctx.command.kind if ctx.command else None
    if kind is None and ctx.text.strip(" .!").casefold() in _OK_WORDS:
        kind = "yes"
    if not rules and kind in ("yes", "no"):
        return _keep_schedule(ctx)
    if rules and kind == "yes":
        ctx.storage.set_schedule(ctx.chat_id, rules)   # replaces any old schedule (FR19)
        ctx.done()
        return [ctx.t("schedule_stored", schedule=schedule.describe(rules, ctx.language))]
    if rules and kind == "no":
        ctx.done()
        return [ctx.t("cancelled")]
    intent = _interpret(ctx)
    if not rules and intent.kind in ("yes", "no"):
        return _keep_schedule(ctx)
    if intent.kind == "set_schedule":
        return _intent_set_schedule(ctx, intent)
    if intent.kind == "unclear":
        ctx.ask("confirm_schedule", {"rules": None})
        return [ctx.t("schedule_unclear")]
    ctx.intent = intent   # some other request: drop the dialogue, no second AI call
    return None


def _keep_schedule(ctx: Context) -> Reply:
    """A yes/no where a schedule in own words was asked for: nothing changes.

    After the claim question ("if you don't say, 60 minutes before") a plain
    "ja", "ok" or "nein" keeps the default; a chat that already has its own
    schedule keeps that one.
    """
    ctx.done()
    if ctx.chat["schedule"] is None:
        return [ctx.t("schedule_default_kept")]
    return [ctx.t("cancelled")]


def _intent_pause(ctx: Context, intent: Intent) -> Reply:
    ctx.storage.set_paused(ctx.chat_id, True)
    return [ctx.t("pause_done")]


def _intent_resume(ctx: Context, intent: Intent) -> Reply:
    ctx.storage.set_paused(ctx.chat_id, False)
    return [ctx.t("resume_done")]


# --- questions: today, a day, all, partners, unclear (FR21-FR24) -------------------------

def _shift_lines(ctx: Context, shifts) -> List[str]:
    """Lines for every followed name on ``shifts`` (already in time order), own name first."""
    own = ctx.chat["plan_name"]
    followed = [own] + [n for n in ctx.storage.follows(ctx.chat_id) if n != own]
    lines = []
    for shift in shifts:
        on_shift = {n for n, _cell in shift.names}
        lines.extend((shift_line if name == own else shift_line_other)(shift, name, ctx.language)
                     for name in followed if name in on_shift)
    return lines


def _intent_today(ctx: Context, intent: Intent) -> Reply:
    lines = _shift_lines(ctx, ctx.storage.shifts_on(ctx.now.date()))
    if not lines:
        return [ctx.t("no_shifts_today")]
    return [ctx.t("list_today", lines="\n".join(lines))]


def _intent_day(ctx: Context, intent: Intent) -> Reply:
    day = intent.day or ctx.now.date()
    day_name = weekday(day.weekday(), ctx.language, long=True)
    lines = _shift_lines(ctx, ctx.storage.shifts_on(day))
    if not lines:   # also a day outside the festival ("morgen" before it starts)
        return [ctx.t("no_shifts_day", day=day_name)]
    return [ctx.t("list_day", day=day_name, lines="\n".join(lines))]


def _intent_all(ctx: Context, intent: Intent) -> Reply:
    lines = _shift_lines(ctx, ctx.storage.all_shifts())
    if not lines:
        return [ctx.t("no_shifts")]
    return [ctx.t("list_all", lines="\n".join(lines))]


def _intent_partners(ctx: Context, intent: Intent) -> Reply:
    """The own shift matching chore/day; else the next upcoming one (FR22). Always names the day."""
    own = ctx.chat["plan_name"]
    shifts = ctx.storage.shifts_for_name(own)
    wanted = (intent.chore or "").casefold().strip()
    if wanted:
        shifts = [s for s in shifts if wanted in s.chore.casefold()]
    upcoming = [s for s in shifts if s.end > ctx.now]
    on_day = [s for s in shifts if intent.day and s.start.date() == intent.day]
    chosen = (on_day or upcoming or [None])[0]
    if chosen is None:
        return [" ".join(ctx.t("partners_not_found", chore=intent.chore or "").split())]
    fields = {"day": weekday(chosen.start.weekday(), ctx.language, long=True),
              "chore": chosen.chore, "start": chosen.start.strftime("%H:%M"),
              "end": chosen.end.strftime("%H:%M")}
    others = [n for n, _cell in chosen.names if n != own]
    if not others:
        return [ctx.t("partners_alone", **fields)]
    return [ctx.t("partners", names=", ".join(others), **fields)]


def _intent_unclear(ctx: Context, intent: Intent) -> Reply:
    return [ctx.t("unclear")]   # ask back, change nothing (FR24)


# --- help, language, leave (FR30-FR32) ------------------------------------------------

def _intent_help(ctx: Context, intent: Intent) -> Reply:
    return [ctx.t("help")]


def _intent_language(ctx: Context, intent: Intent) -> Reply:
    if intent.language not in ("de", "en"):
        return [ctx.t("unclear")]
    ctx.storage.set_language(ctx.chat_id, intent.language)
    ctx.reload()
    return [ctx.t("language_switched")]


def _intent_leave(ctx: Context, intent: Intent) -> Reply:
    own = ctx.chat["plan_name"]
    ctx.ask("confirm_leave", {"name": own})
    return [ctx.t("confirm_leave", name=own)]


def _on_confirm_leave(ctx: Context, payload: dict) -> Optional[Reply]:
    kind = ctx.command.kind if ctx.command else None
    if kind == "no":
        ctx.done()
        return [ctx.t("cancelled")]
    if kind != "yes":
        return None
    storage, chat_id = ctx.storage, ctx.chat_id
    storage.release_name(chat_id)   # another chat can claim the name now
    for name in storage.follows(chat_id):
        storage.remove_follow(chat_id, name)
    storage.set_schedule(chat_id, None)
    storage.clear_dialogue(chat_id)
    for swap in storage.pending_swaps_by(chat_id):   # its requests must not linger
        storage.set_swap_status(swap["id"], "expired")
    # Storage has no public "un-accept"; this is the same column accept_chat sets.
    storage.unaccept_chat(chat_id)
    return [ctx.t("leave_done")]


# --- swaps (FR25-FR28, FR14) -----------------------------------------------------------

_DRAFT_DIALOGUE = {"choose_own": "choose_shift", "choose_person": "choose_swap_target",
                   "choose_other": "choose_swap_target"}


def _show_draft(ctx: Context, result) -> Reply:
    """Open the dialogue that fits a swaps.DraftResult and pass its text on."""
    if result.kind == "statement":
        ctx.ask("confirm_swap", {"draft": result.draft})
    elif result.kind in _DRAFT_DIALOGUE:
        ctx.ask(_DRAFT_DIALOGUE[result.kind], {"state": result.state})
    else:   # refused: nothing drafted
        ctx.done()
    return [result.text]


def _intent_swap(ctx: Context, intent: Intent) -> Reply:
    return _show_draft(ctx, swaps.draft(ctx.storage, ctx.chat_id, intent, ctx.now))


def _on_choose_swap(ctx: Context, payload: dict) -> Optional[Reply]:
    kind = ctx.command.kind if ctx.command else None
    if kind == "number":
        return _show_draft(ctx, swaps.choose(ctx.storage, ctx.chat_id, payload["state"],
                                             ctx.command.number, ctx.now))
    if kind == "no":
        ctx.done()
        return [ctx.t("cancelled")]
    return None


def _on_confirm_swap(ctx: Context, payload: dict) -> Optional[Reply]:
    kind = ctx.command.kind if ctx.command else None
    if kind == "no":
        ctx.done()
        return [ctx.t("cancelled")]
    if kind != "yes":
        return None
    draft = payload["draft"]
    ctx.done()
    try:
        swaps.request(ctx.storage, ctx.chat_id, draft, ctx.now)
    except swaps.SwapGone:
        return [ctx.t("swap_failed", a=draft["from_name"], b=draft["to_name"])]
    # The asked chats' next yes/no answers this request, not an older question.
    for follower in ctx.storage.followers(draft["to_name"]):
        if follower != ctx.chat_id:
            ctx.storage.clear_dialogue(follower)
    return [ctx.t("swap_sent", other=draft["to_name"])]


def _open_requests(ctx: Context) -> List[dict]:
    """Pending swaps this chat may answer: to any name it follows, not its own asks."""
    found = {}
    for name in ctx.storage.follows(ctx.chat_id):
        for swap in ctx.storage.pending_swaps_for(name):
            if swap["requester_chat"] != ctx.chat_id and swap["deadline"] > ctx.now:
                found[swap["id"]] = swap
    return [found[i] for i in sorted(found)]


def _snapshot_line(snap: dict, language: str) -> str:
    start, end = datetime.fromisoformat(snap["start"]), datetime.fromisoformat(snap["end"])
    return t("shift_line", language, day=weekday(start.weekday(), language),
             start=start.strftime("%H:%M"), end=end.strftime("%H:%M"),
             chore=snap["chore"], others="").rstrip(" ,")


def _request_line(swap: dict, language: str) -> str:
    """'Ben → Clara: Sa 14:00–16:00 Tor' (and the counter-shift for a swap)."""
    line = f"{swap['from_name']} → {swap['to_name']}: " \
           f"{_snapshot_line(swap['snapshot']['from'], language)}"
    if swap["snapshot"].get("to"):
        line += f" ⇄ {_snapshot_line(swap['snapshot']['to'], language)}"
    return line


def _answer(ctx: Context, swap_id: int, accept: bool) -> Reply:
    result = swaps.answer(ctx.storage, ctx.sheet, ctx.chat_id, swap_id, accept, ctx.now)
    if result == "gone":
        return [ctx.t("swap_gone")]
    if result == "refused":
        return [ctx.t("swap_refused")]
    return []   # applied / declined / failed: everyone is told through the outbox


def _answer_open_requests(ctx: Context, accept: bool) -> Optional[Reply]:
    """A yes/no with no dialogue open: answer the open request(s), or None if none."""
    open_requests = _open_requests(ctx)
    if not open_requests:
        return None
    if len(open_requests) == 1:
        return _answer(ctx, open_requests[0]["id"], accept)
    ctx.ask("choose_swap_answer", {"swaps": [s["id"] for s in open_requests],
                                   "accept": accept})
    lines = _numbered([_request_line(s, ctx.language) for s in open_requests], ctx.language)
    return [ctx.t("swap_open_list", lines=lines)]


def _on_choose_swap_answer(ctx: Context, payload: dict) -> Optional[Reply]:
    choices = payload["swaps"]
    kind = ctx.command.kind if ctx.command else None
    if kind == "number":
        if 1 <= ctx.command.number <= len(choices):
            ctx.done()
            return _answer(ctx, choices[ctx.command.number - 1], payload["accept"])
        return [ctx.t("choice_invalid", max=len(choices))]
    if kind == "no":
        ctx.done()
        return [ctx.t("cancelled")]
    return None


DialogueHandler = Callable[[Context, Any], Optional[Reply]]

DIALOGUE_HANDLERS: Dict[str, DialogueHandler] = {
    "await_name": _on_await_name,
    "confirm_name": _on_confirm_name,
    "choose_name": _on_choose_name,
    "confirm_follow": _on_confirm_follow,
    "choose_follow": _on_choose_follow,
    "confirm_schedule": _on_confirm_schedule,
    "choose_shift": _on_choose_swap,
    "choose_swap_target": _on_choose_swap,
    "confirm_swap": _on_confirm_swap,
    "choose_swap_answer": _on_choose_swap_answer,
    "confirm_leave": _on_confirm_leave,
}

IntentHandler = Callable[[Context, Intent], Reply]

INTENT_HANDLERS: Dict[str, IntentHandler] = {
    "follow": _intent_follow,
    "unfollow": _intent_unfollow,
    "set_schedule": _intent_set_schedule,
    "pause": _intent_pause,
    "resume": _intent_resume,
    "today": _intent_today,
    "day": _intent_day,
    "all": _intent_all,
    "partners": _intent_partners,
    "swap": _intent_swap,
    "unclear": _intent_unclear,
    "help": _intent_help,
    "language": _intent_language,
    "leave": _intent_leave,
}
