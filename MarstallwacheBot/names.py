"""Fuzzy matching of plan names (no LLM). Spec FR8, FR11, FR25."""
from __future__ import annotations

from difflib import SequenceMatcher

_TRANSLIT = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"})
_MIN_RATIO = 0.8


def fold(text: str) -> str:
    """Casefold, transliterate German umlauts/ß, collapse whitespace."""
    return " ".join(text.lower().translate(_TRANSLIT).casefold().split())


def _first(folded: str) -> str:
    return folded.split(" ", 1)[0] if folded else ""


def match(query: str, plan_names: list[str]) -> list[str]:
    """[] none; [x] one clear hit; [x, y, ...] candidates, best first.

    Exact folded match > first-name match > difflib ratio >= 0.8 on the
    full name or the first name.
    """
    q = fold(query)
    if not q:
        return []
    folded = [(name, fold(name)) for name in plan_names]

    exact = [name for name, f in folded if f == q]
    if exact:
        return exact

    first = [name for name, f in folded if _first(f) == q]
    if first:
        return first

    scored = []
    for name, f in folded:
        ratio = max(SequenceMatcher(None, q, f).ratio(),
                    SequenceMatcher(None, q, _first(f)).ratio())
        if ratio >= _MIN_RATIO:
            scored.append((ratio, name))
    scored.sort(key=lambda item: -item[0])  # stable: plan order on ties
    return [name for _, name in scored]
