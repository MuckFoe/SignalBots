"""Deterministic short commands for trips (spec 013, FR1-FR8, FR13, FR20;
spec 014 FR1-FR4, FR13, FR16: settings, check, need, drop).

`parse_trip_command` returns an intent, a `Clarify` when a trip or listing
reference does not resolve, or None when the text is not a trip command.
A trip name that does not match exactly (case ignored) is offered to the LLM
pick of spec 014 FR23 (`trip_match`); `trip new` never is.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

import trip_match
from utils import DATE_RANGE_PATTERN, parse_date_range


@dataclass
class TripCreate:
    name: str
    start: date | None = None
    end: date | None = None
    guests: int | None = None
    address: str | None = None
    window: tuple | None = None  # (start, end, skipped months), an open period


@dataclass
class TripUpdate:
    trip: str
    name: str | None = None
    start: date | None = None
    end: date | None = None
    guests: int | None = None
    address: str | None = None
    window: tuple | None = None  # (start, end, skipped months), an open period


@dataclass
class TripDelete:
    trip: str


@dataclass
class TripsList:
    pass


@dataclass
class TripList:
    trip: str


@dataclass
class TripAssign:
    listing: str
    trips: list[str] = field(default_factory=list)


@dataclass
class TripUnassign:
    listing: str
    trip: str


@dataclass
class TripMove:
    """A listing leaves one trip and joins another; source None: the one trip it is in."""
    listing: str
    source: str | None
    target: str


@dataclass
class TripAnswer:
    trips: list[str] | None = None  # None: "no trip"


@dataclass
class TripSettings:
    trip: str


@dataclass
class TripCheck:
    trip: str
    listing: str | None = None
    requirement: str | None = None  # "why" = listing + requirement (spec 014 FR9)


@dataclass
class TripRequire:
    trip: str
    name: str
    condition: str | None  # as written, untouched


@dataclass
class TripUnrequire:
    trip: str
    name: str


@dataclass
class Clarify:
    reason: str
    candidates: list[str] = field(default_factory=list)


_CREATE_RE = re.compile(r"(?:trip\s+(?:new|neu)|(?:new\s+trip)|(?:neuer\s+trip)|(?:neue\s+reise))\b\s*(.*)", re.I | re.S)
_RANGE_RE = re.compile(DATE_RANGE_PATTERN, re.I)
_GUESTS_RE = re.compile(r"\b(\d+)\s*(?:guests?|g[aä]ste|personen|persons?|people|pers\.?)(?=\s|$)", re.I)
_ADDRESS_RE = re.compile(r"\b(?:start(?:adresse)?|ab|from|address|adresse)\b\s*:?\s*(.+)$", re.I | re.S)
_ADDRESS_FOR_RE = re.compile(
    r"(?:start\s+address\s+for|startadresse\s+f[uü]r|startadresse|start\s+address)\s+(.+?)\s*:\s*(.+)", re.I | re.S
)
_DELETE_RE = re.compile(r"trip\s+(?:delete|l[öo]e?schen)\s+(.+)", re.I | re.S)
_ADD_RE = re.compile(r"trip\s+(?:add|hinzuf[üu]gen|zuordnen)\s+(\S+)\s+(.+)", re.I | re.S)
_REMOVE_RE = re.compile(r"trip\s+(?:remove|entfernen)\s+(\S+)\s+(.+)", re.I | re.S)
_MOVE_RE = re.compile(r"trip\s+(?:move|verschieben)\s+(\S+)\s+(.+)", re.I | re.S)
_MOVE_SEP_RE = re.compile(r"\s+(?:to|nach)\s+|\s*(?:->|\u2192)\s*", re.I)
_LIST_RE = re.compile(r"(?:list|liste)\s+(.+)", re.I | re.S)
_SETTINGS_RE = re.compile(r"(?:settings|einstellungen)\s+(.+)", re.I | re.S)
_CHECK_RE = re.compile(r"(?:check|pr[üu]fe)\s+(.+)", re.I | re.S)
_REQ_VERB_RE = re.compile(r"\s(need|braucht|drop|ohne)\s", re.I)
_UPDATE_RE = re.compile(r"trip\s+(.+?)\s+(rename|umbenennen|dates?|datum|guests?|g[aä]ste|start)\s+(.+)", re.I | re.S)


def _exact(name: str, trip_names: list[str]) -> list[str]:
    key = " ".join(name.split()).casefold()
    return [n for n in trip_names if n.casefold() == key]


def _resolve(name: str, trip_names: list[str], budget: list | None = None) -> str | Clarify:
    """Exact name (case ignored), else the LLM pick while `budget` (a one-item list,
    shared by one parsed message) still allows a call. None: exact only."""
    hits = _exact(name, trip_names)
    if len(hits) == 1:
        return hits[0]
    if not hits and budget and budget[0] > 0 and name.strip():
        budget[0] -= 1
        picked = trip_match.pick(name, list(trip_names))  # spec 014 FR23
        if picked is not None:
            return picked
    return Clarify("ambiguous" if hits else "unknown", hits or list(trip_names))


def _parse_create(rest: str, today: date | None):
    rest = rest.strip()
    start = end = guests = address = None
    m = _ADDRESS_RE.search(rest)
    if m:
        address = m.group(1).strip() or None
        rest = rest[: m.start()]
    m = _RANGE_RE.search(rest)
    if m:
        parsed = parse_date_range(m.group(0), today)
        if parsed is None:
            return Clarify("dates")
        start, end = parsed
        rest = rest[: m.start()] + " " + rest[m.end():]
    m = _GUESTS_RE.search(rest)
    if m:
        guests = int(m.group(1))
        rest = rest[: m.start()] + " " + rest[m.end():]
    name = " ".join(rest.split())
    if not name:
        return Clarify("name")
    return TripCreate(name=name, start=start, end=end, guests=guests, address=address)


def _update(trip: str, verb: str, value: str, today: date | None):
    verb = verb.casefold()
    value = value.strip()
    if verb in ("rename", "umbenennen"):
        return TripUpdate(trip=trip, name=value)
    if verb == "start":
        return TripUpdate(trip=trip, address=value)
    if verb.startswith("date") or verb == "datum":
        parsed = parse_date_range(value, today)
        if parsed is None:
            return Clarify("dates")
        return TripUpdate(trip=trip, start=parsed[0], end=parsed[1])
    if re.fullmatch(r"\d+", value):
        return TripUpdate(trip=trip, guests=int(value))
    return Clarify("guests")


def _parse_requirement(text: str, trip_names: list[str], budget: list | None = None):
    """`trip <trip> need|braucht <name>[: <condition>]` or `trip <trip> drop|ohne <name>`.

    The trip name may hold the keyword, so every split point is tried. Returns
    the intent, "unknown" when no split names a trip, or None when it is no such command.
    With a `budget` the first split whose trip part matches no name exactly asks the LLM (FR23).
    """
    if not re.match(r"trip\s", text, re.I):
        return None
    body = text[5:]
    seen = False
    for m in _REQ_VERB_RE.finditer(" " + body + " "):
        rest = body[m.end() - 1:].strip()
        if m.group(1).casefold() in ("need", "braucht"):
            name, _, condition = rest.partition(":")
            name, condition = name.strip(), condition.strip() or None
        else:
            name, condition = rest, None
        if not name:
            continue
        seen = True
        trip = _resolve(body[: m.start()], trip_names, budget)
        if isinstance(trip, Clarify):
            continue
        if m.group(1).casefold() in ("need", "braucht"):
            return TripRequire(trip=trip, name=name, condition=condition)
        return TripUnrequire(trip=trip, name=name)
    return "unknown" if seen else None


def _parse_update(text: str, trip_names: list[str], today, budget: list | None):
    """`trip <trip> rename|dates|guests|start <value>`; None when no split point names a trip."""
    # The name may hold words that look like verbs, so try each split point.
    for um in re.finditer(r"\s(rename|umbenennen|dates?|datum|guests?|g[aä]ste|start)\s", " " + text[5:] + " ", re.I):
        trip = _resolve(text[5:][: um.start()], trip_names, budget)
        if isinstance(trip, Clarify):
            continue
        value = text[5:][um.end() - 1:].strip()
        if not value:
            return Clarify("unknown", list(trip_names))
        return _update(trip, um.group(1), value, today)
    return None


def parse_trip_command(text, trip_names, listing_refs, today=None):
    text = " ".join((text or "").split())
    if not text:
        return None
    lowered = text.casefold()
    refs = {str(r) for r in listing_refs}
    calls = [1]  # spec 014 FR23: at most one LLM trip-name pick per message

    if lowered in ("trips", "reisen"):
        return TripsList()

    for rx, kind in ((_SETTINGS_RE, TripSettings), (_CHECK_RE, TripCheck)):
        m = rx.fullmatch(text)
        if m and trip_names:
            trip = _resolve(m.group(1), trip_names, calls)
            return trip if isinstance(trip, Clarify) else kind(trip=trip)

    m = _CREATE_RE.fullmatch(text)
    if m:
        return _parse_create(m.group(1), today)

    m = _ADDRESS_FOR_RE.fullmatch(text)
    if m:
        trip = _resolve(m.group(1), trip_names, calls)
        if isinstance(trip, Clarify):
            return trip
        return TripUpdate(trip=trip, address=m.group(2).strip())

    m = _DELETE_RE.fullmatch(text)
    if m:
        trip = _resolve(m.group(1), trip_names, calls)
        return trip if isinstance(trip, Clarify) else TripDelete(trip=trip)

    for rx, kind in ((_ADD_RE, "add"), (_REMOVE_RE, "remove")):
        m = rx.fullmatch(text)
        if not m:
            continue
        ref = m.group(1)
        if ref not in refs:
            return Clarify("listing", sorted(refs))
        resolved = []
        for part in m.group(2).split(","):
            if not part.strip():
                continue
            trip = _resolve(part, trip_names, calls)
            if isinstance(trip, Clarify):
                return trip
            if trip not in resolved:
                resolved.append(trip)
        if not resolved:
            return Clarify("unknown", list(trip_names))
        if kind == "add":
            return TripAssign(listing=ref, trips=resolved)
        if len(resolved) != 1:
            return Clarify("ambiguous", resolved)
        return TripUnassign(listing=ref, trip=resolved[0])

    m = _MOVE_RE.fullmatch(text)
    if m:
        ref = m.group(1)
        if ref not in refs:
            return Clarify("listing", sorted(refs))
        rest = m.group(2).strip()
        # Names may hold "to" or "nach", so try every separator as the split point.
        # Exact names at every split point first, then the LLM pick (FR23).
        for budget in (None, calls):
            for sep in _MOVE_SEP_RE.finditer(rest):
                src = _resolve(rest[: sep.start()], trip_names, budget)
                if isinstance(src, Clarify):
                    continue
                dst = _resolve(rest[sep.end():], trip_names, budget)
                if isinstance(dst, Clarify):
                    continue
                if src == dst:
                    return Clarify("ambiguous", [src])
                return TripMove(listing=ref, source=src, target=dst)
        if _MOVE_SEP_RE.search(rest):
            return Clarify("unknown", list(trip_names))
        dst = _resolve(rest, trip_names, calls)
        return dst if isinstance(dst, Clarify) else TripMove(listing=ref, source=None, target=dst)

    # Exact trip names for requirement and update commands first, then the LLM pick (FR23).
    req = _parse_requirement(text, trip_names)
    if req is not None and req != "unknown":
        return req
    update = _UPDATE_RE.fullmatch(text)
    if update:
        upd = _parse_update(text, trip_names, today, None)
        if upd is not None:
            return upd
    if req == "unknown":
        req = _parse_requirement(text, trip_names, calls)
        if req != "unknown":
            return req
        if not update:
            return Clarify("unknown", list(trip_names))
    if update:
        return _parse_update(text, trip_names, today, calls) or Clarify("unknown", list(trip_names))

    m = _LIST_RE.fullmatch(text)
    if m and trip_names:
        trip = _resolve(m.group(1), trip_names, calls)
        return trip if isinstance(trip, Clarify) else TripList(trip=trip)

    return None
