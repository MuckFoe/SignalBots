"""Spec 011: a rough period ("Ende Oktober", "Q3", "Sept–Okt") or exact dates, and the lengths
of stay ("4 oder 7 Nächte", "ein bis zwei Wochen"), read by rules; and the exact stays of a period.

The rules come first. Only text they don't fully understand goes to the local LLM, when a client
is given (task 8): it fills fixed fields and Python works out the dates. Anything not valid gives
None, so the caller asks again with an example (FR6).
"""
from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import date, timedelta

from stay_text import _MONTHS

MAX_NIGHTS = 30   # FR3
MAX_LENGTHS = 3   # FR3
DEFAULT_NIGHTS = 7  # without lengths, a running period counts only if a week still fits


@dataclass(frozen=True)
class Wish:
    """What the member asked for. Rough: first and last day of the period. Exact: check-in and
    check-out (equal while the check-out is still to ask)."""
    start: date
    end: date
    lengths: tuple[int, ...]  # () = still to ask
    exact: bool


_MONTH = "|".join(sorted(_MONTHS, key=len, reverse=True))
_YEAR = r"(20\d\d)"
_PARTS = {"anfang": "early", "beginn": "early", "early": "early", "beginning": "early", "start": "early",
          "mitte": "mid", "mid": "mid", "middle": "mid", "ende": "late", "late": "late", "end": "late"}
_PART = "|".join(sorted(_PARTS, key=len, reverse=True))
_ORDINAL = {"erste": 1, "erstes": 1, "ersten": 1, "zweite": 2, "zweites": 2, "zweiten": 2,
            "dritte": 3, "drittes": 3, "dritten": 3, "vierte": 4, "viertes": 4, "vierten": 4, "first": 1, "second": 2, "third": 3, "fourth": 4}
_TO = r"(?:-|bis|to|until|till|through)"
_FILLER = {"im", "in", "der", "den", "das", "des", "the", "of", "von", "vom", "from"}

_MONTH_ONLY = re.compile(rf"(?:({_PART})[\s-]*)?({_MONTH})(?:\s*{_YEAR})?")
_MONTH_RANGE = re.compile(rf"({_MONTH})(?:\s*{_YEAR})?\s*{_TO}\s*({_MONTH})(?:\s*{_YEAR})?")
_NUMERIC = re.compile(rf"(\d{{1,2}})\s*[/.]\s*{_YEAR}")
_QUARTER = [
    re.compile(rf"q([1-4])(?:\s*{_YEAR})?"),
    re.compile(rf"([1-4])\.?\s*quartal(?:\s*{_YEAR})?"),
    re.compile(rf"quartal\s*([1-4])(?:\s*{_YEAR})?"),
    re.compile(rf"({'|'.join(sorted(_ORDINAL, key=len, reverse=True))})\s*(?:quartal|quarter)(?:\s*{_YEAR})?"),
]
_ISO = r"(\d{4})-(\d{1,2})-(\d{1,2})"
_EXACT = re.compile(rf"{_ISO}(?:\s*(?:bis|to|until|-)\s*{_ISO})?")

_NUMBER_WORDS = {"ein": 1, "eine": 1, "einer": 1, "einen": 1, "a": 1, "one": 1, "zwei": 2, "two": 2,
                 "drei": 3, "three": 3, "vier": 4, "four": 4}
_NUM = r"(?:\d{1,2}|" + "|".join(sorted(_NUMBER_WORDS, key=len, reverse=True)) + r")"
_UNITS = {"nächte": 1, "naechte": 1, "nacht": 1, "nights": 1, "night": 1, "übernachtungen": 1,
          "wochen": 7, "woche": 7, "weeks": 7, "week": 7}
_UNIT = "|".join(sorted(_UNITS, key=len, reverse=True))
_JOIN = r"(?:,|oder|or|bis|to|und|and|-)"
_LENGTH_GROUP = re.compile(rf"\b({_NUM}(?:\s*{_JOIN}\s*{_NUM})*)\s*({_UNIT})\b")
_BARE_NIGHTS = re.compile(rf"\d{{1,2}}(?:\s*{_JOIN}\s*\d{{1,2}})*")
_LEFTOVER_JOIN = re.compile(r"(?:,|;|\boder\b|\bor\b|\bund\b|\band\b|\s)+")


def _normal(text: str) -> str:
    text = (text or "").lower().replace("–", "-").replace("—", "-")
    text = re.sub(r"(?<=[a-zäöü])\.", "", text)  # "Okt." -> "okt"
    return re.sub(r"\s+", " ", text).strip()


def _number(word: str) -> int:
    return int(word) if word.isdigit() else _NUMBER_WORDS[word]


def _valid_lengths(nights: list[int]) -> tuple[int, ...] | None:
    found = tuple(sorted(set(nights)))
    if not found or len(found) > MAX_LENGTHS or not all(1 <= n <= MAX_NIGHTS for n in found):
        return None
    return found


def _take_lengths(text: str) -> tuple[list[int], str]:
    """The nights named with a unit, and the text without them."""
    nights = []
    for match in _LENGTH_GROUP.finditer(text):
        factor = _UNITS[match.group(2)]
        nights += [_number(w) * factor for w in re.findall(_NUM, match.group(1))]
    return nights, _LENGTH_GROUP.sub(" ", text)


def _rules_lengths(text: str) -> tuple[int, ...] | None:
    """FR3: one to three lengths of 1-30 nights, or None."""
    text = _normal(text)
    nights, rest = _take_lengths(text)
    if not nights:
        if not _BARE_NIGHTS.fullmatch(text):
            return None
        nights = [int(n) for n in re.findall(r"\d+", text)]
    elif _LEFTOVER_JOIN.sub("", rest):
        return None
    return _valid_lengths(nights)


def _last(year: int, month: int) -> date:
    return date(year, month, calendar.monthrange(year, month)[1])


def _part_span(year: int, month: int, part: str | None) -> tuple[date, date]:
    if part == "early":
        return date(year, month, 1), date(year, month, 10)
    if part == "mid":
        return date(year, month, 11), date(year, month, 20)
    if part == "late":
        return date(year, month, 21), _last(year, month)
    return date(year, month, 1), _last(year, month)


def _resolve(build, year: int | None, today: date, need: int) -> tuple[date, date] | None:
    """FR2: a period with its year, or the next time it comes round. A running period starts
    today, and counts only if a stay of `need` nights still fits."""
    years = [year] if year is not None else [today.year - 1, today.year, today.year + 1]
    for y in years:
        start, end = build(y)
        if end < today:
            continue
        if start >= today:
            return start, end
        if year is not None or (end - today).days >= need:
            return today, end
    return None


def _period(text: str, today: date, need: int) -> tuple[date, date] | None:
    if m := _MONTH_ONLY.fullmatch(text):
        part, month = _PARTS.get(m.group(1)), _MONTHS[m.group(2)]
        year = int(m.group(3)) if m.group(3) else None
        return _resolve(lambda y: _part_span(y, month, part), year, today, need)
    if m := _MONTH_RANGE.fullmatch(text):
        m1, m2 = _MONTHS[m.group(1)], _MONTHS[m.group(3)]
        y1, y2 = (int(g) if g else None for g in (m.group(2), m.group(4)))
        later = 0 if m2 >= m1 else 1
        if y1 is None and y2 is not None:
            y1 = y2 - later
        if y1 is not None and y2 is not None and y2 != y1 + later:
            return None
        return _resolve(lambda y: (date(y, m1, 1), _last(y + later, m2)), y1, today, need)
    if m := _NUMERIC.fullmatch(text):
        month = int(m.group(1))
        if not 1 <= month <= 12:
            return None
        return _resolve(lambda y: _part_span(y, month, None), int(m.group(2)), today, need)
    for pattern in _QUARTER:
        if m := pattern.fullmatch(text):
            quarter = _ORDINAL.get(m.group(1)) or int(m.group(1))
            first = 3 * quarter - 2
            year = int(m.group(2)) if m.group(2) else None
            return _resolve(lambda y: (date(y, first, 1), _last(y, first + 2)), year, today, need)
    return None


def _exact(text: str, today: date) -> Wish | None:
    m = _EXACT.fullmatch(text)
    if not m:
        return None
    try:
        start = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        end = date(int(m.group(4)), int(m.group(5)), int(m.group(6))) if m.group(4) else start
    except ValueError:
        return None
    if start < today or end < start or (m.group(4) and end == start):
        return None
    return Wish(start, end, ((end - start).days,) if end > start else (), True)


def _rules_wish(text: str, today: date) -> Wish | None:
    """FR2, FR3: a rough period or exact ISO dates, with lengths if the text names them."""
    text = _normal(text)
    nights, rest = _take_lengths(text)
    lengths = _valid_lengths(nights) if nights else ()
    if lengths is None:
        return None
    rest = " ".join(w for w in re.split(r"[\s,;]+", rest) if w and w not in _FILLER)
    if not rest:
        return None
    exact = _exact(rest, today)
    if exact is not None:
        return exact
    found = _period(rest, today, min(lengths) if lengths else DEFAULT_NIGHTS)
    if found is None:
        return None
    return Wish(found[0], found[1], lengths, False)


def stays_for(start: date, end: date, lengths) -> list[tuple[date, int]]:
    """FR7: every (arrival, nights) with arrival on or after `start` and departure on or before
    `end`, in arrival order."""
    stays = []
    for nights in lengths:
        arrival = start
        while arrival + timedelta(days=nights) <= end:
            stays.append((arrival, nights))
            arrival += timedelta(days=1)
    return sorted(stays)


# --- free text through the local LLM (spec 011 FR4, FR6; task 8) --------------------------------

LLM_TIMEOUT_SECONDS = 20  # the router waits 30 s for a reply
_PART_VALUES = ("early", "mid", "late")

WISH_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["understood", "year", "month_from", "month_to", "part", "lengths", "check_in", "check_out"],
    "properties": {
        "understood": {"type": "boolean"},
        "year": {"type": ["integer", "null"]},
        "month_from": {"type": ["integer", "null"]},
        "month_to": {"type": ["integer", "null"]},
        "part": {"type": ["string", "null"], "enum": [*_PART_VALUES, None]},
        "lengths": {"type": "array", "items": {"type": "integer"}},
        "check_in": {"type": ["string", "null"]},
        "check_out": {"type": ["string", "null"]},
    },
}

_WISH_PROMPT = """You read when a group wants to rent a holiday house. Today is {today}.
Fill the JSON fields from the message. Do not work out dates yourself beyond what it says.
- A rough period: month_from and month_to (1-12; the same month twice for one month; a quarter is
  its three months, e.g. "drittes Quartal" = 7 to 9), part = "early" (Anfang), "mid" (Mitte) or
  "late" (Ende) only for one month, else null; year only if the message names one, else null.
- Exact dates: check_in (and check_out if named) as YYYY-MM-DD; month fields null.
- lengths: the stay lengths in nights the message names ("eine Woche" = 7, "ein bis zwei Wochen" =
  7 and 14, "4 oder 7 Nächte" = 4 and 7); [] if none.
- understood = false if the message names no period or dates.
Examples: "irgendwann im dritten Quartal, ein bis zwei Wochen" -> month_from 7, month_to 9, lengths
[7, 14]. "2. Oktober für eine Woche" -> check_in of the next 2 October, lengths [7]."""


def _ask_model(client, text: str, today: date) -> dict | None:
    import json

    import llm_extract

    messages = [{"role": "system", "content": _WISH_PROMPT.format(today=today.isoformat())},
                {"role": "user", "content": text}]
    if isinstance(client, llm_extract.LlmClient):
        raw = client.complete(messages, schema=WISH_SCHEMA, name="stay_wish", timeout=LLM_TIMEOUT_SECONDS,
                              reasoning="none")
    else:  # a test fake: complete(messages)
        raw = client.complete(messages)
    if not raw:
        return None
    try:
        found = json.loads(raw.strip().removeprefix("```json").removeprefix("```").removesuffix("```"))
    except ValueError:
        return None
    return found if isinstance(found, dict) and found.get("understood") is True else None


def _int(value) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _wish_from_model(found: dict, today: date) -> Wish | None:
    """Python works out and checks every date; anything outside the spec's limits gives None (FR6)."""
    raw_lengths = found.get("lengths") or []
    if not isinstance(raw_lengths, list) or any(_int(n) is None for n in raw_lengths):
        return None
    lengths = _valid_lengths(list(raw_lengths)) if raw_lengths else ()
    if lengths is None:
        return None
    if found.get("check_in"):
        try:
            start = date.fromisoformat(str(found["check_in"]))
            end = date.fromisoformat(str(found["check_out"])) if found.get("check_out") else None
        except ValueError:
            return None
        if start < today:
            return None
        if end is None and len(lengths) == 1:
            end = start + timedelta(days=lengths[0])
        if end is None:
            return Wish(start, start, (), True)
        nights = (end - start).days
        if not 1 <= nights <= MAX_NIGHTS:
            return None
        return Wish(start, end, (nights,), True)
    first, last, year = _int(found.get("month_from")), _int(found.get("month_to")), found.get("year")
    if first is None or last is None or not (1 <= first <= 12 and 1 <= last <= 12):
        return None
    if year is not None and (_int(year) is None or year < today.year):
        return None
    part = found.get("part")
    if part is not None and (part not in _PART_VALUES or first != last):
        return None
    later = 0 if last >= first else 1

    def build(y):
        if first == last:
            return _part_span(y, first, part)
        return date(y, first, 1), _last(y + later, last)

    span = _resolve(build, year, today, min(lengths) if lengths else DEFAULT_NIGHTS)
    if span is None:
        return None
    return Wish(span[0], span[1], lengths, False)


def read_wish(text: str, today: date, client=None) -> Wish | None:
    """FR1, FR2, FR4, FR6: the rules first; only when they give nothing, the local LLM (if a client
    is given). Python works out the dates from the model's fields."""
    wish = _rules_wish(text, today)
    if wish is not None or client is None:
        return wish
    found = _ask_model(client, text, today)
    return _wish_from_model(found, today) if found else None


def read_lengths(text: str, client=None, today: date | None = None) -> tuple[int, ...] | None:
    """FR3: the lengths alone (the dialogue's lengths step): the rules first, then the LLM."""
    lengths = _rules_lengths(text)
    if lengths is not None or client is None:
        return lengths
    found = _ask_model(client, text, today or date.today())
    if not found or not isinstance(found.get("lengths"), list) or any(_int(n) is None for n in found["lengths"]):
        return None
    return _valid_lengths(list(found["lengths"])) if found["lengths"] else None


def wake_model(client) -> None:
    """Starts loading the model in the background when an add begins: a cold start takes about
    24 s, longer than the router waits. Never blocks and never raises."""
    import threading

    import llm_extract

    if not isinstance(client, llm_extract.LlmClient):
        return

    def ping():
        client.complete([{"role": "user", "content": "ok"}], schema=None, timeout=120, reasoning="none")

    threading.Thread(target=ping, name="wake-llm", daemon=True).start()
