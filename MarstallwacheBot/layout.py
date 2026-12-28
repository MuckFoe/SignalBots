"""Layout of the plan sheet: fingerprint, AI detection and validation (FR1).

The local AI only describes *where* things are (a layout map); validate()
checks that map against the sheet so it cannot point outside the data or
invent dates. Unused fields may be absent or null.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re

logger = logging.getLogger(__name__)

PREVIEW_ROWS = 15
KINDS = ("rows", "grid")
CHORES_ON = ("columns", "rows")
TOP_FIELDS = ("tabs", "year", "weekday_dates")
ROWS_FIELDS = ("header_row", "columns")
GRID_FIELDS = ("chores_on", "header_index", "label_index")
COMMON_FIELDS = ("tab", "kind", "tab_date")
COLUMN_FIELDS = ("chore", "date", "start", "end", "time_range", "names")

_NULL_STR = {"type": ["string", "null"]}
_NULL_INT = {"type": ["integer", "null"]}

SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": list(TOP_FIELDS),
    "properties": {
        "tabs": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": list(COMMON_FIELDS + ROWS_FIELDS + GRID_FIELDS),
                "properties": {
                    "tab": {"type": "string"},
                    "kind": {"type": "string", "enum": list(KINDS)},
                    "header_row": _NULL_INT,
                    "columns": {
                        "anyOf": [
                            {
                                "type": "object",
                                "additionalProperties": False,
                                "required": list(COLUMN_FIELDS),
                                "properties": {
                                    "chore": _NULL_STR,
                                    "date": _NULL_STR,
                                    "start": _NULL_STR,
                                    "end": _NULL_STR,
                                    "time_range": _NULL_STR,
                                    "names": {"type": "array", "items": {"type": "string"}},
                                },
                            },
                            {"type": "null"},
                        ]
                    },
                    "chores_on": {"type": ["string", "null"], "enum": list(CHORES_ON) + [None]},
                    "header_index": {
                        "type": ["integer", "null"],
                        "description": "grid only: where the chore names are. chores_on columns: "
                                       "the 1-based ROW number; chores_on rows: the 1-based COLUMN "
                                       "number (A=1)",
                    },
                    "label_index": {
                        "type": ["integer", "null"],
                        "description": "grid only: where the time-slot labels are. chores_on columns: "
                                       "the 1-based COLUMN number (A=1); chores_on rows: the 1-based "
                                       "ROW number",
                    },
                    "tab_date": {
                        "type": ["string", "null"],
                        "description": "the single date the whole tab is for, copied from the "
                                       "sheet; null if none or more than one",
                    },
                },
            },
        },
        "year": {
            "type": ["string", "null"],
            "description": "the year as written in the sheet; only needed when dates lack a year",
        },
        "weekday_dates": {"type": "object", "additionalProperties": {"type": "string"}},
    },
}

SYSTEM_PROMPT = """You read the layout of a festival shift plan spreadsheet.
You get each tab's title and its first rows as "A1: value" lines (column letter, row number).
Answer with a JSON layout map. For each tab with shifts give one entry:
- kind "rows": one shift per row. header_row = row number of the column titles.
  columns = column letters for chore, date, start, end, or time_range (one cell like "14-16")
  instead of start/end, and names = the columns holding helper names. Unused columns are null.
- kind "grid": chores on one axis, time slots on the other, helper names in the cells.
  header_index always points at the CHORE NAMES, label_index always at the TIME-SLOT LABELS
  (cells like "14-16" or "10:00-12:00", maybe with a weekday or date). Both are 1-based
  numbers; a column number counts A = 1, B = 2, C = 3. Ignore title lines above the table.
  chores_on "columns": the TOP cell of each column is a chore name (one column per chore);
    the time labels are the first cells of the rows below.
    header_index = ROW number of the chore names, label_index = COLUMN number of the time labels.
    Example tab:
      A1: Summer party
      B3: Kitchen
      C3: Bar
      A4: 14-16
      B4: Ann
      C4: Bob
      A5: 16-18
      B5: Cid
    -> "chores_on": "columns", "header_index": 3 (row 3), "label_index": 1 (column A)
  chores_on "rows": the FIRST cell of each row is a chore name (one row per chore);
    the time labels are the top cells of the columns to the right.
    header_index = COLUMN number of the chore names, label_index = ROW number of the time labels.
    Example tab:
      A1: Summer party
      C2: 14-16
      D2: 16-18
      B3: Kitchen
      C3: Ann
      D3: Cid
      B4: Bar
      C4: Bob
    -> "chores_on": "rows", "header_index": 2 (column B), "label_index": 2 (row 2)
  To choose: are the chore names the tops of columns ("columns") or the starts of rows ("rows")?
  Times at the start of each row means the chores are the column tops -> "columns".
Fields of the other kind are null.
tab_date = the ONE date the whole tab is for (for example a tab per day), copied exactly
from the sheet; null if the tab covers more than one date or the dates are in the slot labels
or a date column. Never put several dates in tab_date.
year = the year as written in the sheet, only needed when the dates in the sheet have no year;
null when every date already carries a year.
weekday_dates: when slot labels name a weekday instead of a date (like "Sa 14-16"), map each
weekday abbreviation used ("Sa") to its date copied exactly from the sheet (for example from a
title cell); {} if the labels carry no weekdays. Never invent a date that is not written in the sheet."""


def column_letter(index: int) -> str:
    """1 -> A, 27 -> AA."""
    letters = ""
    while index > 0:
        index, rest = divmod(index - 1, 26)
        letters = chr(ord("A") + rest) + letters
    return letters


def column_index(letters: str) -> int:
    """A -> 1, AA -> 27; 0 for anything that is not column letters."""
    if not isinstance(letters, str) or not re.fullmatch(r"[A-Za-z]{1,3}", letters):
        return 0
    index = 0
    for char in letters.upper():
        index = index * 26 + ord(char) - ord("A") + 1
    return index


def fingerprint(values: dict[str, list[list[str]]]) -> str:
    """Hash of the tab titles plus each tab's first 3 rows and first 2 columns."""
    parts = []
    for title, rows in values.items():
        parts.append([title, [list(row) for row in rows[:3]], [list(row[:2]) for row in rows]])
    data = json.dumps(parts, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def preview(values: dict[str, list[list[str]]]) -> str:
    """Tab titles plus the first 15 rows of each tab as 'A1: value' lines (empty cells left out)."""
    lines = []
    for title, rows in values.items():
        lines.append(f"Tab: {title}")
        for row_number, row in enumerate(rows[:PREVIEW_ROWS], start=1):
            for col_number, cell in enumerate(row, start=1):
                text = str(cell).strip()
                if text:
                    text = text.replace("\n", " / ")
                    lines.append(f"{column_letter(col_number)}{row_number}: {text}")
        lines.append("")
    return "\n".join(lines).strip()


CORRECTION_PROMPT = """Your layout map does not fit the sheet:
{problems}
Look at the sheet again and answer with the whole corrected layout map."""


def _ask(llm, messages) -> dict | None:
    try:
        result = llm.complete_json(messages, SCHEMA, "layout_map")
    except Exception as exc:  # fail open, like LlmClient
        logger.warning("Layout detection failed: %s", exc)
        return None
    return result if isinstance(result, dict) else None


def detect(values, llm) -> dict | None:
    """Ask the local AI for the layout map; None if it gives nothing usable.

    If validate() finds problems, the AI gets one correction round (its answer
    plus the problems) and that answer is returned; the caller validates again.
    If the correction call fails, the first answer is returned.
    """
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": preview(values)},
    ]
    result = _ask(llm, messages)
    if result is None:
        return None
    problems = validate(result, values)
    if not problems:
        return result
    logger.info("Layout map has %d problems, asking for a correction", len(problems))
    retry = messages + [
        {"role": "assistant", "content": json.dumps(result, ensure_ascii=False)},
        {"role": "user", "content": CORRECTION_PROMPT.format(
            problems="\n".join("- " + p for p in problems))},
    ]
    corrected = _ask(llm, retry)
    return corrected if corrected is not None else result


def _sheet_text(values) -> list[str]:
    texts = list(values.keys())
    for rows in values.values():
        for row in rows:
            texts.extend(str(cell) for cell in row)
    return texts


def _in_text(value: str, texts: list[str]) -> bool:
    return bool(value.strip()) and any(value in text for text in texts)


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _check_index(problems, where, name, value, limit, axis):
    if not _is_int(value) or not 1 <= value <= limit:
        problems.append(f"{where}: {name} {value!r} is outside the data (1–{limit} {axis})")


def _check_date(problems, where, name, value, texts):
    if value is None:
        return
    if not isinstance(value, str) or not _in_text(value, texts):
        problems.append(f"{where}: {name} {value!r} is not written in the sheet")


def _check_rows_tab(problems, where, entry, height, width):
    _check_index(problems, where, "header_row", entry.get("header_row"), height, "rows")
    columns = entry.get("columns")
    if not isinstance(columns, dict):
        problems.append(f"{where}: columns missing")
        return
    for key in columns:
        if key not in COLUMN_FIELDS:
            problems.append(f"{where}: unknown field columns.{key}")
    for key in ("chore", "date", "start", "end", "time_range"):
        letter = columns.get(key)
        if letter is not None and not 1 <= column_index(letter) <= width:
            problems.append(f"{where}: column {key} {letter!r} is outside the data (A–{column_letter(width)})")
    names = columns.get("names")
    if not isinstance(names, list) or not names:
        problems.append(f"{where}: no names columns")
    else:
        for letter in names:
            if not 1 <= column_index(letter) <= width:
                problems.append(f"{where}: names column {letter!r} is outside the data (A–{column_letter(width)})")
    if columns.get("chore") is None:
        problems.append(f"{where}: no chore column")
    has_start_end = columns.get("start") is not None and columns.get("end") is not None
    if not has_start_end and columns.get("time_range") is None:
        problems.append(f"{where}: needs start and end, or time_range")


def _check_grid_tab(problems, where, entry, height, width):
    chores_on = entry.get("chores_on")
    if chores_on not in CHORES_ON:
        problems.append(f"{where}: unknown chores_on {chores_on!r}")
        return
    if chores_on == "columns":  # chore names across a row, slot labels down a column
        _check_index(problems, where, "header_index", entry.get("header_index"), height, "rows")
        _check_index(problems, where, "label_index", entry.get("label_index"), width, "columns")
    else:
        _check_index(problems, where, "header_index", entry.get("header_index"), width, "columns")
        _check_index(problems, where, "label_index", entry.get("label_index"), height, "rows")


def validate(layout: dict, values) -> list[str]:
    """Problems with the layout map against the sheet's values; [] means usable."""
    if not isinstance(layout, dict):
        return ["layout is not an object"]
    problems: list[str] = []
    texts = _sheet_text(values)
    for key in layout:
        if key not in TOP_FIELDS:
            problems.append(f"unknown field {key}")
    tabs = layout.get("tabs")
    if not isinstance(tabs, list) or not tabs:
        problems.append("no tabs")
        tabs = []
    seen = set()
    for number, entry in enumerate(tabs, start=1):
        where = f"tab {number}"
        if not isinstance(entry, dict):
            problems.append(f"{where}: not an object")
            continue
        title = entry.get("tab")
        if not isinstance(title, str) or title not in values:
            problems.append(f"{where}: no tab called {title!r}")
            continue
        where = f"tab {title!r}"
        if title in seen:
            problems.append(f"{where}: listed twice")
        seen.add(title)
        kind = entry.get("kind")
        if kind not in KINDS:
            problems.append(f"{where}: unknown kind {kind!r}")
            continue
        own = COMMON_FIELDS + (ROWS_FIELDS if kind == "rows" else GRID_FIELDS)
        other = GRID_FIELDS if kind == "rows" else ROWS_FIELDS
        for key, value in entry.items():
            if key in other:
                if value is not None:
                    problems.append(f"{where}: field {key} does not belong to kind {kind}")
            elif key not in own:
                problems.append(f"{where}: unknown field {key}")
        rows = values[title]
        height = len(rows)
        width = max((len(row) for row in rows), default=0)
        if kind == "rows":
            _check_rows_tab(problems, where, entry, height, width)
        else:
            _check_grid_tab(problems, where, entry, height, width)
        _check_date(problems, where, "tab_date", entry.get("tab_date"), texts)
    year = layout.get("year")
    if year is not None and not (isinstance(year, str) and re.fullmatch(r"\d{4}", year.strip())):
        problems.append(f"layout: year {year!r} is not a year (four digits, or null)")
    else:
        _check_date(problems, "layout", "year", year, texts)
    weekday_dates = layout.get("weekday_dates", {})
    if weekday_dates is None:
        weekday_dates = {}
    if not isinstance(weekday_dates, dict):
        problems.append("weekday_dates is not an object")
    else:
        for day, date in weekday_dates.items():
            _check_date(problems, "weekday_dates", str(day), date, texts)
    return problems
