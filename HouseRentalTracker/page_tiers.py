"""Spec 015: reading rental pages in tiers.

Chooses the tier for a check on a site and enforces the load caps:
tier 1 = the site's API, tier 2 = the ordinary browser, tier 3 = the last-resort
browser. Every "day" is the Europe/Berlin calendar day and loads happen only
between 07:00 and 23:00 Berlin time. The clock is always passed in.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Callable, Protocol
from zoneinfo import ZoneInfo

import operator_alert
import page_reader_client

BERLIN = ZoneInfo("Europe/Berlin")
UTC = timezone.utc

TIER_API = 1
TIER_ORDINARY = 2
TIER_LAST_RESORT = 3

ORDINARY_GAP = timedelta(minutes=60)       # FR7
LAST_RESORT_GAP = timedelta(minutes=120)   # FR8
LAST_RESORT_PER_DAY = 6                    # FR8
WINDOW_START = time(7, 0)
WINDOW_END = time(23, 0)                   # a load at 23:00 itself is still inside
TIER3_PERIOD = timedelta(days=7)           # FR4/FR5
PAUSE_WINDOW = timedelta(days=7)           # FR11
PAUSE_DAYS = 3                             # FR11

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Plan:
    """What to do for one check now."""

    action: str                      # 'api' | 'ordinary' | 'last_resort' | 'wait' | 'paused'
    not_before: datetime | None      # for 'wait'


@dataclass(frozen=True)
class StayAnswer:
    """The answer for one stay, the same whichever tier gave it (FR14). No field names the tier."""

    state: str                       # 'free' | 'not_free' | 'unknown'
    outcome: str                     # 'answered' | 'unclear' | 'refused' | 'failed' | 'postponed' | 'paused'
    total_price: float | None = None
    currency: str = "EUR"
    price_estimated: bool = False        # total_price worked out from a calendar, not the site's total
    not_before: datetime | None = None   # for 'postponed'


class ApiReader(Protocol):
    """Tier 1: a site's official API. May raise or return None on an error (FR3)."""

    def read(self, url: str, check_in: date, nights: int, guests: int) -> StayAnswer | None: ...


class PageAdapter(Protocol):
    """What `read_stay` needs from a site's adapter."""

    site: str                        # host, e.g. 'fewo-direkt.de'; key of `reads` and `site_state`
    api_reader: ApiReader | None     # set only when the site's API access is configured

    def page_request(self, url: str, check_in: date, nights: int, guests: int) -> tuple[str, list[str]]:
        """The dated link to load and the `wait_for` wordings."""
        ...

    def read_text(self, text: str, check_in: date, nights: int) -> StayAnswer:
        """Turn a loaded page's visible text into an 'answered' or 'unclear' answer."""
        ...


def _berlin_day(moment: datetime) -> date:
    return moment.astimezone(BERLIN).date()


def _morning(day: date) -> datetime:
    """07:00 Berlin on `day`, as aware UTC."""
    return datetime.combine(day, WINDOW_START, tzinfo=BERLIN).astimezone(UTC)


def _tier3_running(state: dict, now: datetime) -> bool:
    until = state.get("tier3_until")
    return bool(until) and datetime.fromisoformat(until) > now


def _stopped_today(state: dict, now: datetime) -> bool:
    return state.get("stopped_day") == _berlin_day(now).isoformat()


def _earliest_by_cap(storage, site: str, tier: int, now: datetime) -> datetime:
    """Earliest moment at or after `now` that FR7 (tier 2) or FR8 (tier 3) allows, ignoring the window."""
    today = _berlin_day(now)
    if tier == TIER_LAST_RESORT:
        if storage.count_loads(site, TIER_LAST_RESORT, today) >= LAST_RESORT_PER_DAY:
            return _morning(today + timedelta(days=1))
        gap = LAST_RESORT_GAP
    else:
        gap = ORDINARY_GAP
    last = storage.last_load_at(site, tier)
    earliest = now.astimezone(UTC)
    if last is not None and last + gap > earliest:
        earliest = last + gap
    return earliest


def _into_window(moment: datetime) -> datetime:
    """`moment` if it lies inside 07:00-23:00 Berlin, else the next 07:00."""
    local = moment.astimezone(BERLIN)
    day = local.date()
    if local.time() < WINDOW_START:
        return _morning(day)
    if local.time() > WINDOW_END:
        return _morning(day + timedelta(days=1))
    return moment.astimezone(UTC)


def _current_tier(state: dict, now: datetime) -> int:
    return TIER_LAST_RESORT if _tier3_running(state, now) else TIER_ORDINARY


def next_slot(storage, site: str, now: datetime) -> datetime:
    """Earliest time the site's current browser tier may load again, inside 07:00-23:00 Berlin."""
    state = storage.get_site_state(site)
    if _stopped_today(state, now):
        return _morning(_berlin_day(now) + timedelta(days=1))
    tier = _current_tier(state, now)
    return _into_window(_earliest_by_cap(storage, site, tier, now))


def plan_check(storage, site: str, has_api: bool, now: datetime) -> Plan:
    """Decide what one check of `site` does now (FR1, FR2, FR6, FR7, FR8, FR12)."""
    state = storage.get_site_state(site)
    if state.get("paused_at"):
        return Plan("paused", None)
    if has_api:
        return Plan("api", None)
    if _stopped_today(state, now):
        return Plan("wait", _morning(_berlin_day(now) + timedelta(days=1)))
    tier = _current_tier(state, now)
    action = "last_resort" if tier == TIER_LAST_RESORT else "ordinary"
    if _earliest_by_cap(storage, site, tier, now) <= now:
        return Plan(action, None)
    return Plan("wait", next_slot(storage, site, now))


def _unknown(outcome: str, not_before: datetime | None = None) -> StayAnswer:
    return StayAnswer("unknown", outcome, not_before=not_before)


def _pause_if_refused_too_often(storage, site: str, now: datetime, signal_client: Any) -> None:
    """FR11: 3 Berlin days with a tier-3 refusal within 7 days (and since the last resume) pause the site."""
    state = storage.get_site_state(site)
    if state.get("paused_at"):
        return
    since = now - PAUSE_WINDOW
    if state.get("resumed_at"):
        since = max(since, datetime.fromisoformat(state["resumed_at"]))
    days = storage.refused_tier3_days(site, since)
    if len(days) < PAUSE_DAYS:
        return
    note = "tier-3 refusals on " + ", ".join(day.isoformat() for day in days)
    storage.update_site_state(site, paused_at=now.astimezone(UTC).isoformat(), paused_note=note)
    operator_alert.site_paused(site, days, signal_client, now)


def resume(storage, site: str, now: datetime) -> None:
    """FR13: lift a pause; the next check uses the ordinary browser and older refusals no longer count."""
    storage.update_site_state(
        site, paused_at=None, tier3_until=None, stopped_day=None, resumed_at=now.astimezone(UTC).isoformat(),
    )


def read_stay(
    storage,
    adapter: PageAdapter,
    listing: Any,
    check_in: date,
    nights: int,
    now: datetime,
    on_demand: bool = False,
    load: Callable[..., page_reader_client.LoadResult] | None = None,
    signal_client: Any = None,
) -> StayAnswer:
    """One check of one stay: at most one API call or one page load, exactly one `reads` row (FR10).

    `listing` needs `id`, `url` and `guests` (a `listings` row). `load` defaults to
    `page_reader_client.load`. `signal_client` (with `send_message(number, text)`) carries
    the operator message when a tier-3 refusal pauses the site (FR11).
    """
    site = adapter.site
    api_reader = getattr(adapter, "api_reader", None)
    plan = plan_check(storage, site, api_reader is not None, now)
    url, guests = listing["url"], listing["guests"]

    def record(answer: StayAnswer, tier: int | None = None, loaded: bool = False) -> StayAnswer:
        storage.add_read(
            now, site, answer.outcome, listing_id=listing["id"], check_in=check_in.isoformat(),
            nights=nights, tier=tier, loaded=loaded, not_before=answer.not_before, on_demand=on_demand,
        )
        return answer

    if plan.action == "paused":                                   # FR12
        return record(_unknown("paused"))
    if plan.action == "wait":                                     # FR9
        return record(_unknown("postponed", plan.not_before))
    if plan.action == "api":                                      # FR1, FR3
        try:
            answer = api_reader.read(url, check_in, nights, guests)
        except Exception:  # any API error fails this check, never falls back to a browser
            logger.warning("API read failed for %s", site, exc_info=True)
            answer = None
        return record(answer if answer is not None else _unknown("failed"), TIER_API)

    tier = TIER_LAST_RESORT if plan.action == "last_resort" else TIER_ORDINARY
    page_url, wait_for = adapter.page_request(url, check_in, nights, guests)
    result = (load or page_reader_client.load)(page_url, wait_for, plan.action)
    if result.outcome == "capped":                                # the reader's own guard, no page opened
        not_before = result.next_at or next_slot(storage, site, now)
        return record(_unknown("postponed", not_before), tier)
    if tier == TIER_ORDINARY and storage.get_site_state(site).get("tier3_until"):
        storage.update_site_state(site, tier3_until=None)         # FR5: the 7 days are over
    if result.outcome == "refused":
        if tier == TIER_ORDINARY:                                 # FR4: last resort from the next check on
            until = (now + TIER3_PERIOD).astimezone(UTC).isoformat()
            storage.update_site_state(site, tier3_until=until)
            return record(_unknown("refused"), tier, loaded=True)
        answer = record(_unknown("refused"), tier, loaded=True)
        storage.update_site_state(site, stopped_day=_berlin_day(now).isoformat())   # FR6
        _pause_if_refused_too_often(storage, site, now, signal_client)              # FR11
        return answer
    if result.outcome != "ok":
        return record(_unknown("failed"), tier, loaded=True)
    return record(adapter.read_text(result.text, check_in, nights), tier, loaded=True)
