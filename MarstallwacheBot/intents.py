"""What a helper's message asks for: short commands first, then the local AI (FR24).

Every result is a checked ``Intent``: dates are festival days, reminder rules
pass ``schedule.validate``. Anything the bot cannot place is ``kind="unclear"``,
so the dialogue asks instead of guessing (FR16, FR24).
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal, Optional, Tuple

import schedule as schedule_rules

logger = logging.getLogger(__name__)

IntentKind = Literal["today", "day", "all", "partners", "follow", "unfollow", "set_schedule",
                     "pause", "resume", "swap", "help", "leave", "language", "yes", "no",
                     "number", "unclear"]

KINDS = ("today", "day", "all", "partners", "follow", "unfollow", "set_schedule",
         "pause", "resume", "swap", "help", "leave", "language", "yes", "no",
         "number", "unclear")


@dataclass(frozen=True)
class Intent:
    kind: IntentKind
    day: Optional[date] = None
    chore: Optional[str] = None
    person: Optional[str] = None
    schedule: Tuple[dict, ...] = ()
    language: Optional[str] = None
    number: Optional[int] = None
    other_chore: Optional[str] = None
    other_day: Optional[date] = None


UNCLEAR = Intent(kind="unclear")

# Every word the help text (texts.py) tells people to type, in both languages.
_WORDS = {
    "hilfe": Intent(kind="help"), "help": Intent(kind="help"),
    "heute": Intent(kind="today"),
    "alle": Intent(kind="all"),
    "pause": Intent(kind="pause"),
    "weiter": Intent(kind="resume"), "resume": Intent(kind="resume"),
    "raus": Intent(kind="leave"), "leave": Intent(kind="leave"),
    "english": Intent(kind="language", language="en"),
    "deutsch": Intent(kind="language", language="de"),
    "ja": Intent(kind="yes"), "yes": Intent(kind="yes"),
    "nein": Intent(kind="no"), "no": Intent(kind="no"),
}

_STRIP = " \t\r\n.!?,;:\"'„“”‚‘’»«"


def short_command(text: str, today: date) -> Intent | None:
    word = (text or "").strip(_STRIP).casefold()
    if not word:
        return None
    if word.isdigit() and word.isascii():
        return Intent(kind="number", number=int(word))
    if word == "morgen":
        return Intent(kind="day", day=today + timedelta(days=1))
    return _WORDS.get(word)


_NULL_STR = {"type": ["string", "null"]}
_RULE_SCHEMA = {
    "type": "object",
    "properties": {
        "kind": {"type": "string", "enum": ["before", "clock"]},
        "minutes": {"type": ["integer", "null"]},
        "day": {"type": ["string", "null"], "enum": ["before", "same", None]},
        "time": _NULL_STR,
    },
    "required": ["kind", "minutes", "day", "time"],
    "additionalProperties": False,
}
SCHEMA = {
    "type": "object",
    "properties": {
        "kind": {"type": "string", "enum": [k for k in KINDS if k != "number"]},
        "day": _NULL_STR,
        "chore": _NULL_STR,
        "person": _NULL_STR,
        "schedule": {"type": "array", "items": _RULE_SCHEMA},
        "language": {"type": ["string", "null"], "enum": ["de", "en", None]},
        "number": {"type": ["integer", "null"]},
        "other_chore": _NULL_STR,
        "other_day": _NULL_STR,
    },
    "required": ["kind", "day", "chore", "person", "schedule", "language", "number",
                 "other_chore", "other_day"],
    "additionalProperties": False,
}

_WEEKDAYS = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag")

_PROMPT = """Du liest Nachrichten an einen Erinnerungs-Bot für Festival-Schichten.
Heute ist {today_name}, {today}. Festival-Tage: {days}.
Antworte nur mit JSON nach dem Schema. Felder, die nicht passen, sind null (schedule: []).
Daten immer als JJJJ-MM-TT und nur Festival-Tage.

kind:
- today: Schichten von heute ("was hab ich heute?")
- day: Schichten an einem Tag, day = der Tag ("wann muss ich morgen ran", "was hab ich am Samstag?")
- all: alle Schichten ("alle meine Schichten")
- partners: mit wem auf einer Schicht; chore = Aufgabe, day falls genannt ("mit wem mach ich Tor?")
- follow: auch für eine andere Person erinnern, person = Name ("erinnere mich auch für Anna")
- unfollow: nicht mehr für eine Person erinnern, person = Name
- set_schedule: wann erinnert werden; schedule = Regeln:
  {{"kind":"before","minutes":N}} = N Minuten vor der Schicht (1-2880),
  {{"kind":"clock","day":"before"|"same","time":"HH:MM"}} = Uhrzeit am Vortag/am Schichttag.
  Nicht genutzte Regel-Felder sind null. Ohne klare Zeit: schedule = [].
  ("abends vorher um 8 und eine halbe Stunde vorher" -> clock before 20:00 und before 30)
- pause / resume: Erinnerungen anhalten / wieder an
- swap: Schicht tauschen oder abgeben; chore/day = eigene Schicht, person = mit wem,
  other_chore/other_day = deren Schicht, falls genannt
- help: Hilfe; leave: will raus / nichts mehr bekommen
- language: Sprache wechseln, language = "de" oder "en" ("English please")
- yes / no: Zustimmung / Ablehnung
- unclear: alles andere oder wenn unklar. Nicht raten."""


def _messages(text: str, today: date, festival_days: list[date]) -> list[dict]:
    days = ", ".join(f"{_WEEKDAYS[d.weekday()]} {d.isoformat()}" for d in sorted(festival_days))
    system = _PROMPT.format(today_name=_WEEKDAYS[today.weekday()], today=today.isoformat(),
                            days=days or "keine")
    return [{"role": "system", "content": system}, {"role": "user", "content": text}]


class _Bad(Exception):
    """The LLM answer does not hold up."""


def _text(value) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str):
        raise _Bad("not a string")
    return value.strip() or None


def _day(value, festival_days: list[date]) -> Optional[date]:
    value = _text(value)
    if value is None:
        return None
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        raise _Bad("not a date")
    if parsed not in festival_days:
        raise _Bad("not a festival day")
    return parsed


def _rules(value) -> Tuple[dict, ...]:
    if not isinstance(value, list):
        raise _Bad("schedule not a list")
    cleaned = []
    for rule in value:
        if not isinstance(rule, dict):
            raise _Bad("rule not an object")
        cleaned.append({k: v for k, v in rule.items() if v is not None})
    valid = schedule_rules.validate(cleaned)
    if valid is None:
        raise _Bad("no valid schedule")
    return tuple(valid)


def _check(answer, festival_days: list[date]) -> Intent:
    if not isinstance(answer, dict):
        raise _Bad("not an object")
    kind = answer.get("kind")
    if kind not in KINDS or kind == "unclear":
        raise _Bad("unknown kind")
    if kind in ("today", "all", "pause", "resume", "help", "leave", "yes", "no"):
        return Intent(kind=kind)
    if kind == "day":
        day = _day(answer.get("day"), festival_days)
        if day is None:
            raise _Bad("day missing")
        return Intent(kind="day", day=day)
    if kind == "partners":
        return Intent(kind="partners", chore=_text(answer.get("chore")),
                      day=_day(answer.get("day"), festival_days))
    if kind in ("follow", "unfollow"):
        person = _text(answer.get("person"))
        if person is None:
            raise _Bad("person missing")
        return Intent(kind=kind, person=person)
    if kind == "set_schedule":
        return Intent(kind="set_schedule", schedule=_rules(answer.get("schedule")))
    if kind == "language":
        language = answer.get("language")
        if language not in ("de", "en"):
            raise _Bad("unknown language")
        return Intent(kind="language", language=language)
    if kind == "number":
        number = answer.get("number")
        if type(number) is not int or number < 0:
            raise _Bad("not a number")
        return Intent(kind="number", number=number)
    # swap
    person = _text(answer.get("person"))
    if person is None:
        raise _Bad("swap partner missing")
    return Intent(kind="swap", person=person,
                  chore=_text(answer.get("chore")),
                  day=_day(answer.get("day"), festival_days),
                  other_chore=_text(answer.get("other_chore")),
                  other_day=_day(answer.get("other_day"), festival_days))


def interpret(text: str, today: date, festival_days: list[date], llm) -> Intent:
    short = short_command(text, today)
    if short is not None:
        return short
    try:
        answer = llm.complete_json(_messages(text, today, festival_days), SCHEMA, "intent")
    except Exception as exc:  # the local AI is down: ask instead of guessing
        logger.warning("intent LLM call failed: %s", exc)
        return UNCLEAR
    try:
        return _check(answer, festival_days)
    except _Bad as exc:
        logger.info("intent unclear: %s", exc)
        return UNCLEAR
