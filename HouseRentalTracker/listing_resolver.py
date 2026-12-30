"""Spec 012 FR8: find which tracked listing a question is about."""
import difflib
import re
from dataclasses import dataclass
from typing import Any, List, Optional, Union

_NUMBER = re.compile(r"^\s*(?:(?:haus|house|nr\.?|no\.?|#)\s*)?#?\s*(\d+)\s*$", re.IGNORECASE)


@dataclass
class Ambiguous:
    candidates: List[Any]


def _norm(value: Any) -> str:
    return (value or "").strip().lower() if isinstance(value, str) or value is None else str(value).lower()


def _matches(row: Any, ref: str, field: str) -> bool:
    value = _norm(row[field])
    if not value:
        return False
    if value == ref or ref in value.split():
        return True
    if len(ref) >= 4 and value.startswith(ref) and re.match(r"(?!\w)", value[len(ref):]):
        return True  # "Haus am See" for "Haus am See mit Steg"
    return re.search(r"(?<!\w)" + re.escape(value) + r"(?!\w)", ref) is not None


def resolve_listing(storage: Any, scope_id: str, listing_ref: Optional[str]) -> Union[Any, Ambiguous]:
    rows = list(storage.list_listings(scope_id))
    ref = _norm(listing_ref)
    if not ref:
        return rows[0] if len(rows) == 1 else Ambiguous(rows)

    m = _NUMBER.match(ref)
    if m:
        number = m.group(1)
        by_label = [r for r in rows if _norm(r["label"]) == number]
        if len(by_label) == 1:
            return by_label[0]
        idx = int(number)
        if 1 <= idx <= len(rows):
            return rows[idx - 1]
        return Ambiguous(rows)  # "Haus 7" with 3 houses: there is no house 7, so ask

    for field in ("label", "title", "location_name"):
        exact = [r for r in rows if _norm(r[field]) == ref]
        found = exact or [r for r in rows if _matches(r, ref, field)]
        if len(found) == 1:
            return found[0]
        if len(found) > 1:
            return Ambiguous(found)
    return Ambiguous(rows)


def fuzzy_listing(storage: Any, scope_id: str, listing_ref: Optional[str]) -> Optional[Any]:
    """The one listing a misspelt reference is clearly closest to, else None (spec 012 FR21).

    Only called after resolve_listing found nothing; the caller asks the member
    to confirm, so a near match is allowed but a tie is not.
    """
    ref = _norm(listing_ref)
    if len(ref) < 3 or _NUMBER.match(ref):  # a house number is exact or wrong, never "close"
        return None
    scored = []
    for row in storage.list_listings(scope_id):
        best = 0.0
        for field in ("label", "title", "location_name"):
            value = _norm(row[field])
            if not value:
                continue
            best = max(best, difflib.SequenceMatcher(None, ref, value).ratio())
            best = max(best, max((difflib.SequenceMatcher(None, ref, w).ratio() for w in value.split() if len(w) >= 3), default=0.0))
        scored.append((best, row))
    scored.sort(key=lambda t: t[0], reverse=True)
    if not scored or scored[0][0] < 0.7:
        return None
    if len(scored) > 1 and scored[0][0] - scored[1][0] < 0.1:
        return None
    return scored[0][1]
