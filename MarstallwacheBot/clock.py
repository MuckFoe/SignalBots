"""The festival clock: every time is festival local time (Time zone NFR).

Code calls clock.now(); tests replace it with clock.set_now(fn).
"""

from __future__ import annotations

from datetime import datetime
from typing import Callable, Optional
from zoneinfo import ZoneInfo

DEFAULT_TZ = "Europe/Berlin"

_tz = ZoneInfo(DEFAULT_TZ)
_override: Optional[Callable[[], datetime]] = None


def configure(tz_name: str) -> None:
    """Set the festival time zone (from Config.festival_tz)."""
    global _tz
    _tz = ZoneInfo(tz_name or DEFAULT_TZ)


def tz() -> ZoneInfo:
    return _tz


def now() -> datetime:
    """Aware current time in the festival time zone."""
    if _override is not None:
        return _override()
    return datetime.now(_tz)


def set_now(fn: Callable[[], datetime]) -> None:
    """Tests: make now() return fn()."""
    global _override
    _override = fn


def reset() -> None:
    """Tests: back to the real clock and the default time zone."""
    global _override, _tz
    _override = None
    _tz = ZoneInfo(DEFAULT_TZ)
