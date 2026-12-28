"""Spec 012 FR8: find which tracked listing a question is about."""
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

    for field in ("label", "title", "location_name"):
        exact = [r for r in rows if _norm(r[field]) == ref]
        found = exact or [r for r in rows if _matches(r, ref, field)]
        if len(found) == 1:
            return found[0]
        if len(found) > 1:
            return Ambiguous(found)
    return Ambiguous(rows)
