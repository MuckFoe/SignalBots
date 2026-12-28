"""Free-text intent classifier for the rental bot (spec 012, FR3/FR5/FR6/FR16).

Explicit forms are matched without the LLM; everything else costs one local-LLM
call whose JSON answer is validated. Invalid, unsure or LLM-off means "chatter",
so the bot stays silent. Other specs add kinds by extending KINDS (one call).
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass

import llm_extract

logger = logging.getLogger(__name__)

# kind -> description shown to the model. Spec 013 adds its trip kinds here.
KINDS: dict[str, str] = {
    "chatter": "not about a tracked rental listing, or unclear",
    "question": "asks something about a tracked listing",
    "add_note": "a member records a fact or remark about a listing",
    "change_note": "a member corrects an earlier note about a listing",
    "remove_note": "a member removes an earlier note about a listing",
    "show_file": "asks what is known about a listing",
    # a message that means one of the bot's plain commands but is not worded as one
    "command": "wants one or more of the bot's commands: list one {command, listing_ref} object per request, in order, in the commands list; command is overview (list of listings/trips), stats (own stats), check (look for changes now), websites (supported sites), history (price history of listing_ref) or help",
    # spec 013: trips (a trip is a named holiday with dates, guests and a start address)
    "trip_new": "creates a trip (trip = its name; optional start/end dates, guests, address)",
    "trip_change": "changes a trip (trip = existing name; any of new_name, start+end, guests, address)",
    "trip_delete": "deletes a trip (trip = existing name)",
    "trip_show": "asks which trips exist (trip null) or for the listings of one trip (trip = name)",
    "trip_assign": "puts a listing into one or more trips (listing_ref, trips)",
    "trip_unassign": "takes a listing out of a trip (listing_ref, trip)",
    "trip_move": "moves a listing from one trip to another (listing_ref, trip = the trip it leaves or null, trips = [the trip it joins])",
    "trip_answer": "answers the bot's question which trip a new listing is for (trips, or no_trip true)",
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
    # (command, listing_ref) pairs, in the order the message asks for them (FR21)
    commands: tuple[tuple[str, str | None], ...] = ()


@dataclass(frozen=True)
class Context:
    """What the prompt may name: the chat's real trips and listing refs (spec 013)."""
    trip_names: tuple[str, ...] = ()
    listing_refs: tuple[str, ...] = ()
    question_open: bool = False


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
        return Intent("add_note", m.group("ref").strip(), m.group("note").strip())
    m = _REMOVE.match(message) or _REMOVE_DE.match(message)
    if m:
        return Intent("remove_note", m.group("ref").strip(), m.group("note").strip())
    m = _SHOW.match(message)
    if m:
        return Intent("show_file", m.group("ref").strip())
    return None


def _messages(message: str, chat_lang: str, context: Context | None = None) -> list[dict]:
    kinds = "\n".join(f"- {k}: {d}" for k, d in KINDS.items())
    system = (
        "You sort chat messages of a group that tracks holiday rental listings. "
        "Answer with JSON only: {\"kind\": ..., \"listing_ref\": string or null, \"note\": string or null, \"commands\": list or null}. "
        "listing_ref is the listing the message names (e.g. \"Haus 3\"), note the remark text for note kinds. "
        "If the message is not clearly about a listing, answer chatter.\nKinds:\n" + kinds
    )
    if context is not None:
        system += (
            "\nTrip kinds may add: \"trip\" (one trip name), \"trips\" (list of trip names), \"new_name\", "
            "\"start\" and \"end\" (yyyy-mm-dd), \"guests\" (number), \"address\", \"no_trip\" (true). "
            "Trip names may be written in another language than the chat's: pick the matching name from the "
            "chat's trips below, exactly as written there. Never invent a trip name that is not listed, "
            "except for trip_new."
            f"\nThe chat's trips: {json.dumps(list(context.trip_names), ensure_ascii=False)}"
            f"\nThe chat's listings: {json.dumps(list(context.listing_refs), ensure_ascii=False)}"
        )
        if context.question_open:
            system += "\nThe bot just asked which trip the newest listing is for; a reply naming trips or none is trip_answer."
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": f"Chat language: {chat_lang}\nMessage: {message}"},
    ]


def _opt_str(value: object) -> str | None:
    return value.strip() or None if isinstance(value, str) else None


def classify(message: str, chat_lang: str, context: Context | None = None) -> Intent:
    explicit = _explicit(message or "")
    if explicit:
        return explicit
    client = llm_extract.get_client()
    if client is None:
        return CHATTER
    try:
        raw = client.complete(_messages(message, chat_lang, context))
    except Exception:  # noqa: BLE001 - LLM trouble must never break the chat
        logger.exception("intent classification failed")
        return CHATTER
    data = llm_extract._parse_json(raw) if isinstance(raw, str) else None
    if not data or data.get("kind") not in KINDS:
        return CHATTER
    if data["kind"] == "command" and not _commands(data):
        return CHATTER
    raw_trips = data.get("trips")
    trips = tuple(t.strip() for t in raw_trips if isinstance(t, str) and t.strip()) if isinstance(raw_trips, list) else ()
    guests = data.get("guests")
    return Intent(
        data["kind"], _opt_str(data.get("listing_ref")), _opt_str(data.get("note")),
        trip=_opt_str(data.get("trip")), trips=trips, new_name=_opt_str(data.get("new_name")),
        start=_opt_str(data.get("start")), end=_opt_str(data.get("end")),
        guests=guests if isinstance(guests, int) and not isinstance(guests, bool) and guests > 0 else None,
        address=_opt_str(data.get("address")), no_trip=data.get("no_trip") is True,
        commands=_commands(data),
    )


def _commands(data: dict) -> tuple[tuple[str, str | None], ...]:
    """The valid read-only commands of a `command` answer; one invalid entry voids all of them."""
    if data.get("kind") != "command":
        return ()
    raw = data.get("commands")
    if not isinstance(raw, list) and data.get("command"):  # a single bare "command" field
        raw = [{"command": data.get("command"), "listing_ref": data.get("listing_ref")}]
    out = []
    for entry in raw if isinstance(raw, list) else []:
        name = _opt_str(entry.get("command")) if isinstance(entry, dict) else None
        if not name or name.lower() not in COMMANDS:
            return ()
        out.append((name.lower(), _opt_str(entry.get("listing_ref"))))
    return tuple(out)
