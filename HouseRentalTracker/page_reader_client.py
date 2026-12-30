"""One page load through the page reader on the Mac mini (spec 015, FR2 and FR4).

`load` makes exactly one `POST /read` and never retries: a refusal by the site must not be
followed by another load in the same check. Settings: PAGE_READER_URL, PAGE_READER_TOKEN.
"""
from __future__ import annotations

import json
import logging
import os
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime

logger = logging.getLogger(__name__)

# The reader may wait up to `timeout` for the page and again for the wording, plus browser start.
HTTP_EXTRA_SECONDS = 30


@dataclass(frozen=True)
class LoadResult:
    outcome: str               # 'ok' | 'refused' | 'error' | 'capped'
    text: str
    next_at: datetime | None   # for 'capped'


def _error(reason: str) -> LoadResult:
    logger.warning("Page reader: %s", reason)
    return LoadResult("error", reason, None)


def _capped(body: object) -> LoadResult | None:
    """The reader's own cap answer, or None if the 429 is something else."""
    if not isinstance(body, dict) or body.get("error") != "cap":
        return None
    try:
        next_at = datetime.fromisoformat(str(body.get("next_at")))
    except ValueError:
        logger.warning("Page reader cap without a readable next_at: %r", body.get("next_at"))
        next_at = None
    return LoadResult("capped", "", next_at)


def load(url: str, wait_for: list[str], browser: str, timeout: float = 25) -> LoadResult:
    address = os.getenv("PAGE_READER_URL", "").strip().rstrip("/")
    token = os.getenv("PAGE_READER_TOKEN", "").strip()
    if not address or not token:
        return _error("PAGE_READER_URL or PAGE_READER_TOKEN is not set")
    body = json.dumps({"url": url, "wait_for": list(wait_for), "timeout": timeout, "browser": browser}).encode()
    request = urllib.request.Request(
        f"{address}/read", body,
        {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}, method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=2 * timeout + HTTP_EXTRA_SECONDS) as response:
            answer = json.load(response)
    except urllib.error.HTTPError as exc:
        if exc.code == 429:
            try:
                capped = _capped(json.load(exc))
            except ValueError:
                capped = None
            if capped:
                return capped
        return _error(f"HTTP {exc.code}")
    except (OSError, ValueError) as exc:  # connection error, timeout, unreadable reply
        return _error(str(exc) or type(exc).__name__)
    if not isinstance(answer, dict):
        return _error("unreadable reply")
    outcome, text = answer.get("outcome"), answer.get("text")
    text = text if isinstance(text, str) else ""
    if outcome == "ok":
        return LoadResult("ok", text, None)
    if outcome == "refused":
        return LoadResult("refused", text, None)
    return _error(f"reader outcome {outcome!r}")
