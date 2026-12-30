"""The stay a message names in everyday words: "für 8 Leute vom 7.8. bis 21.8.2027".

The local LLM says *that* a message adds a listing, but it often leaves out the dates and the
guest count. Like the link, they are taken from the message text itself.
"""
from __future__ import annotations

import re
from datetime import date

_MONTHS = {
    "jan": 1, "januar": 1, "january": 1, "feb": 2, "februar": 2, "february": 2, "mär": 3, "mar": 3,
    "märz": 3, "maerz": 3, "march": 3, "apr": 4, "april": 4, "mai": 5, "may": 5, "jun": 6, "juni": 6,
    "june": 6, "jul": 7, "juli": 7, "july": 7, "aug": 8, "august": 8, "sep": 9, "sept": 9,
    "september": 9, "okt": 10, "oct": 10, "oktober": 10, "october": 10, "nov": 11, "november": 11,
    "dez": 12, "dec": 12, "dezember": 12, "december": 12,
}
_MONTH = "|".join(sorted(_MONTHS, key=len, reverse=True))
_DATE = re.compile(
    r"(?P<iso>\b(?P<iy>\d{4})-(?P<im>\d{1,2})-(?P<id>\d{1,2})\b)"
    r"|(?P<de>\b(?P<dd>\d{1,2})\.(?P<dm>\d{1,2})\.(?P<dy>\d{4}|\d{2}(?!\d))?)"
    r"|(?P<dmn>\b(?P<nd>\d{1,2})\.?\s*(?P<nm>" + _MONTH + r")\.?(?:\s+(?P<ny>\d{4}))?\b)"
    r"|(?P<mnd>\b(?P<mm>" + _MONTH + r")\.?\s+(?P<md>\d{1,2})(?:st|nd|rd|th)?\b(?:,?\s+(?P<my>\d{4}))?)",
    re.IGNORECASE,
)
# "7. bis 21. August 2027", "13-20 Feb 2027": one month for both days
_RANGE = re.compile(
    r"\b(?P<d1>\d{1,2})\.?\s*(?:bis|-|to|until|till)\s*(?P<d2>\d{1,2})\.?\s*(?P<m>" + _MONTH + r")\.?(?:\s+(?P<y>\d{4}))?\b",
    re.IGNORECASE,
)
_URL = re.compile(r"https?://\S+|www\.\S+", re.IGNORECASE)
_GUESTS = re.compile(
    r"\b(\d{1,2})\s*(?:leute|personen|person|gäste|gaeste|erwachsene|leuten|people|persons|guests|adults|of us)\b",
    re.IGNORECASE,
)


def _parts(match: re.Match) -> tuple[int, int, int | None]:
    g = match.groupdict()
    if g["iso"]:
        return int(g["id"]), int(g["im"]), int(g["iy"])
    if g["de"]:
        year = g["dy"]
        return int(g["dd"]), int(g["dm"]), (int(year) + 2000 if year and len(year) == 2 else int(year) if year else None)
    if g["dmn"]:
        return int(g["nd"]), _MONTHS[g["nm"].lower()], int(g["ny"]) if g["ny"] else None
    return int(g["md"]), _MONTHS[g["mm"].lower()], int(g["my"]) if g["my"] else None


def _date(day: int, month: int, year: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def stay_from_text(text: str, today: date) -> tuple[date | None, date | None, int | None]:
    """(check-in, check-out, guests) as far as the text names them. A date without a year takes
    the year of the other date, else the next time that day comes."""
    text = _URL.sub(" ", text).replace("–", " - ")
    ranged = _RANGE.search(text)
    if ranged:
        month, year = _MONTHS[ranged["m"].lower()], int(ranged["y"]) if ranged["y"] else None
        found = [(int(ranged["d1"]), month, year), (int(ranged["d2"]), month, year)]
    else:
        found = [_parts(m) for m in _DATE.finditer(text)][:2]
    guests_match = _GUESTS.search(text)
    guests = int(guests_match.group(1)) if guests_match else None
    if guests is not None and not 1 <= guests <= 30:
        guests = None
    if len(found) < 2:
        return None, None, guests
    (d1, m1, y1), (d2, m2, y2) = found
    if y1 is None and y2 is None:
        y1 = today.year if (m1, d1) >= (today.month, today.day) else today.year + 1
    if y2 is None:
        y2 = y1 if (m2, d2) > (m1, d1) else y1 + 1
    if y1 is None:
        y1 = y2 if (m1, d1) < (m2, d2) else y2 - 1
    start, end = _date(d1, m1, y1), _date(d2, m2, y2)
    if start is None or end is None or end <= start or start < today:
        return None, None, guests
    return start, end, guests
