"""Tells the operator that reading a site is paused (spec 015 FR11).

The message goes by Signal to RENTAL_OPERATOR_NUMBER and, with the same
text, to the log at WARNING. Without the setting it only goes to the log.
"""

from __future__ import annotations

import logging
import os
from datetime import date, datetime
from zoneinfo import ZoneInfo

logger = logging.getLogger("operator_alert")

BERLIN = ZoneInfo("Europe/Berlin")
SETTING = "RENTAL_OPERATOR_NUMBER"
WEEKDAYS_DE = ("Mo", "Di", "Mi", "Do", "Fr", "Sa", "So")


def operator_number() -> str:
    return os.getenv(SETTING, "").strip()


def _day_text(day: date) -> str:
    return f"{WEEKDAYS_DE[day.weekday()]} {day.strftime('%d.%m.%Y')}"


def pause_text(site: str, refusal_days: list[date], now: datetime) -> str:
    local = now.astimezone(BERLIN) if now.tzinfo else now
    days = ", ".join(_day_text(day) for day in sorted(set(refusal_days)))
    return (
        f"Rental-Bot: Lesen von {site} ist pausiert (seit {local.strftime('%d.%m.%Y %H:%M')}). "
        f"Die Seite hat den Notfall-Browser (Stufe 3) an {len(set(refusal_days))} Tagen abgewiesen: {days}. "
        f"Bis zur Freigabe wird {site} nicht mehr gelesen. "
        f"Freigeben mit: docker compose exec rentals python reading_admin.py resume {site}"
    )


def site_paused(site: str, refusal_days: list[date], client, now: datetime) -> None:
    text = pause_text(site, refusal_days, now)
    logger.warning("%s", text)
    number = operator_number()
    if not number:
        return
    try:
        client.send_message(number, text)
    except Exception as exc:  # the pause itself must not fail on Signal
        logger.error("Could not send the pause message to the operator: %s", exc)


def warn_if_unconfigured() -> bool:
    """Warns once (call at start) when no operator number is set. True when set."""
    if operator_number():
        return True
    logger.warning("%s is not set: pause messages (spec 015 FR11) only go to the log.", SETTING)
    return False
