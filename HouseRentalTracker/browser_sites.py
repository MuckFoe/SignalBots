"""Sites whose price and availability only a browser can read, for the watcher (spec 007 FR4, spec 015).

fewo-direkt loads price and availability with JavaScript, so the plain page read finds neither.
Here the page is loaded through the page reader on the Mac mini, one stay at a time, in the
tier and at the pace spec 015 allows (`page_tiers.read_stay`). The answer for a stay
(link, check-in, nights, guests) is kept in `page_answers`. All chats that watch that stay
share it, and the poller takes price and availability from it, never from the plain page.

`tick` runs every few minutes in the background. It loads at most one stay per site when the
site's next slot has come, the stays a chat asked for first, then the ones never read, then the
oldest. After a read, every listing with that stay is checked again, so a change reaches the
chat right away instead of the next night.

Nothing loads while PAGE_READER_URL or PAGE_READER_TOKEN is unset: the watcher then reads these
sites as before (no price).
"""
from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Iterable
from urllib.parse import urlsplit

import page_reader_client
import page_tiers
from page_tiers import BERLIN, StayAnswer

logger = logging.getLogger(__name__)

REFRESH = timedelta(hours=20)   # a stay is read about once a day, like the nightly check
STALE = timedelta(days=3)       # no good read for that long counts as a failed read (spec 007 FR7)
ASKED_FRESH = timedelta(hours=1)  # a check by hand asks for a new read when the answer is older


def now() -> datetime:
    """The clock of these reads (aware UTC); the user tests set it."""
    return datetime.now(timezone.utc)


def enabled() -> bool:
    return bool(os.getenv("PAGE_READER_URL", "").strip() and os.getenv("PAGE_READER_TOKEN", "").strip())


def _host(url: str) -> str:
    host = (urlsplit(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


_EURO = r"(\d{1,3}(?:\.\d{3})*|\d+)(?:,(\d{2}))?\s*€"


def _euro(text: str) -> float:
    match = re.fullmatch(_EURO, text.strip())
    whole, cents = match.groups()
    return int(whole.replace(".", "")) + (int(cents) / 100 if cents else 0)


class FewoDirekt:
    """fewo-direkt.de (Expedia group): dated link, German page wordings."""

    site = "fewo-direkt.de"
    api_reader = None  # no official API access (spec 015 FR1); partner-only

    FREE = "Deine Daten sind verfügbar"
    NOT_FREE = ("kein Check-in möglich", "Mindestaufenthalt", "Deine Daten sind nicht verfügbar",
                "nicht verfügbar für deine Daten")
    WAIT_FOR = [FREE, "kein Check-in möglich", "Mindestaufenthalt", "nicht verfügbar"]

    def matches(self, url: str) -> bool:
        return _host(url) == self.site

    def page_request(self, url: str, check_in: date, nights: int, guests: int) -> tuple[str, list[str]]:
        leave = check_in + timedelta(days=nights)
        base = url.split("?")[0].split("#")[0]
        return f"{base}?chkin={check_in.isoformat()}&chkout={leave.isoformat()}&adults={guests}", list(self.WAIT_FOR)

    def read_text(self, text: str, check_in: date, nights: int) -> StayAnswer:
        if any(w in text for w in self.NOT_FREE):
            return StayAnswer("not_free", "answered")
        if self.FREE not in text:
            return StayAnswer("unknown", "unclear")
        price = re.search(r"Der aktuelle Preis beträgt " + _EURO, text)
        if price is None:
            return StayAnswer("free", "answered")
        stated = re.search(r"für [^\n]*?(\d+) Nächte", text)
        if stated and int(stated.group(1)) != nights:
            logger.warning("fewo-direkt price is for %s nights, asked for %s", stated.group(1), nights)
            return StayAnswer("free", "answered")  # free, but the price is for another stay
        return StayAnswer("free", "answered", total_price=_euro(price.group(0).removeprefix("Der aktuelle Preis beträgt ")))

    @staticmethod
    def read_calendar(days: list[dict] | None, check_in: date, nights: int) -> StayAnswer:
        """A stay from the date picker the page reader returns (spec 011 calendar mode).

        Free: the arrival day can be picked and has a price, every night after it is available, and the
        departure day is not taken in the morning. The price is an estimate: the arrival day's average
        a night times the nights, without discounts or fees. A day missing from the calendar, or an
        arrival day without a price (no rates set yet), gives unknown, never not free. The minimum stay
        is not in the calendar, so a free stay may still be refused by a dated load.
        """
        by_date = {day.get("date"): day for day in days or []}
        wanted = [check_in + timedelta(days=n) for n in range(nights + 1)]
        if any(d.isoformat() not in by_date for d in wanted):
            return StayAnswer("unknown", "unclear")
        arrival, *stay_nights, departure = (by_date[d.isoformat()] for d in wanted)
        if not arrival.get("selectable") or arrival.get("state") not in ("available", "am-unavailable"):
            return StayAnswer("not_free", "answered")
        if any(night.get("state") != "available" for night in stay_nights):
            return StayAnswer("not_free", "answered")
        if departure.get("state") in ("unavailable", "am-unavailable"):
            return StayAnswer("not_free", "answered")
        price = arrival.get("price")
        if not isinstance(price, (int, float)) or isinstance(price, bool):
            return StayAnswer("unknown", "unclear")
        return StayAnswer("free", "answered", total_price=float(price * nights), price_estimated=True)

    CALENDAR_MAX_MONTHS = 24  # the page reader's limit

    @classmethod
    def calendar_request(cls, stays: Iterable[tuple[date, int]]) -> tuple[str, int] | None:
        """(first month "YYYY-MM", number of months) covering every stay's arrival and departure,
        at most 24 months; None without stays. Stays past the 24 months stay unknown."""
        stays = list(stays)
        if not stays:
            return None
        first = min(check_in for check_in, _ in stays)
        last = max(check_in + timedelta(days=nights) for check_in, nights in stays)
        months = (last.year - first.year) * 12 + last.month - first.month + 1
        return f"{first.year:04d}-{first.month:02d}", min(months, cls.CALENDAR_MAX_MONTHS)

    def stay_answers(self, text: str | None, calendar: list[dict] | None, dated: tuple[date, int] | None,
                     stays: Iterable[tuple[date, int]]) -> dict[tuple[date, int], StayAnswer]:
        """Every stay's answer from one load (spec 011 FR7): the dated stay from the page text, the
        others from the calendar. The text wins for its stay: its total is exact, and a not-free
        wording (no arrival, minimum stay) beats a calendar that shows the days free."""
        answers = {}
        for check_in, nights in stays:
            from_calendar = self.read_calendar(calendar, check_in, nights)
            if text is not None and dated == (check_in, nights):
                answers[(check_in, nights)] = self._text_over_calendar(self.read_text(text, check_in, nights),
                                                                       from_calendar)
            else:
                answers[(check_in, nights)] = from_calendar
        return answers

    @staticmethod
    def _text_over_calendar(from_text: StayAnswer, from_calendar: StayAnswer) -> StayAnswer:
        if from_text.state == "unknown":
            return from_calendar
        if from_text.state == "free" and from_text.total_price is None and from_calendar.state == "free":
            return from_calendar  # free by both; only the calendar has a price (an estimate)
        return from_text

    @staticmethod
    def facts(text: str) -> dict[str, Any]:
        """What the loaded page says about the house itself."""
        facts: dict[str, Any] = {}
        for key, pattern in (("guests_max", r"^Platz für (\d+) Gäste$"), ("bedrooms", r"^(\d+) Schlafzimmer$"),
                             ("bathrooms", r"^(\d+) Badezimmer\b")):
            match = re.search(pattern, text, re.MULTILINE)
            if match:
                facts[key] = int(match.group(1))
        return facts


SITES = (FewoDirekt(),)


def site_for(url: str):
    return next((s for s in SITES if s.matches(url)), None)


# --- what the poller takes from a stored answer ------------------------------------------------


def apply_answer(storage, url: str, check_in: date, check_out: date, guests: int, result, now: datetime) -> None:
    """Price and availability of a browser site come from the newest stored answer, never the plain page.

    No answer yet: the values stay unknown and `fallback_failed` keeps the last known ones.
    No good read for STALE: a failed read (spec 007 FR7), so a site that stays unreadable is told.
    """
    adapter = site_for(url)
    if adapter is None or not enabled() or result.read_failed:
        return
    nights = (check_out - check_in).days
    answer = storage.get_page_answer(url, check_in.isoformat(), nights, guests)
    result.price_later = True
    result.available = result.price_per_night = result.total_price = None
    if not answer or not answer.get("read_at"):
        result.fallback_failed = True
        return
    read_at = datetime.fromisoformat(answer["read_at"])
    if now - read_at > STALE:
        result.read_failed = True
        result.error = "Website could not be read."
        return
    # The plain page's own complaint ("no price found") is answered by the browser read.
    result.error = None
    result.fallback_failed = False
    result.available = {"free": True, "not_free": False}.get(answer["state"])
    if answer["total_price"] is not None:
        result.total_price = answer["total_price"]
        result.price_per_night = round(answer["total_price"] / nights, 2) if nights else None
        result.currency = answer.get("currency") or "EUR"
    facts = answer.get("facts") or {}
    for field in ("guests_max", "bedrooms", "bathrooms"):
        if getattr(result, field, None) is None and facts.get(field) is not None:
            setattr(result, field, facts[field])


# --- the background loader --------------------------------------------------------------------


@dataclass(frozen=True)
class Stay:
    url: str
    check_in: date
    nights: int
    guests: int

    @property
    def key(self) -> tuple:
        return self.url, self.check_in.isoformat(), self.nights, self.guests


def stays_of(poller, row, today: date) -> list[Stay]:
    """The stays the watcher checks for a listing (its own, or its trips' dates), not yet begun."""
    stays = []
    for start, end, guests in poller.stays_of(row):
        if start >= today and end > start:
            stays.append(Stay(row["url"], start, (end - start).days, int(guests)))
    return stays


def _rank(answer: dict | None, now: datetime):
    """Sort key for a due stay, None when it is not due."""
    if answer and answer.get("asked_scope"):
        return 0, answer.get("asked_at") or ""
    if not answer or not answer.get("read_at"):
        return 1, ""
    if now - datetime.fromisoformat(answer["read_at"]) >= REFRESH:
        return 2, answer["read_at"]
    return None


def next_stay(storage, poller, adapter, now: datetime) -> tuple[Stay, list] | None:
    """The most urgent due stay of `adapter`'s site, and the listing rows that watch it."""
    today = now.astimezone(BERLIN).date()
    found: dict[tuple, tuple[Stay, list]] = {}
    for row in storage.list_all_active_listings():
        if not adapter.matches(row["url"]):
            continue
        for stay in stays_of(poller, row, today):
            found.setdefault(stay.key, (stay, []))[1].append(row)
    ranked = []
    for key, (stay, rows) in found.items():
        rank = _rank(storage.get_page_answer(*key), now)
        if rank is not None:
            ranked.append((rank, stay.check_in, key))
    if not ranked:
        return None
    return found[min(ranked)[2]]


def later_at(storage, url: str, now: datetime) -> datetime | None:
    """When the next read of this site can happen (Berlin time), or None for a paused site."""
    adapter = site_for(url)
    if adapter is None or storage.get_site_state(adapter.site).get("paused_at"):
        return None
    return page_tiers.next_slot(storage, adapter.site, now).astimezone(BERLIN)


def ask(storage, poller, row, scope_id: str, now: datetime) -> str | None:
    """A check by hand: 'later' (an answer is on its way), 'paused', or None (the stored one is fresh)."""
    adapter = site_for(row["url"])
    if adapter is None or not enabled():
        return None
    if storage.get_site_state(adapter.site).get("paused_at"):
        return "paused"
    asked = False
    for stay in stays_of(poller, row, now.astimezone(BERLIN).date()):
        answer = storage.get_page_answer(*stay.key)
        if not answer or not answer.get("read_at") or now - datetime.fromisoformat(answer["read_at"]) > ASKED_FRESH:
            storage.ask_page_answer(*stay.key, scope_id, now)
            asked = True
    return "later" if asked else None


def tick(storage, poller, now: datetime, report: Callable[[list, Iterable[str], bool], None],
         load=None, signal_client: Any = None) -> int:
    """One round of the loader: at most one load per site. Returns how many pages were loaded."""
    if not enabled():
        return 0
    loaded = 0
    for adapter in SITES:
        try:
            loaded += _tick_site(storage, poller, adapter, now, report, load, signal_client)
        except Exception:
            logger.exception("Browser read of %s failed", adapter.site)
    return loaded


def _tick_site(storage, poller, adapter, now, report, load, signal_client) -> int:
    if storage.get_site_state(adapter.site).get("paused_at"):
        return 0
    if page_tiers.next_slot(storage, adapter.site, now) > now:
        return 0
    due = next_stay(storage, poller, adapter, now)
    if due is None:
        return 0
    stay, rows = due
    before = storage.get_page_answer(*stay.key)
    asked_scope = before.get("asked_scope") if before else None
    listing = {"id": rows[0]["id"], "url": stay.url, "guests": stay.guests}
    facts: dict[str, Any] = {}

    def load_page(url, wait_for, browser):
        result = (load or page_reader_client.load)(url, wait_for, browser)
        if result.outcome == "ok":
            facts.update(adapter.facts(result.text))
        return result

    answer = page_tiers.read_stay(storage, adapter, listing, stay.check_in, stay.nights, now,
                                  on_demand=bool(asked_scope), load=load_page, signal_client=signal_client)
    if answer.outcome != "answered":
        logger.info("Browser read of %s %s: %s", adapter.site, stay.check_in, answer.outcome)
        return 1 if answer.outcome in ("refused", "failed", "unclear") else 0
    storage.save_page_answer(*stay.key, answer.state, answer.total_price, answer.currency, facts, now)
    first = not before or not before.get("read_at")
    outcomes = []
    for row in rows:
        for outcome in poller.poll_targets(row):
            if _is_stay(outcome, stay) and first:
                outcome.first_read = True
            outcomes.append(outcome)
    report(outcomes, [asked_scope] if asked_scope else [], first)
    return 1


def _is_stay(outcome, stay: Stay) -> bool:
    target = getattr(outcome, "target", None)
    if target is not None:
        return target.start == stay.check_in and (target.end - target.start).days == stay.nights
    row = outcome[0]
    try:
        nights = (date.fromisoformat(str(row["check_out"])) - date.fromisoformat(str(row["check_in"]))).days
    except ValueError:
        return False
    return str(row["check_in"]) == stay.check_in.isoformat() and nights == stay.nights

