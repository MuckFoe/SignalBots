"""Reminder rules: check, describe in plain words, work out due times (FR15-FR19).

A rule is either {"kind": "before", "minutes": 1..2880} or
{"kind": "clock", "day": "before" | "same", "time": "HH:MM"}.
"""
from __future__ import annotations

import re
from datetime import datetime, time, timedelta

MAX_RULES = 4
MAX_MINUTES = 2880
DEFAULT_RULES = [{"kind": "before", "minutes": 60}]

_TIME = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


def _valid_rule(rule) -> bool:
    if not isinstance(rule, dict):
        return False
    kind = rule.get("kind")
    if kind == "before":
        minutes = rule.get("minutes")
        return (set(rule) == {"kind", "minutes"}
                and type(minutes) is int and 1 <= minutes <= MAX_MINUTES)
    if kind == "clock":
        return (set(rule) == {"kind", "day", "time"}
                and rule.get("day") in ("before", "same")
                and isinstance(rule.get("time"), str)
                and _TIME.match(rule["time"]) is not None)
    return False


def validate(rules) -> list[dict] | None:
    """Return the rules without duplicates, or None if anything is wrong."""
    if not isinstance(rules, list) or not rules:
        return None
    if not all(_valid_rule(r) for r in rules):
        return None
    unique: list[dict] = []
    for rule in rules:
        if rule not in unique:
            unique.append(dict(rule))
    if len(unique) > MAX_RULES:
        return None
    return unique


def _describe_rule(rule: dict, language: str) -> str:
    en = language == "en"
    if rule["kind"] == "before":
        n = rule["minutes"]
        if en:
            return f"{n} minute before" if n == 1 else f"{n} minutes before"
        return f"{n} Minute vorher" if n == 1 else f"{n} Minuten vorher"
    if rule["day"] == "before":
        return f"{rule['time']} the evening before" if en else f"{rule['time']} am Abend vorher"
    return f"{rule['time']} on the day" if en else f"{rule['time']} am Tag selbst"


def describe(rules: list[dict], language: str) -> str:
    parts = [_describe_rule(r, language) for r in rules]
    if len(parts) <= 1:
        return "".join(parts)
    joiner = " and " if language == "en" else " und "
    return ", ".join(parts[:-1]) + joiner + parts[-1]


def _due(rule: dict, shift_start: datetime) -> datetime:
    if rule["kind"] == "before":
        return shift_start - timedelta(minutes=rule["minutes"])
    hours, minutes = map(int, rule["time"].split(":"))
    day = shift_start.date()
    if rule["day"] == "before":
        day -= timedelta(days=1)
    return datetime.combine(day, time(hours, minutes), tzinfo=shift_start.tzinfo)


def due_times(rules: list[dict], shift_start: datetime) -> list[tuple[dict, datetime]]:
    """Due time per rule, earliest first; rules due at or after the start are skipped."""
    due = [(rule, _due(rule, shift_start)) for rule in rules]
    return sorted(((r, d) for r, d in due if d < shift_start), key=lambda item: item[1])
