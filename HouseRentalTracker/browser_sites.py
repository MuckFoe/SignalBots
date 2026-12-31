"""Sites whose price and availability only a browser can read, for the watcher (spec 007 FR4, spec 015).

fewo-direkt loads price and availability with JavaScript, so the plain page read finds neither.
Here the page is loaded through the page reader on the Mac mini, in the tier and at the pace
spec 015 allows (`page_tiers.read_stay`). Since spec 011's calendar mode a load is per rental (link
and guest count): the link is dated for one stay, and the reader also returns the date calendar,
from which every stay of every listing on that rental, exact or rough, gets its answer. The answer
for a stay (link, check-in, nights, guests) is kept in `page_answers`, the calendar in `calendars`.
All chats that watch a stay share its answer, and the poller takes price and availability from it,
never from the plain page.

`tick` runs every few minutes in the background. It first answers new stays from a calendar read
today, then loads at most one rental per site when the site's next slot has come: rentals a chat
asked for first, then the ones never read, then the oldest (a rental is due after 20 hours). After
a read, every exact listing on that rental is checked again, so a change reaches the chat right
away instead of the next night.

Nothing loads while PAGE_READER_URL or PAGE_READER_TOKEN is unset: the watcher then reads these
sites as before (no price).
"""
from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Iterable
from urllib.parse import urlsplit

import page_reader_client
import page_tiers
import period
import watch_store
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

    def house(self, url: str) -> str:
        """One link per house, however the watch spelled it (dates, guests, www, a slash, the path
        before the house number): the key of one watcher per house (2026-12-31)."""
        number = re.search(r"/p(\d+)(?:[/?#]|$)", url)
        if number:
            return f"https://www.{self.site}/ferienwohnung-ferienhaus/p{number.group(1)}"
        return url.split("?")[0].split("#")[0].rstrip("/")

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
#
# fewo-direkt (spec 011 calendar mode, task 10): the unit of a load is a rental, one house. One load a
# day reads its date calendar and answers every stay of every listing on it, in every chat, exact
# and rough, for any guest count (2026-12-31: one watcher per house). The link is dated for one
# stay and its guests, which also gets the page's exact total; stays with other guests get the
# answer for their dates, a price only as an estimate.

ANY_GUESTS = 0  # a house's calendar is stored once, not per guest count


@dataclass(frozen=True)
class Stay:
    url: str
    check_in: date
    nights: int
    guests: int

    @property
    def key(self) -> tuple:
        return self.url, self.check_in.isoformat(), self.nights, self.guests

    @property
    def dates(self) -> tuple[date, int]:
        return self.check_in, self.nights


@dataclass
class Rental:
    url: str                                    # the house's link (FewoDirekt.house)
    rows: list = field(default_factory=list)
    stays: dict = field(default_factory=dict)   # Stay.key -> Stay
    exact: set = field(default_factory=set)     # keys of stays an exact watch asks for


def is_rough(row) -> bool:
    return "kind" in row.keys() and row["kind"] == "rough"


def stays_of(poller, row, today: date) -> list[Stay]:
    """The stays the watcher checks for a listing, not yet begun: a rough watch's stays from its
    period and lengths (spec 011 FR7), else its own or its trips' dates."""
    if is_rough(row):
        start, end = date.fromisoformat(str(row["check_in"])), date.fromisoformat(str(row["check_out"]))
        pairs = period.stays_for(start, end, watch_store.parse_lengths(row["lengths"]))
        return [Stay(row["url"], check_in, nights, int(row["guests"])) for check_in, nights in pairs
                if check_in >= today]
    stays = []
    for start, end, guests in poller.stays_of(row):
        if start >= today and end > start:
            stays.append(Stay(row["url"], start, (end - start).days, int(guests)))
    return stays


def rentals_of(storage, poller, adapter, today: date) -> dict[tuple, Rental]:
    """house link -> the listings and future stays on it, for `adapter`'s site."""
    rentals: dict[tuple, Rental] = {}
    for row in storage.list_all_active_listings():
        if not adapter.matches(row["url"]) or ("ended_at" in row.keys() and row["ended_at"]):
            continue
        for stay in stays_of(poller, row, today):
            house = adapter.house(stay.url)
            rental = rentals.setdefault(house, Rental(house))
            if all(other["id"] != row["id"] for other in rental.rows):
                rental.rows.append(row)
            rental.stays[stay.key] = stay
            if not is_rough(row):
                rental.exact.add(stay.key)
    return rentals


def _last_read(storage, rental: Rental, answers: dict) -> str | None:
    """When the rental was last loaded: its calendar, else the newest answer of its stays."""
    _, calendar_at = storage.get_calendar(rental.url, ANY_GUESTS)
    read = [a["read_at"] for a in answers.values() if a and a.get("read_at")]
    return max([t for t in [calendar_at, *read] if t], default=None)


def _rank_rental(storage, rental: Rental, answers: dict, now: datetime):
    """Sort key for a due rental, None when it is not due: asked by hand, never read, oldest."""
    asked = [a["asked_at"] or "" for a in answers.values() if a and a.get("asked_scope")]
    if asked:
        return 0, min(asked)
    last = _last_read(storage, rental, answers)
    if last is None:
        return 1, ""
    if now - datetime.fromisoformat(last) >= REFRESH:
        return 2, last
    return None


def next_rental(storage, poller, adapter, now: datetime) -> tuple[Rental, dict] | None:
    """The most urgent due rental of `adapter`'s site and its stays' stored answers."""
    today = now.astimezone(BERLIN).date()
    ranked = []
    for rental in rentals_of(storage, poller, adapter, today).values():
        answers = {key: storage.get_page_answer(*key) for key in rental.stays}
        rank = _rank_rental(storage, rental, answers, now)
        if rank is not None:
            ranked.append((rank, rental.url, rental, answers))
    if not ranked:
        return None
    best = min(ranked, key=lambda item: item[:2])
    return best[2], best[3]


def _recently_free(storage, rental: Rental, now: datetime) -> dict[tuple, str]:
    """(check-in, nights) -> newest time a listing on the rental saw that stay turn free."""
    ids = [row["id"] for row in rental.rows]
    if not ids:
        return {}
    since = (now - REFRESH).astimezone(timezone.utc).isoformat(timespec="seconds")
    with storage._connect() as conn:
        rows = conn.execute(
            f"SELECT check_in, nights, MAX(seen_at) FROM stay_changes WHERE new_state = 'free' AND seen_at >= ?"
            f" AND listing_id IN ({','.join('?' * len(ids))}) GROUP BY check_in, nights", (since, *ids)).fetchall()
    return {(row[0], row[1]): row[2] for row in rows}


def dated_stay(storage, rental: Rental, answers: dict, now: datetime) -> Stay:
    """The stay the load's link is dated for: asked by hand, else never answered, else one that just
    became free, else the cheapest free one with only an estimate, else the earliest. Among never
    answered and earliest, exact watches go first, then stays whose arrival the stored calendar
    allows (a rough period starts on any weekday, a house may take arrivals only on Saturdays)."""
    days, _ = storage.get_calendar(rental.url, ANY_GUESTS)
    arrivals = {day["date"] for day in days if day.get("selectable")}
    stays = sorted(rental.stays.values(), key=lambda s: (s.key not in rental.exact,
                                                         s.check_in.isoformat() not in arrivals, s.check_in, s.nights))
    answer = lambda s: answers.get(s.key) or {}  # noqa: E731
    asked = [s for s in stays if answer(s).get("asked_scope")]
    if asked:
        return min(asked, key=lambda s: answer(s).get("asked_at") or "")
    never = [s for s in stays if not answer(s).get("read_at")]
    if never:
        return never[0]
    estimated = [s for s in stays if answer(s).get("state") == "free" and answer(s).get("price_estimated")]
    turned = _recently_free(storage, rental, now)
    recent = [s for s in estimated if (s.check_in.isoformat(), s.nights) in turned]
    if recent:
        return max(recent, key=lambda s: turned[(s.check_in.isoformat(), s.nights)])
    priced = [s for s in estimated if answer(s).get("total_price") is not None]
    if priced:
        return min(priced, key=lambda s: (answer(s)["total_price"], s.check_in))
    return stays[0]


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
            break  # one asked stay makes the rental's next load come first; it answers all of them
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


def answer_from_calendar(storage, poller, adapter, now: datetime) -> int:
    """Stays never answered on a rental whose stored calendar is fresh get their answer without a
    load (a watch added after today's load). Returns how many stays were answered."""
    today = now.astimezone(BERLIN).date()
    answered = 0
    for rental in rentals_of(storage, poller, adapter, today).values():
        days, read_at = storage.get_calendar(rental.url, ANY_GUESTS)
        if not days or now - datetime.fromisoformat(read_at) >= REFRESH:
            continue
        for key, stay in rental.stays.items():
            before = storage.get_page_answer(*key)
            if before and before.get("read_at"):
                continue
            answer = adapter.read_calendar(days, stay.check_in, stay.nights)
            if answer.outcome == "answered":
                storage.save_page_answer(*key, answer.state, answer.total_price, answer.currency, {},
                                         datetime.fromisoformat(read_at), price_estimated=answer.price_estimated)
                answered += 1
    return answered


def _tick_site(storage, poller, adapter, now, report, load, signal_client) -> int:
    if storage.get_site_state(adapter.site).get("paused_at"):
        return 0
    answer_from_calendar(storage, poller, adapter, now)
    if page_tiers.next_slot(storage, adapter.site, now) > now:
        return 0
    due = next_rental(storage, poller, adapter, now)
    if due is None:
        return 0
    rental, before = due
    dated = dated_stay(storage, rental, before, now)
    asked_scopes = sorted({a["asked_scope"] for a in before.values() if a and a.get("asked_scope")})
    row = next((r for r in rental.rows if r["url"] == dated.url), rental.rows[0])
    listing = {"id": row["id"], "url": dated.url, "guests": dated.guests}
    window = adapter.calendar_request(s.dates for s in rental.stays.values())
    facts: dict[str, Any] = {}
    page: dict[str, Any] = {}

    def load_page(url, wait_for, browser):
        months_from, months = window if window else (None, 0)
        result = (load or page_reader_client.load)(url, wait_for, browser, calendar_months=months,
                                                   calendar_from=months_from)
        if result.outcome == "ok":
            facts.update(adapter.facts(result.text))
            page.update(text=result.text, calendar=result.calendar)
        return result

    answer = page_tiers.read_stay(storage, adapter, listing, dated.check_in, dated.nights, now,
                                  on_demand=bool(asked_scopes), load=load_page, signal_client=signal_client)
    if "text" not in page:  # refused, failed, postponed or paused: nothing was read
        logger.info("Browser read of %s %s: %s", adapter.site, dated.check_in, answer.outcome)
        return 1 if answer.outcome in ("refused", "failed") else 0
    if page["calendar"]:
        storage.save_calendar(rental.url, ANY_GUESTS, page["calendar"], now)
    answers = adapter.stay_answers(page["text"], page["calendar"], dated.dates,
                                   [s.dates for s in rental.stays.values()])
    for key, stay in rental.stays.items():
        result = answers[stay.dates]
        if stay.guests != dated.guests and result.total_price is not None:
            result = replace(result, price_estimated=True)  # the page's total was for other guests
        if result.outcome == "answered":
            storage.save_page_answer(*key, result.state, result.total_price, result.currency,
                                     facts if stay == dated else {}, now, price_estimated=result.price_estimated)
        else:
            storage.count_page_try(*key)
    outcomes = []
    for row in rental.rows:
        if is_rough(row):
            continue  # rough watches record and tell their changes themselves (spec 011 task 12)
        for outcome in poller.poll_targets(row):
            stay = next((s for s in rental.stays.values() if _is_stay(outcome, s)), None)
            if stay is not None and not (before.get(stay.key) or {}).get("read_at"):
                outcome.first_read = True
            outcomes.append(outcome)
    first = any(getattr(o, "first_read", False) for o in outcomes)
    report(outcomes, asked_scopes, first)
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
