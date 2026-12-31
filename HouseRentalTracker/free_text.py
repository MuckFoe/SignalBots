"""Free-text intent classifier for the rental bot (spec 012, FR3/FR5/FR6/FR16).

Explicit forms are matched without the LLM; everything else costs one local-LLM
call whose JSON answer is validated. Invalid, unsure or LLM-off means "chatter",
so the bot stays silent. Other specs add kinds by extending KINDS (one call).
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, replace

import llm_extract

logger = logging.getLogger(__name__)

DELETE_GROUP = "delete_group"

# kind -> description shown to the model. Spec 013 adds its trip kinds here.
KINDS: dict[str, str] = {
    "chatter": "not about a tracked rental listing, or unclear",
    "question": "asks something about a tracked listing; with one listing in the chat, \"there\", \"dort\", \"da\" or \"the house\" mean that one",
    "add_note": "a member records a fact about one of the chat's tracked listings (a remark about some other house, e.g. a relative's or last year's, and a mere opinion like \"is ugly\" are chatter; with one listing in the chat a fact naming no house is about that one)",
    "change_note": "a member corrects an earlier note about a listing",
    "remove_note": "a member removes an earlier note about a listing (never the listing itself)",
    "remove_listing": "asks to stop tracking one of the chat's listings, e.g. \"throw out the chalet\", \"das Haus am See brauchen wir nicht mehr\" (listing_ref)",
    "show_file": "asks what is known about one named listing (asking what is tracked overall is command overview)",
    # a message that means one of the bot's plain commands but is not worded as one
    # spec 013 FR10: a link in the message means a new listing to track (the link is read from the text, not the model)
    "add_listing": "asks the bot to track a new listing whose link is in the message (trips = the trips it is for, if named; start, end and guests = the stay the message gives, if any)",
    "command": "wants one of the bot's commands: set command to overview (list of listings/trips), stats (own stats), check (look for changes now; also a question whether prices or availability changed, e.g. \"any news on the prices?\", \"hat sich bei den Preisen was getan?\", \"gibt's was Neues beim Chalet?\"), websites (supported sites), history (price history of listing_ref) or help",
    # spec 013: trips (a trip is a named holiday with dates, guests and a start address)
    "trip_new": "creates a trip (trip = its name; optional start/end dates, guests, address)",
    "trip_change": "changes a trip (trip = existing name; any of new_name, start+end, guests, address); \"we're 8 now\" changes guests, and with one trip in the chat a change naming no trip is about that one",
    "trip_delete": "deletes a trip (trip = existing name)",
    "trip_show": "asks which trips exist (trip null) or for the listings of one trip (trip = name)",
    "trip_assign": "puts a listing into one or more trips (listing_ref, trips)",
    "trip_unassign": "takes a listing out of a trip (listing_ref, trip)",
    "trip_move": "moves a listing from one trip to another (listing_ref, trip = the trip it leaves or null, trips = [the trip it joins])",
    "trip_answer": "answers the bot's question which trip a new listing is for (trips, or no_trip true)",
    # spec 014: trip settings and requirements (requirement and condition copied as written)
    "trip_settings": "asks for the settings of one trip: guests, dates, address, requirements (trip)",
    "trip_require": "adds or replaces a requirement of a trip, e.g. needs a sauna, at least 5 bedrooms (trip, requirement, condition)",
    "trip_unrequire": "removes a requirement from a trip (trip, requirement)",
    "trip_check": "asks to check a trip's houses against its requirements (trip), or why one house does (not) meet one requirement (trip, listing_ref, requirement)",
    # spec 016 FR4: only passed on to the router, which asks for confirmation
    DELETE_GROUP: "asks the bot itself to go for good and delete everything it has stored for this whole chat, e.g. \"we don't need you any more, delete everything\", \"wir brauchen dich nicht mehr, lösch alles\" (never for one listing, note or trip: those are remove_listing, remove_note and trip_delete)",
}

# Read-only commands the model may pick (spec 012 FR17). Nothing that changes data.
COMMANDS = ("overview", "stats", "check", "websites", "history", "help")

TRIP_KINDS = frozenset(k for k in KINDS if k.startswith("trip_"))


@dataclass(frozen=True)
class Intent:
    kind: str
    listing_ref: str | None = None
    note: str | None = None
    # spec 013 trip fields (all optional; dates are ISO yyyy-mm-dd as the model wrote them)
    trip: str | None = None
    trips: tuple[str, ...] = ()
    new_name: str | None = None
    start: str | None = None
    end: str | None = None
    guests: int | None = None
    address: str | None = None
    no_trip: bool = False
    skip_months: tuple[int, ...] = ()  # months 1-12 an open window leaves out
    command: str | None = None
    url: str | None = None  # add_listing: the link as the member wrote it
    # spec 014 requirement fields, copied as written (requirement_parse reads the condition)
    requirement: str | None = None
    condition: str | None = None
    explicit: bool = False  # matched by a fixed pattern, not interpreted by the model


@dataclass(frozen=True)
class Context:
    """What the prompt may name: the chat's real trips and listing refs (spec 013)."""
    trip_names: tuple[str, ...] = ()
    listing_refs: tuple[str, ...] = ()
    question_open: bool = False
    previous_plan: str | None = None  # a plan the bot proposed and the member now corrects


CHATTER = Intent("chatter")

_REF = r"(?:haus|house|#)\s*\d+|#\d+"
_ADD = re.compile(rf"^\s*(?:notiz|note)\s+(?:f(?:ü|ue)r\s+|for\s+)?(?P<ref>{_REF})\s*:\s*(?P<note>.+?)\s*$", re.I | re.S)
_REMOVE = re.compile(
    rf"^\s*(?:remove|delete)\s+the\s+(?P<note>.+?)\s+note\s+(?:for|on|from)\s+(?P<ref>{_REF})\s*[.!]?\s*$", re.I
)
_REMOVE_DE = re.compile(
    rf"^\s*(?:l(?:ö|oe)sch\w*|entfern\w*)\s+(?:die\s+|den\s+)?(?:notiz\s+)?(?P<note>.+?)\s+(?:notiz\s+)?(?:f(?:ü|ue)r|zu|von)\s+(?P<ref>{_REF})\s*[.!]?\s*$",
    re.I,
)
_SHOW = re.compile(
    rf"^\s*(?:was\s+wei(?:ß|ss)t\s+du\s+(?:ü|ue)ber|what\s+do\s+you\s+know\s+about)\s+(?P<ref>{_REF})\s*[?.!]?\s*$", re.I
)


def _explicit(message: str) -> Intent | None:
    m = _ADD.match(message)
    if m:
        return Intent("add_note", m.group("ref").strip(), m.group("note").strip(), explicit=True)
    m = _REMOVE.match(message) or _REMOVE_DE.match(message)
    if m:
        return Intent("remove_note", m.group("ref").strip(), m.group("note").strip(), explicit=True)
    m = _SHOW.match(message)
    if m:
        return Intent("show_file", m.group("ref").strip(), explicit=True)
    return None


def _messages(message: str, chat_lang: str, context: Context | None = None) -> list[dict]:
    kinds = "\n".join(f"- {k}: {d}" for k, d in KINDS.items())
    system = (
        "You sort chat messages of a group that tracks holiday rental listings. "
        "Answer with JSON only: {\"actions\": [{\"kind\": ..., \"listing_ref\": string or null, \"note\": string or null, "
        "\"command\": string or null}, ...]}. One entry per request in the message, in the order the message makes them; "
        "a message may hold any number of requests. listing_ref is the listing the message names (e.g. \"Haus 3\", "
        "also a misspelt name), note the remark text for note kinds. "
        "If the message is not clearly about a listing or the bot, answer {\"actions\": [{\"kind\": \"chatter\"}]}.\nKinds:\n" + kinds
    )
    if context is not None:
        system += (
            "\nTrip kinds and add_listing may add: \"trip\" (one trip name), \"trips\" (list of trip names), \"new_name\", "
            "\"start\" and \"end\" (yyyy-mm-dd; for a vague period like \"sometime in 2027\" the first and last day of it, plus \"skip_months\": the month numbers 1-12 the member rules out, e.g. [5,6,7] for \"not May, June, July\"), \"guests\" (number), \"address\", \"no_trip\" (true), "
            "\"requirement\" (the requirement's name as the member wrote it, e.g. \"Sauna\", \"bedrooms\"), "
            "\"condition\" (the rest of the requirement as written, e.g. \"at least 5\"; null for a plain yes/no need). "
            "Trip names may be written in another language than the chat's: pick the matching name from the "
            "chat's trips below, exactly as written there. For a trip that is not listed, still write the name the "
            "member used: the bot creates it after asking."
            f"\nThe chat's trips: {json.dumps(list(context.trip_names), ensure_ascii=False)}"
            f"\nThe chat's listings: {json.dumps(list(context.listing_refs), ensure_ascii=False)}"
        )
        if context.question_open:
            system += "\nThe bot just asked which trip the newest listing is for; a reply naming trips or none is trip_answer."
        if context.previous_plan:
            system += (
                "\nThe bot proposed this plan and the member now answers it: "
                f"{context.previous_plan}\nAnswer with the full corrected list of actions. "
                "If the message has nothing to do with the plan, answer chatter."
            )
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": f"Chat language: {chat_lang}\nMessage: {message}"},
    ]


def _opt_str(value: object) -> str | None:
    return value.strip() or None if isinstance(value, str) else None


def _ref(value: object) -> str | None:
    """The listing reference without the "2: " position the prompt's listing list puts in front."""
    text = _opt_str(value)
    stripped = re.sub(r"^\d+:\s*", "", text) if text else text
    return stripped or text


def _intent(data: object) -> Intent | None:
    """One validated action of the model's answer, or None when it is not valid."""
    if not isinstance(data, dict) or data.get("kind") not in KINDS:
        return None
    command = _opt_str(data.get("command"))
    command = command.lower() if command else None
    if data["kind"] == "command" and command not in COMMANDS:
        return None
    raw_trips = data.get("trips")
    trips = tuple(t.strip() for t in raw_trips if isinstance(t, str) and t.strip()) if isinstance(raw_trips, list) else ()
    guests = data.get("guests")
    return Intent(
        data["kind"], _ref(data.get("listing_ref")), _opt_str(data.get("note")),
        trip=_opt_str(data.get("trip")), trips=trips, new_name=_opt_str(data.get("new_name")),
        start=_opt_str(data.get("start")), end=_opt_str(data.get("end")),
        guests=guests if isinstance(guests, int) and not isinstance(guests, bool) and guests > 0 else None,
        address=_opt_str(data.get("address")), no_trip=data.get("no_trip") is True,
        skip_months=tuple(sorted({m for m in (data.get("skip_months") if isinstance(data.get("skip_months"), list) else [])
                                  if isinstance(m, int) and not isinstance(m, bool) and 1 <= m <= 12})),
        command=command if data["kind"] == "command" else None,
        requirement=_opt_str(data.get("requirement")), condition=_opt_str(data.get("condition")),
    )


_URL = re.compile(r"(?:https?://|www\.)[^\s<>\"]+", re.I)


def _with_urls(message: str, intents: list[Intent]) -> list[Intent] | None:
    """Give each add_listing the next link of the message text, in order (never the model's copy).

    A put-into-trip whose house is a link is an add too (the model's usual slip).
    None when an add has no link left: the message is then void."""
    urls = [u.rstrip(".,;:!?)") for u in _URL.findall(message or "")]
    out: list[Intent] = []
    for it in intents:
        if it.kind == "trip_assign" and it.listing_ref and _URL.match(it.listing_ref) and urls:
            it = replace(it, kind="add_listing", listing_ref=None)
        if it.kind == "add_listing":
            if not urls:
                return None
            names = it.trips or ((it.trip,) if it.trip else ())
            it = replace(it, url=urls.pop(0), trips=names, trip=None, listing_ref=None)
        out.append(it)
    return out


def _ask_model(message: str, chat_lang: str, context: Context | None) -> list[Intent]:
    client = llm_extract.get_client()
    if client is None:
        return []
    try:
        raw = llm_extract.complete_json(client, _messages(message, chat_lang, context))
    except Exception:  # noqa: BLE001 - LLM trouble must never break the chat
        logger.exception("intent classification failed")
        return []
    data = llm_extract._parse_json(raw) if isinstance(raw, str) else None
    if not isinstance(data, dict):
        return []
    entries = data["actions"] if isinstance(data.get("actions"), list) else [data]
    intents = [_intent(e) for e in entries]
    if not intents or any(i is None for i in intents):  # one invalid entry voids the message
        return []
    intents = _with_urls(message, intents)
    if intents is None:
        return []
    intents = [i for i in intents if i.kind != "chatter"]
    others = [i for i in intents if i.kind != DELETE_GROUP]
    # Deleting the whole chat counts only as the message's sole request, and never as a
    # correction of a proposed plan: that message is then read again on its own.
    if others or (context is not None and context.previous_plan):
        return others
    return intents


def classify_plan(message: str, chat_lang: str, context: Context | None = None) -> list[Intent]:
    """All actions the message asks for, in order; [] means chatter (FR3, FR21)."""
    explicit = _explicit(message or "")
    if explicit:
        return [explicit]
    return _ask_model(message, chat_lang, context)


def classify(message: str, chat_lang: str, context: Context | None = None) -> Intent:
    plan = classify_plan(message, chat_lang, context)
    return plan[0] if plan else CHATTER
