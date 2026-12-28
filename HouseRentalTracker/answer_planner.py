"""Answer planner for questions about a listing (spec 012, FR9-FR12, FR20).

One local-LLM call picks a plan; the code validates it. Anything invalid
becomes Unknown. The LLM's text never reaches the reply: FromFile carries only
fact ids, Compute only validated numbers read from the file.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

import listing_calc
import llm_extract
from lookups import POI_TAGS

logger = logging.getLogger(__name__)

LOOKUP_KINDS = ("drive_time", "distance", "nearest_poi", "place_info")


@dataclass(frozen=True)
class FromFile:
    fact_ids: tuple[int, ...]


@dataclass(frozen=True)
class Compute:
    operation: str
    input_fact_ids: tuple[int, ...]
    inputs: dict = field(default_factory=dict, compare=True)  # fact key -> float


@dataclass(frozen=True)
class Lookup:
    kind: str
    start: str | None = None      # drive_time / distance: explicit start point
    category: str | None = None   # nearest_poi


@dataclass(frozen=True)
class Unknown:
    pass


Plan = FromFile | Compute | Lookup | Unknown

_NUM = re.compile(r"-?\d+(?:[.,]\d+)?")


def _number(value: str) -> float | None:
    m = _NUM.search((value or "").replace("\u00a0", " ").replace(" ", ""))
    if not m:
        return None
    try:
        return float(m.group().replace(",", "."))
    except ValueError:
        return None


def _messages(question: str, file: list) -> list[dict]:
    lines = "\n".join(f"{f.id} | {f.fact_key} | {f.value} | {f.mark}" for f in file) or "(empty)"
    system = (
        "You plan how to answer a question about one holiday rental listing. Answer with JSON only, one of:\n"
        '{"plan":"from_file","fact_ids":[ids],"answer_text":"short"}\n'
        '{"plan":"compute","operation":one of ' + ", ".join(listing_calc.OPERATIONS) + ',"input_fact_ids":[ids]}\n'
        '{"plan":"lookup","kind":one of ' + ", ".join(LOOKUP_KINDS) + ',"params":{"category":one of '
        + ", ".join(POI_TAGS) + ' (nearest_poi only),"start":"place name" (drive_time/distance, only if the question names one)}}\n'
        '{"plan":"unknown"}\n'
        "Use only fact ids from the file. If the file does not answer it and no lookup fits, answer unknown.\n"
        "File (id | key | value | mark):\n" + lines
    )
    return [{"role": "system", "content": system}, {"role": "user", "content": question}]


def _ids(raw, by_id) -> tuple[int, ...] | None:
    if not isinstance(raw, list) or not raw:
        return None
    out = []
    for i in raw:
        if isinstance(i, bool) or not isinstance(i, int) or i not in by_id:
            return None
        out.append(i)
    return tuple(out)


def _validate(data: dict, by_id: dict) -> Plan:
    kind = data.get("plan")
    if kind == "from_file":
        ids = _ids(data.get("fact_ids"), by_id)
        return FromFile(ids) if ids else Unknown()
    if kind == "compute":
        op = data.get("operation")
        if op not in listing_calc.OPERATIONS:
            return Unknown()
        ids = _ids(data.get("input_fact_ids"), by_id)
        if not ids:
            return Unknown()
        keys = listing_calc.required_keys(op)
        facts = [by_id[i] for i in ids]
        if sorted(f.fact_key for f in facts) != sorted(keys):
            return Unknown()
        inputs = {}
        for f in facts:
            n = _number(f.value)
            if n is None:
                return Unknown()
            inputs[f.fact_key] = n
        return Compute(op, ids, inputs)
    if kind == "lookup":
        lk = data.get("kind")
        params = data.get("params")
        params = params if isinstance(params, dict) else {}
        if lk not in LOOKUP_KINDS:
            return Unknown()
        if lk == "nearest_poi":
            cat = params.get("category")
            return Lookup(lk, category=cat) if isinstance(cat, str) and cat in POI_TAGS else Unknown()
        if lk in ("drive_time", "distance"):
            start = params.get("start")
            start = start.strip() if isinstance(start, str) else ""
            return Lookup(lk, start=start or None)
        return Lookup(lk)
    return Unknown()


def plan_answer(question: str, file: list) -> Plan:
    client = llm_extract.get_client()
    if client is None:
        return Unknown()
    try:
        raw = llm_extract.complete_json(client, _messages(question, file))
        data = llm_extract._parse_json(raw) if isinstance(raw, str) else None
        if not isinstance(data, dict):
            return Unknown()
        return _validate(data, {f.id: f for f in file})
    except Exception:  # noqa: BLE001 - LLM trouble must never break the chat
        logger.exception("answer planning failed")
        return Unknown()
