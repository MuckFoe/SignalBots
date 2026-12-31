from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime

import browser_sites
import listing_facts
import page_facts
import page_store
import scope_guard
import trip_planner
import trip_store
from drive_time import driving_time_minutes
from scrape_types import TRACKED_FIELDS, ScrapeResult
from scrapers import ScraperRegistry
from storage import Storage
from utils import hostname, parse_date

logger = logging.getLogger(__name__)


class PollOutcome(tuple):
    """(row, changed, result), as poll_all always returned, plus which check target it is.

    trip_id is None for the listing's own dates; target is the trip_planner.CheckTarget;
    drive is (minutes, km) for that target.
    """

    def __new__(cls, row, changed, result, trip_id=None, target=None, drive=(None, None)):
        self = super().__new__(cls, (row, changed, result))
        self.trip_id = trip_id
        self.target = target
        self.drive = drive
        self.unreadable = 0  # set to the count when this poll made it UNREADABLE_NOTICE_AFTER in a row
        self.first_read = False  # the first read of a trip's own dates: "changed" means "here it is"
        self.before_restore = False  # compared with a value from before a restore: no alert (spec 016 FR21)
        return self

    row = property(lambda self: self[0])
    changed = property(lambda self: self[1])
    result = property(lambda self: self[2])


# After this many failed reads in a row the chat hears once that the values are old (spec 007 FR7).
UNREADABLE_NOTICE_AFTER = 3


def _deletion_check(scope_id: str) -> Callable[[], bool]:
    """Tells later whether the chat was deleted since now, even if it is in use again (spec 016 FR7)."""
    before = scope_guard.deletions(scope_id)
    return lambda: scope_guard.deletions(scope_id) != before


class Poller:
    def __init__(self, storage: Storage, registry: ScraperRegistry, today=date.today) -> None:
        self.storage = storage
        self.registry = registry
        self.today = today
        with self.storage._connect() as conn:
            trip_store.ensure_schema(conn)
            page_store.ensure_schema(conn)

    def record_page_facts(self, scope_id: str, listing_id_or_label, result: ScrapeResult,
                          deleted: Callable[[], bool] = lambda: False) -> None:
        """Write what the fetched page says into the listing file (spec 012 FR1, FR2).

        Also keeps the read page text, even when no facts were read (spec 014 FR21).
        A failed read or one with no facts leaves the file as it is; never raises.
        Writes nothing once `deleted()` says that the chat was deleted since the read began.
        """
        if result.error or result.fallback_failed or result.read_failed:
            return
        if not (result.page_html or result.page_text):
            # An API read (HomeToGo) brings no page, but what it read is still on the listing:
            # its title and place count as the page's text, its numbers as page facts.
            result.page_text = "\n".join(t for t in (result.title, result.location_name) if t) or None
            if not result.page_text and not page_facts.result_facts(result):
                return
        try:
            listing_id = listing_id_or_label
            if isinstance(listing_id, str):
                row = self.storage._find_listing(scope_id, listing_id)
                if row is None:
                    return
                listing_id = row["id"]
            if result.page_text and not deleted():
                with self.storage._connect() as conn:
                    page_store.keep(conn, scope_id, listing_id, result.page_text,
                                    datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"))
        except Exception:
            logger.exception("Could not keep page text for listing %s", listing_id_or_label)
        try:
            facts = page_facts.extract_page_facts(result.page_html or "", result.page_text or "", result)
            if not facts or isinstance(listing_id, str) or deleted():
                return
            with self.storage._connect() as conn:
                listing_facts.replace_page_facts(conn, scope_id, listing_id, facts, self.today())
                conn.commit()
        except Exception:
            logger.exception("Could not record page facts for listing %s", listing_id_or_label)

    def poll_targets(self, row) -> list:
        """One check per check target (spec 013); a listing in no live trip has exactly its own.

        The own target runs poll_listing_row's unchanged path. A trip target scrapes with the
        trip's dates, guests and start point and keeps its state in trip_check_state.
        Page facts are written once per poll, from the first readable result.
        A chat deleted before or during the check gets no outcome and no new row (spec 016 FR7, FR11).
        """
        scope_id = row["scope_id"]
        deleted = _deletion_check(scope_id)
        with self.storage._connect() as conn:
            stored = conn.execute("SELECT * FROM listings WHERE id = ? AND scope_id = ?", (row["id"], scope_id)).fetchone()
            if stored is None:
                return []
            trips_on = trip_store.has_trips(conn, scope_id)
        targets = trip_planner.check_targets(self.storage, scope_id, row, self.today()) if trips_on else []
        if not targets or all(t.trip_id is None for t in targets):
            changed, result = self.poll_listing_row(row, deleted)
            outcomes = [PollOutcome(row, changed, result, None, targets[0] if targets else None,
                                    (row["drive_minutes"], row["drive_km"]))]
            outcomes[0].before_restore = self._before_restore(scope_id, dict(stored), result)
        else:
            outcomes = self._poll_trip_targets(row, targets, deleted)
        return [] if deleted() else self._count_reads(row, outcomes)

    def _before_restore(self, scope_id: str, last: dict, result: ScrapeResult) -> bool:
        """Whether `last`, the values this read is compared with, are from before the chat was restored.

        A house the browser never read has no such value: its first price is still told.
        """
        if result.price_later and last.get("available") is None and last.get("total_price") is None:
            return False
        return self.storage.read_before_restore(scope_id, last.get("last_checked_at"))

    def _count_reads(self, row, outcomes: list) -> list:
        """Counts failed reads in a row; the poll that makes it UNREADABLE_NOTICE_AFTER is flagged once."""
        failed = bool(outcomes) and all(o.result.read_failed for o in outcomes)
        error = outcomes[0].result.error if failed else None
        count = self.storage.count_read(row["id"], failed, error)
        if failed and count == UNREADABLE_NOTICE_AFTER:
            outcomes[0].unreadable = count
        return outcomes

    def _poll_trip_targets(self, row, targets, deleted) -> list:
        scope_id = row["scope_id"]
        outcomes = []
        facts_done = False
        for target in targets:
            try:
                outcome = self._poll_trip_target(row, target, deleted)
            except Exception:
                logger.exception("Failed polling listing %s for trip %s", row["label"], target.trip_id)
                continue
            if deleted():
                break
            outcomes.append(outcome)
            if not facts_done and not outcome.result.error and not outcome.result.fallback_failed:
                self.record_page_facts(scope_id, row["id"], outcome.result, deleted)
                facts_done = True
        return outcomes

    def _poll_trip_target(self, row, target, deleted) -> PollOutcome:
        scope_id = row["scope_id"]
        with self.storage._connect() as conn:
            state = trip_store.get_check_state(conn, row["id"], target.trip_id)
        result = self.registry.scrape(
            row["url"], target.start, target.end, target.guests,
            adapter_id=row["adapter_id"], scope_id=scope_id,
        )
        self._page_answer(row["url"], target.start, target.end, target.guests, result)
        if result.read_failed:  # the site did not answer: nothing changed, nothing is saved
            drive = (state.get("drive_minutes"), state.get("drive_km")) if state else (None, None)
            return PollOutcome(row, False, result, target.trip_id, target, drive)
        if result.price_later and result.fallback_failed and state is None:
            # Not read by the browser for these dates yet: its first read tells the chat (browser_sites).
            return PollOutcome(row, False, result, target.trip_id, target, (None, None))
        if result.fallback_failed and state:
            keep_last_known(result, state)
        if result.lat is not None and result.lon is not None:
            _name, olat, olon = target.origin
            drive_minutes, drive_km = driving_time_minutes(olat, olon, result.lat, result.lon)
        elif state:
            drive_minutes, drive_km = state.get("drive_minutes"), state.get("drive_km")
        else:
            drive_minutes, drive_km = None, None
        snapshot = self.storage._snapshot_dict(result, drive_minutes, drive_km)
        new = self.storage._notify_snapshot(snapshot)
        first_read = False
        if state is not None:
            changed = self.storage._notify_snapshot(state) != new
        elif _same_stay(row, target):
            # The listing's own read is for the same stay: compare with it, so a change
            # between adding and the first check is not lost.
            changed = self.storage._notify_snapshot(self.storage._row_snapshot(row)) != new
        else:
            # Nothing was read for these dates yet: tell the chat what the stay costs.
            changed = first_read = True
        last = state if state is not None else dict(row)
        before_restore = not first_read and self._before_restore(scope_id, last, result)
        now = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
        if before_restore and result.fallback_failed:
            now = last["last_checked_at"]  # still the value from before the restore
        if not deleted():
            with self.storage._connect() as conn:
                trip_store.save_check_state(conn, scope_id, row["id"], target.trip_id, snapshot,
                                            drive_minutes, drive_km, now)
        outcome = PollOutcome(row, changed, result, target.trip_id, target, (drive_minutes, drive_km))
        outcome.first_read = first_read
        outcome.before_restore = before_restore
        return outcome

    def poll_listing_row(self, row, deleted: Callable[[], bool] = lambda: False) -> tuple[bool, ScrapeResult]:
        check_in = parse_date(row["check_in"])
        check_out = parse_date(row["check_out"])
        if check_in is None or check_out is None:
            result = ScrapeResult(error="Invalid stored dates.")
            self.storage.apply_poll_result(row["id"], result, row["drive_minutes"], row["drive_km"])
            return False, result

        result = self.registry.scrape(
            row["url"],
            check_in,
            check_out,
            row["guests"],
            adapter_id=row["adapter_id"],
            scope_id=row["scope_id"],
        )
        self._page_answer(row["url"], check_in, check_out, row["guests"], result)
        if result.read_failed:  # the site did not answer: keep everything as the last good read left it
            return False, result
        if result.fallback_failed:
            keep_last_known(result, row)
        drive_minutes, drive_km = self._drive_for_scope(row["scope_id"], result, row)
        if deleted():
            return False, result
        changed = self.storage.apply_poll_result(row["id"], result, drive_minutes, drive_km)
        self.record_page_facts(row["scope_id"], row["id"], result, deleted)
        return changed, result

    def poll_all(self, scope_id: str | None = None) -> list[tuple[object, bool, ScrapeResult]]:
        """Every group's rentals, or only scope_id's (a manual check must not use up other groups' news)."""
        outcomes = []
        rows = self.storage.list_all_active_listings() if scope_id is None else self.storage.list_listings(scope_id)
        for row in rows:
            try:
                outcomes.extend(self.poll_targets(row))
            except Exception:
                logger.exception("Failed polling listing %s", row["label"])
        if scope_id is None:
            self.storage.set_poll_state("last_poll_at", datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"))
        return outcomes

    def initial_scrape(
        self,
        scope_id: str,
        url: str,
        adapter_id: str,
        check_in: date,
        check_out: date,
        guests: int,
    ) -> tuple[ScrapeResult, int | None, float | None]:
        result = self.registry.scrape(url, check_in, check_out, guests, adapter_id=adapter_id, scope_id=scope_id)
        self._page_answer(url, check_in, check_out, guests, result)
        drive_minutes, drive_km = self._drive_for_scope(scope_id, result, None)
        return result, drive_minutes, drive_km

    def _page_answer(self, url, check_in, check_out, guests, result: ScrapeResult) -> None:
        """A site only a browser can read: price and availability from its stored answer (browser_sites)."""
        browser_sites.apply_answer(self.storage, url, check_in, check_out, int(guests), result,
                                   browser_sites.now())

    def stays_of(self, row) -> list[tuple[date, date, int]]:
        """(check-in, check-out, guests) of every check of this listing: its trips' dates, else its own."""
        with self.storage._connect() as conn:
            trips_on = trip_store.has_trips(conn, row["scope_id"])
        targets = trip_planner.check_targets(self.storage, row["scope_id"], row, self.today()) if trips_on else []
        if targets and any(t.trip_id is not None for t in targets):
            return [(t.start, t.end, int(t.guests)) for t in targets]
        check_in, check_out = parse_date(row["check_in"]), parse_date(row["check_out"])
        if check_in is None or check_out is None:
            return []
        return [(check_in, check_out, int(row["guests"]))]

    def _drive_for_scope(self, scope_id: str, result: ScrapeResult, row) -> tuple[int | None, float | None]:
        if result.lat is None or result.lon is None:
            if row is not None and row["drive_minutes"] is not None:
                return row["drive_minutes"], row["drive_km"]
            return None, None
        origin_name, origin_lat, origin_lon = self.storage.get_drive_origin(scope_id)
        del origin_name
        return driving_time_minutes(origin_lat, origin_lon, result.lat, result.lon)


def _same_stay(row, target) -> bool:
    return (str(row["check_in"]) == target.start.isoformat() and str(row["check_out"]) == target.end.isoformat()
            and int(row["guests"]) == int(target.guests))


def keep_last_known(result: ScrapeResult, row) -> None:
    """Fallback failed: fill empty fields from the stored row so a sleeping Mac mini doesn't look like a price change."""
    for name in TRACKED_FIELDS:
        if getattr(result, name) is None and name in row.keys() and row[name] is not None:
            value = row[name]
            if name in ("available", "pets_allowed"):
                value = bool(value)
            setattr(result, name, value)


def load_custom_hosts(storage: Storage, registry: ScraperRegistry) -> None:
    for row in storage.list_all_custom_hosts():
        registry.register_host(row["host_pattern"], row["adapter_id"], scope_id=row["scope_id"])
