"""Kept page text (spec 014 FR21): the last read text of each listing page.

One row per listing, replaced on every read. Holds the reader's cleaned text
(``llm_extract.page_text`` output), never HTML, and its sha256 so answers asked
against an older text can be told apart (FR22). An empty read keeps the old row.
"""
from __future__ import annotations

import hashlib
import re
import sqlite3
from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class KeptPage:
    listing_id: int
    text: str
    text_hash: str
    read_at: str


_DROP_BLOCKS = re.compile(r"<(script|style|noscript|template)\b[^>]*>.*?</\1\s*>", re.I | re.S)
_COMMENT = re.compile(r"<!--.*?-->", re.S)
_TAG = re.compile(r"<\s*[!/]?\s*[A-Za-z][^<>]*>")


def ensure_schema(conn: sqlite3.Connection) -> None:
    """Create ``listing_page``; idempotent, touches no existing row."""
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS listing_page (
            scope_id TEXT NOT NULL,
            listing_id INTEGER PRIMARY KEY REFERENCES listings(id) ON DELETE CASCADE,
            page_text TEXT NOT NULL,
            text_hash TEXT NOT NULL,
            read_at TEXT NOT NULL
        )
        """
    )


def _strip_html(text: str) -> str:
    """Remove any HTML markup; plain text passes through unchanged."""
    if not _TAG.search(text) and "<!--" not in text:
        return text
    text = _DROP_BLOCKS.sub(" ", text)
    text = _COMMENT.sub(" ", text)
    text = _TAG.sub(" ", text)
    return "\n".join(" ".join(line.split()) for line in text.splitlines() if line.strip())


def keep(conn: sqlite3.Connection, scope_id: str, listing_id: int, page_text: Optional[str], at: str) -> bool:
    """Store the read text, replacing the previous one. True when the text changed.

    Empty text (a failed read) changes nothing and returns False.
    """
    text = _strip_html(page_text or "").strip()
    if not text:
        return False
    text_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
    old = conn.execute("SELECT text_hash FROM listing_page WHERE listing_id = ?", (listing_id,)).fetchone()
    conn.execute(
        "INSERT OR REPLACE INTO listing_page (scope_id, listing_id, page_text, text_hash, read_at) "
        "VALUES (?, ?, ?, ?, ?)",
        (scope_id, listing_id, text, text_hash, at),
    )
    conn.commit()
    return old is None or old[0] != text_hash


def get(conn: sqlite3.Connection, scope_id: str, listing_id: int) -> Optional[KeptPage]:
    row = conn.execute(
        "SELECT listing_id, page_text, text_hash, read_at FROM listing_page WHERE scope_id = ? AND listing_id = ?",
        (scope_id, listing_id),
    ).fetchone()
    return KeptPage(row[0], row[1], row[2], row[3]) if row else None
