from __future__ import annotations

import re
from datetime import date
from urllib.parse import urlparse


def normalize_url(url: str) -> str:
    cleaned = url.strip()
    if not cleaned.startswith(("http://", "https://")):
        cleaned = f"https://{cleaned}"
    parsed = urlparse(cleaned)
    return f"{parsed.scheme}://{parsed.netloc}{parsed.path}".rstrip("/")


def hostname(url: str) -> str:
    return urlparse(url).netloc.lower().removeprefix("www.")


def parse_date(text: str) -> date | None:
    cleaned = text.strip()
    match = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", cleaned)
    if not match:
        return None
    year, month, day = map(int, match.groups())
    try:
        return date(year, month, day)
    except ValueError:
        return None


def nights_between(check_in: date, check_out: date) -> int:
    return max(0, (check_out - check_in).days)


def format_date(value: date) -> str:
    return value.isoformat()


def format_money(amount: float | None, currency: str = "EUR", language: str = "en") -> str:
    if amount is None:
        return "n/a" if language == "en" else "k.A."
    symbol = "€" if currency.upper() == "EUR" else currency
    formatted = f"{amount:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    if language == "de":
        return f"{formatted} {symbol}".strip()
    return f"{symbol}{formatted}" if symbol == "€" else f"{formatted} {symbol}"


def format_availability(available: bool | None, language: str) -> str:
    if available is True:
        return "free" if language == "en" else "frei"
    if available is False:
        return "booked" if language == "en" else "belegt"
    return "unknown" if language == "en" else "unbekannt"


_RANGE_SEP = r"\s*(?:–|—|-|bis|to)\s*"
_DOTTED_RANGE_RE = re.compile(
    r"(\d{1,2})\.(?:(\d{1,2})\.(?:(\d{4}))?)?" + _RANGE_SEP + r"(\d{1,2})\.(\d{1,2})\.(?:(\d{4}))?",
    re.IGNORECASE,
)
_ISO_RANGE_RE = re.compile(r"(\d{4}-\d{2}-\d{2})" + _RANGE_SEP + r"(\d{4}-\d{2}-\d{2})", re.IGNORECASE)
# One pattern either form matches, for callers that need to find a range inside a sentence.
DATE_RANGE_PATTERN = f"(?:{_ISO_RANGE_RE.pattern}|{_DOTTED_RANGE_RE.pattern})"


def parse_date_range(text: str, today: date | None = None) -> tuple[date, date] | None:
    """Parse "14.–21.2.", "14.2.–21.2." or "2027-02-14 – 2027-02-21".

    A missing year is the next one that puts the end on or after `today`.
    One date alone, an invalid date or an end before the start gives None.
    """
    cleaned = text.strip()
    iso = _ISO_RANGE_RE.fullmatch(cleaned)
    if iso:
        start, end = parse_date(iso.group(1)), parse_date(iso.group(2))
        return (start, end) if start and end and start <= end else None
    match = _DOTTED_RANGE_RE.fullmatch(cleaned)
    if not match:
        return None
    d1, m1, y1, d2, m2, y2 = match.groups()
    today = today or date.today()
    d1, d2, m2 = int(d1), int(d2), int(m2)
    m1 = int(m1) if m1 else m2
    try:
        if y2:
            end = date(int(y2), m2, d2)
        else:
            end = date(today.year, m2, d2)
            if end < today:
                end = date(today.year + 1, m2, d2)
        if y1:
            start = date(int(y1), m1, d1)
        else:
            start = date(end.year, m1, d1)
            if m1 > m2:
                start = date(end.year - 1, m1, d1)
    except ValueError:
        return None
    return (start, end) if start <= end else None
