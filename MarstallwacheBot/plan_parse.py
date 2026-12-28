"""Apply a layout map to the plan's cell values (no LLM). FR1, FR2.

values: {tab: [[cell, ...], ...]} as SheetClient.read_all() returns them.
layout: the map checked by layout.validate (see plan.md, "Layout map").
Rows and columns are 1-based throughout; cell references are 'Tab'!E5.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Dict, List, Optional, Sequence, Tuple
from zoneinfo import ZoneInfo

from sheets import cell_ref, parse_ref


@dataclass(frozen=True)
class Shift:
    id: str
    chore: str
    start: datetime
    end: datetime
    tab: str
    position: int
    names: Tuple[Tuple[str, str], ...]          # (plan_name, cell)


@dataclass(frozen=True)
class Unreadable:
    tab: str
    row: int
    reason: str


@dataclass(frozen=True)
class ParseResult:
    shifts: List[Shift]
    unreadable: List[Unreadable]


# --- names -------------------------------------------------------------------

_SEP = re.compile(r"(\s*[,;/+&\n]\s*|\s+und\s+|\s+and\s+)", re.IGNORECASE)


def split_names(cell: str) -> List[str]:
    """Names in one cell, split on , ; / + & newline, ' und ', ' and '."""
    parts = _SEP.split(cell or "")
    return [p.strip() for p in parts[::2] if p.strip()]


def replace_name(cell: str, old: str, new: str) -> str:
    """Replace the name `old` in `cell` by `new`, keeping the separators.

    Only the first matching name (case-insensitive) is replaced; the cell is
    returned unchanged when `old` is not in it.
    """
    parts = _SEP.split(cell or "")
    target = old.strip().casefold()
    for i in range(0, len(parts), 2):
        if parts[i].strip().casefold() == target:
            lead = parts[i][: len(parts[i]) - len(parts[i].lstrip())]
            trail = parts[i][len(parts[i].rstrip()):]
            parts[i] = lead + new + trail
            return "".join(parts)
    return cell


# --- dates and times ---------------------------------------------------------

_FULL_DATE = re.compile(r"(?<!\d)(\d{1,2})\.(\d{1,2})\.(\d{4})(?!\d)")
_SHORT_DATE = re.compile(r"(?<!\d)(\d{1,2})\.(\d{1,2})\.(?!\d)")
_T = r"(\d{1,2})(?:[:.](\d{2}))?(?:\s*Uhr)?"
_RANGE = re.compile(_T + r"\s*(?:-|–|—|bis)\s*" + _T, re.IGNORECASE)
_SINGLE = re.compile(r"^\s*" + _T + r"\s*$", re.IGNORECASE)


def _date_from_text(text: str, year: Optional[str],
                    weekday_dates: Dict[str, str]) -> Optional[date]:
    """A date in a cell or label: dd.mm.yyyy, dd.mm. (+ layout year), or a weekday key."""
    m = _FULL_DATE.search(text)
    if m:
        return _mkdate(int(m.group(3)), int(m.group(2)), int(m.group(1)))
    m = _SHORT_DATE.search(text)
    if m and year and str(year).isdigit():
        return _mkdate(int(year), int(m.group(2)), int(m.group(1)))
    words = re.findall(r"[^\W\d_]+", text)
    for key, value in (weekday_dates or {}).items():
        k = key.casefold()
        if any(w.casefold() == k or w.casefold().startswith(k) for w in words):
            return _date_from_text(value, year, {})
    return None


def _mkdate(y: int, mo: int, d: int) -> Optional[date]:
    try:
        return date(y, mo, d)
    except ValueError:
        return None


def _mktime(h: str, m: Optional[str]) -> Optional[time]:
    hour, minute = int(h), int(m or 0)
    if hour == 24 and minute == 0:
        hour = 0
    if hour > 23 or minute > 59:
        return None
    return time(hour, minute)


def _strip_dates(text: str) -> str:
    return _SHORT_DATE.sub(" ", _FULL_DATE.sub(" ", text))


def _time_range(text: str) -> Optional[Tuple[time, time]]:
    m = _RANGE.search(_strip_dates(text))
    if not m:
        return None
    start, end = _mktime(m.group(1), m.group(2)), _mktime(m.group(3), m.group(4))
    if start is None or end is None:
        return None
    return start, end


def _single_time(text: str) -> Optional[time]:
    m = _SINGLE.match(text)
    return _mktime(m.group(1), m.group(2)) if m else None


def _span(day: date, start: time, end: time, tz: ZoneInfo) -> Tuple[datetime, datetime]:
    """A shift ending at or before its start ends on the next day."""
    end_day = day + timedelta(days=1) if end <= start else day
    return datetime.combine(day, start, tz), datetime.combine(end_day, end, tz)


# --- cells -------------------------------------------------------------------

def _col(letters: Optional[str]) -> Optional[int]:
    if not letters:
        return None
    return parse_ref(f"X!{letters}1")[2]


def _cell(rows: Sequence[Sequence[object]], row: int, col: int) -> str:
    if row < 1 or col < 1 or row > len(rows) or col > len(rows[row - 1]):
        return ""
    value = rows[row - 1][col - 1]
    return "" if value is None else str(value).strip()


def _width(rows: Sequence[Sequence[object]]) -> int:
    return max((len(r) for r in rows), default=0)


# --- layouts -----------------------------------------------------------------

# A candidate before ordering: (chore, start, end, tab, names, anchor_cell)
_Cand = Tuple[str, datetime, datetime, str, Tuple[Tuple[str, str], ...], str]


def _parse_rows(tab: str, rows, spec: dict, year, weekday_dates, tz,
                out: List[_Cand], bad: List[Unreadable]) -> None:
    cols = spec.get("columns") or {}
    c_chore, c_date = _col(cols.get("chore")), _col(cols.get("date"))
    c_start, c_end = _col(cols.get("start")), _col(cols.get("end"))
    c_range = _col(cols.get("time_range"))
    c_names = [_col(c) for c in (cols.get("names") or []) if c]
    tab_date = spec.get("tab_date")
    chore, day_text = "", ""
    for r in range(int(spec.get("header_row") or 0) + 1, len(rows) + 1):
        if c_chore and _cell(rows, r, c_chore):
            chore = _cell(rows, r, c_chore)
        if c_date and _cell(rows, r, c_date):
            day_text = _cell(rows, r, c_date)
        names = tuple((n, cell_ref(tab, r, c))
                      for c in c_names for n in split_names(_cell(rows, r, c)))
        if not names:
            continue
        day = _date_from_text(day_text or (tab_date or ""), year, weekday_dates)
        if c_range:
            span = _time_range(_cell(rows, r, c_range))
        else:
            s = _single_time(_cell(rows, r, c_start)) if c_start else None
            e = _single_time(_cell(rows, r, c_end)) if c_end else None
            span = (s, e) if s and e else None
        reason = ("no chore" if not chore else "no date" if day is None
                  else "no time" if span is None else "")
        if reason:
            bad.append(Unreadable(tab, r, reason))
            continue
        start, end = _span(day, span[0], span[1], tz)
        out.append((chore, start, end, tab, names, names[0][1]))


def _parse_grid(tab: str, rows, spec: dict, year, weekday_dates, tz,
                out: List[_Cand], bad: List[Unreadable]) -> None:
    on_columns = spec.get("chores_on") == "columns"
    h, lbl = int(spec.get("header_index") or 0), int(spec.get("label_index") or 0)
    tab_date = spec.get("tab_date")
    height, width = len(rows), _width(rows)
    seen_bad = set()
    # Walk in sheet order: row by row, left to right.
    for r in range(1, height + 1):
        for c in range(1, width + 1):
            if on_columns:
                if r <= h or c <= lbl:
                    continue
                chore, label = _cell(rows, h, c), _cell(rows, r, lbl)
            else:
                if c <= h or r <= lbl:
                    continue
                chore, label = _cell(rows, r, h), _cell(rows, lbl, c)
            names_text = _cell(rows, r, c)
            if not names_text:
                continue
            ref = cell_ref(tab, r, c)
            names = tuple((n, ref) for n in split_names(names_text))
            day = _date_from_text(label, year, weekday_dates)
            if day is None and tab_date:
                day = _date_from_text(tab_date, year, weekday_dates)
            span = _time_range(label)
            reason = ("no chore" if not chore else "no date" if day is None
                      else "no time" if span is None else "")
            if reason:
                if r not in seen_bad:
                    seen_bad.add(r)
                    bad.append(Unreadable(tab, r, reason))
                continue
            start, end = _span(day, span[0], span[1], tz)
            out.append((chore, start, end, tab, names, ref))


def _shift_id(chore: str, start: datetime, end: datetime, tab: str, anchor: str) -> str:
    key = "|".join([chore, start.isoformat(), end.isoformat(), tab, anchor])
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]


def parse(values: Dict[str, List[List[str]]], layout: dict, tz: ZoneInfo) -> ParseResult:
    """Shifts ordered by start (equal starts keep sheet order), plus unreadable rows."""
    year = layout.get("year")
    weekday_dates = layout.get("weekday_dates") or {}
    cands: List[_Cand] = []
    bad: List[Unreadable] = []
    for spec in layout.get("tabs") or []:
        tab = spec.get("tab")
        rows = values.get(tab) or []
        if spec.get("kind") == "rows":
            _parse_rows(tab, rows, spec, year, weekday_dates, tz, cands, bad)
        elif spec.get("kind") == "grid":
            _parse_grid(tab, rows, spec, year, weekday_dates, tz, cands, bad)
    cands.sort(key=lambda c: c[1])      # stable: ties keep sheet order
    shifts = [
        Shift(id=_shift_id(chore, start, end, tab, anchor), chore=chore,
              start=start, end=end, tab=tab, position=i, names=names)
        for i, (chore, start, end, tab, names, anchor) in enumerate(cands)
    ]
    return ParseResult(shifts=shifts, unreadable=bad)
