"""Spec 014 FR23: the LLM picks which of the chat's trips a name means.

Used only after the usual rule (case and spaces ignored) found no trip. One
`complete_json` call gets the name as written and the chat's trip names and
answers with one of them or none. A pick not in the list, several picks, an
LLM error or no LLM give None, so the caller behaves as for an unknown trip.
Creating or renaming a trip never comes here.
"""
from __future__ import annotations

import json
import logging
from typing import Optional

import llm_extract

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = (
    "A chat member named a trip. Decide which of the chat's trips they mean.\n"
    "Pick a trip only when the name clearly means that same trip, written differently: "
    "other word order, hyphens, underscores, typos, umlauts, abbreviations. "
    "A different year, number or place is a different trip: then pick none. "
    "If more than one trip could be meant, pick none.\n"
    'Answer only with JSON: {"trip": "<one name exactly as in the list>"} or {"trip": null}.'
)


def _key(name: str) -> str:
    return " ".join(name.split()).casefold()


def pick(name: str, trip_names: list) -> Optional[str]:
    """The one trip name from `trip_names` the LLM says `name` means, else None."""
    names = [n for n in trip_names if n]
    if not name or not name.strip() or not names:
        return None
    client = llm_extract.get_client()
    if client is None:
        return None
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": f"Trips: {json.dumps(names, ensure_ascii=False)}\n"
                                    f"Name written: {json.dumps(name.strip(), ensure_ascii=False)}"},
    ]
    try:
        raw = llm_extract.complete_json(client, messages)
    except Exception as exc:  # fail open: the trip is unknown as before
        logger.warning("Trip name LLM call failed: %s", exc)
        return None
    data = llm_extract._parse_json(raw) if isinstance(raw, str) and raw else None
    if not data:
        return None
    choice = data.get("trip")
    if isinstance(choice, list):
        choice = choice[0] if len(choice) == 1 else None
    if not isinstance(choice, str) or not choice.strip():
        return None
    hits = [n for n in names if _key(n) == _key(choice)]
    return hits[0] if len(hits) == 1 else None
