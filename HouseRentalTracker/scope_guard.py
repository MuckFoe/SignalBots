"""Chats deleted in this process, so that late work brings nothing back.

Byte-identical in every bot. A message or background pass that started before
a deletion may still queue replies or write rows afterwards. While a chat is
blocked, the send loop drops its messages, and sweep() deletes what was written
late. The set may be lost in a restart: the late work is lost with it.

One lock covers deletions, sweeps and reopenings. A sweep deletes without
comparing, so it must not run into a deletion that may still be refused, or
into a chat that is just being filled again.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager

_lock = threading.RLock()
_blocked: set[str] = set()
_deletions: dict[str, int] = {}


def block(scope_id: str) -> None:
    with _lock:
        _blocked.add(scope_id)


def unblock(scope_id: str) -> None:
    with _lock:
        _blocked.discard(scope_id)


def is_blocked(scope_id: str) -> bool:
    with _lock:
        return scope_id in _blocked


def blocked() -> list[str]:
    with _lock:
        return sorted(_blocked)


def deletions(scope_id: str) -> int:
    """How often the chat was deleted in this process.

    For long work such as a poll: if the number changed since it started, its
    results belong to the deleted chat, even if the chat is in use again.
    """
    with _lock:
        return _deletions.get(scope_id, 0)


@contextmanager
def deleting(scope_id: str) -> Iterator[bool]:
    """Block the chat around its deletion; if that fails, it is as before.

    Yields whether the chat was deleted already. Its rows are then late ones.
    """
    with _lock:
        already_deleted = is_blocked(scope_id)
        block(scope_id)
        try:
            yield already_deleted
        except BaseException:
            if not already_deleted:
                unblock(scope_id)
            raise
        _deletions[scope_id] = _deletions.get(scope_id, 0) + 1


@contextmanager
def reopening(scope_id: str) -> Iterator[None]:
    """Around writes that put a chat into use again. Lifts the block if they succeed."""
    with _lock:
        yield
        unblock(scope_id)


def sweep(delete: Callable[[str, str | None, str | None], None]) -> None:
    """Delete what was written late for blocked chats, with Storage.backup_delete."""
    with _lock:
        for scope_id in blocked():
            group_id = scope_id.removeprefix("group:") if scope_id.startswith("group:") else None
            delete(scope_id, group_id, None)
