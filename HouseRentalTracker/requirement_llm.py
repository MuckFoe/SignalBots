"""Requirement answers from the kept page text (spec 014 FR22).

One local-LLM call per (listing, question) asks whether the kept text states a
requirement. The answer counts only with a quote found word for word in the
text (spec 008); otherwise it is ``not_stated``. Answers are cached per text
hash, so the same text is never asked twice and a new read asks again.

The verdict says whether the house *has* the thing (``has`` / ``has_not``);
whether that meets the requirement (e.g. "no pets") is decided elsewhere.
"""
from __future__ import annotations

import logging
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

import llm_extract
import page_store
import scope_guard
from requirement_parse import Condition

logger = logging.getLogger(__name__)

VERDICTS = ("has", "has_not", "not_stated")

SYSTEM_PROMPT = (
    "You read the text of a holiday-rental listing page and answer one question about the house. "
    "Reply with ONE JSON object and nothing else: "
    '{"verdict": "has" | "has_not" | "not_stated", "quote": "..."}. '
    '"has": the text says the house has it (or, for a house rule, that it is allowed). '
    '"has_not": the text says the house does not have it (or that it is not allowed). '
    '"not_stated": the text does not say. '
    "For has and has_not, quote is the shortest passage that says so, copied exactly from the text, "
    "in the text's language. For not_stated, quote is null. Never guess."
)


@dataclass(frozen=True)
class PageAnswer:
    verdict: str          # 'has' | 'has_not' | 'not_stated'
    quote: Optional[str]


def ensure_schema(conn: sqlite3.Connection) -> None:
    """Create ``requirement_page_answer``; idempotent.

    Rows cascade with their listing when foreign keys are on; ``answer`` never
    serves a row without a matching kept text, so nothing depends on that.
    """
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS requirement_page_answer (
            scope_id TEXT NOT NULL,
            listing_id INTEGER NOT NULL REFERENCES listings(id) ON DELETE CASCADE,
            question_key TEXT NOT NULL,
            text_hash TEXT NOT NULL,
            verdict TEXT NOT NULL CHECK (verdict IN ('has','has_not','not_stated')),
            quote TEXT,
            asked_at TEXT NOT NULL,
            PRIMARY KEY (listing_id, question_key)
        )
        """
    )


def question_key(name: str, cond: Condition) -> str:
    """Same key for every trip asking the same thing: the subject for yes/no, the text otherwise.

    ``wanted`` is left out: "pets: yes" and "no pets" ask the page the same question.
    """
    if cond.kind == "yes_no":
        return cond.subject
    if cond.kind == "number":
        return f"{cond.subject}:{cond.op}:{cond.number}"
    return "text:" + llm_extract._norm(cond.text or name)


def _question(name: str, cond: Condition) -> str:
    if cond.kind == "yes_no" and cond.subject.startswith("rule:"):
        return f'Is this allowed in the house: "{name}"?'
    return f'Does the house have this: "{name}"?'


def _ask(text: str, name: str, cond: Condition) -> Optional[PageAnswer]:
    client = llm_extract.get_client()
    if client is None:
        return None
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": f"Question: {_question(name, cond)}\n\nPage text:\n{text}"},
    ]
    try:
        raw = llm_extract.complete_json(client, messages)
    except Exception as exc:  # never break a check
        logger.warning("Requirement LLM call failed: %s", exc)
        return None
    data = llm_extract._parse_json(raw) if raw else None
    if not data or data.get("verdict") not in VERDICTS:
        return None
    verdict, quote = data["verdict"], data.get("quote")
    if verdict == "not_stated":
        return PageAnswer("not_stated", None)
    if not isinstance(quote, str) or not quote.strip():
        return PageAnswer("not_stated", None)
    if llm_extract._norm(quote) not in llm_extract._norm(text):
        return PageAnswer("not_stated", None)
    return PageAnswer(verdict, quote.strip())


def answer(conn: sqlite3.Connection, scope_id: str, listing_id: int, name: str, cond: Condition,
           *, ask_ok: bool) -> Optional[PageAnswer]:
    """The answer for the current kept text, asking the LLM once if ``ask_ok`` and none is cached.

    None: no kept text, ``ask_ok`` False with no fresh answer, the LLM off or unreachable, or the
    chat deleted while the LLM was asked (spec 016 FR7).
    """
    deletions = scope_guard.deletions(scope_id)
    page = page_store.get(conn, scope_id, listing_id)
    if page is None:
        return None
    key = question_key(name, cond)
    row = conn.execute(
        "SELECT verdict, quote FROM requirement_page_answer "
        "WHERE scope_id = ? AND listing_id = ? AND question_key = ? AND text_hash = ?",
        (scope_id, listing_id, key, page.text_hash),
    ).fetchone()
    if row:
        return PageAnswer(row[0], row[1])
    if not ask_ok:
        return None
    got = _ask(page.text, name, cond)
    if got is None or scope_guard.deletions(scope_id) != deletions:
        return None
    conn.execute(
        "INSERT OR REPLACE INTO requirement_page_answer "
        "(scope_id, listing_id, question_key, text_hash, verdict, quote, asked_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (scope_id, listing_id, key, page.text_hash, got.verdict, got.quote,
         datetime.now().isoformat(timespec="seconds")),
    )
    conn.commit()
    return got
