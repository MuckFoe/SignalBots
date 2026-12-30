"""Spec 015: page-reading tiers. Storage part: the `reads` ledger and `site_state`."""

import dataclasses
import os
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

import page_reader_client
import page_tiers
from storage import Storage

UTC = timezone.utc
BERLIN = ZoneInfo("Europe/Berlin")
SITE = "fewo-direkt.de"


def berlin(y, m, d, hh=12, mm=0):
    return datetime(y, m, d, hh, mm, tzinfo=BERLIN)


class StorageReadsTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self._tmp.name) / "rentals.db")
        self.storage = Storage(self.db_path)

    def tearDown(self):
        self._tmp.cleanup()

    # FR10
    def test_written_row_reads_back(self):
        at = berlin(2026, 12, 30, 10, 0)
        not_before = berlin(2026, 12, 30, 12, 0)
        self.storage.add_read(
            at, SITE, outcome="postponed", listing_id=7, check_in="2027-02-01",
            nights=3, tier=2, loaded=False, not_before=not_before, on_demand=True,
        )
        rows = self.storage.list_reads(SITE)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["at"], at.astimezone(UTC).isoformat())
        self.assertEqual(row["site"], SITE)
        self.assertEqual(row["listing_id"], 7)
        self.assertEqual(row["check_in"], "2027-02-01")
        self.assertEqual(row["nights"], 3)
        self.assertEqual(row["tier"], 2)
        self.assertEqual(row["loaded"], 0)
        self.assertEqual(row["outcome"], "postponed")
        self.assertEqual(row["not_before"], not_before.astimezone(UTC).isoformat())
        self.assertEqual(row["on_demand"], 1)

    def test_read_with_nothing_tried_has_null_tier(self):
        self.storage.add_read(berlin(2026, 12, 30), SITE, outcome="paused")
        row = self.storage.list_reads(SITE)[0]
        self.assertIsNone(row["tier"])
        self.assertIsNone(row["not_before"])

    def test_list_reads_since(self):
        self.storage.add_read(berlin(2026, 12, 28), SITE, outcome="answered", tier=1)
        self.storage.add_read(berlin(2026, 12, 30), SITE, outcome="answered", tier=1)
        self.storage.add_read(berlin(2026, 12, 30), "other.de", outcome="answered", tier=1)
        self.assertEqual(len(self.storage.list_reads(SITE, since=berlin(2026, 12, 29))), 1)
        self.assertEqual(len(self.storage.list_reads()), 3)

    def test_site_state_defaults_and_updates(self):
        state = self.storage.get_site_state(SITE)
        self.assertEqual(
            state,
            {"site": SITE, "tier3_until": None, "stopped_day": None,
             "paused_at": None, "paused_note": None, "resumed_at": None},
        )
        until = berlin(2027, 1, 6, 10, 0)
        self.storage.update_site_state(SITE, tier3_until=until.astimezone(UTC).isoformat())
        self.storage.update_site_state(SITE, stopped_day="2026-12-30")
        state = self.storage.get_site_state(SITE)
        self.assertEqual(state["tier3_until"], until.astimezone(UTC).isoformat())
        self.assertEqual(state["stopped_day"], "2026-12-30")
        self.storage.update_site_state(SITE, stopped_day=None)
        self.assertIsNone(self.storage.get_site_state(SITE)["stopped_day"])
        self.assertIsNotNone(self.storage.get_site_state(SITE)["tier3_until"])

    def test_update_site_state_rejects_unknown_field(self):
        with self.assertRaises(ValueError):
            self.storage.update_site_state(SITE, bogus="x")

    def test_last_load_at_per_site_and_tier(self):
        self.assertIsNone(self.storage.last_load_at(SITE, 2))
        self.storage.add_read(berlin(2026, 12, 30, 8), SITE, outcome="answered", tier=2, loaded=True)
        self.storage.add_read(berlin(2026, 12, 30, 9), SITE, outcome="answered", tier=3, loaded=True)
        self.storage.add_read(berlin(2026, 12, 30, 11), SITE, outcome="postponed", tier=2, loaded=False)
        self.storage.add_read(berlin(2026, 12, 30, 12), "other.de", outcome="answered", tier=2, loaded=True)
        self.assertEqual(self.storage.last_load_at(SITE, 2), berlin(2026, 12, 30, 8).astimezone(UTC))
        self.assertEqual(self.storage.last_load_at(SITE, 3), berlin(2026, 12, 30, 9).astimezone(UTC))

    def test_count_loads_per_berlin_day(self):
        day = date(2026, 12, 30)
        # 00:30 Berlin on the 30th is 23:30 UTC on the 29th: counts for the 30th.
        self.storage.add_read(berlin(2026, 12, 30, 0, 30), SITE, outcome="answered", tier=3, loaded=True)
        self.storage.add_read(berlin(2026, 12, 30, 23, 30), SITE, outcome="refused", tier=3, loaded=True)
        self.storage.add_read(berlin(2026, 12, 31, 0, 10), SITE, outcome="answered", tier=3, loaded=True)
        self.storage.add_read(berlin(2026, 12, 29, 23, 50), SITE, outcome="answered", tier=3, loaded=True)
        self.storage.add_read(berlin(2026, 12, 30, 10), SITE, outcome="postponed", tier=3, loaded=False)
        self.storage.add_read(berlin(2026, 12, 30, 10), SITE, outcome="answered", tier=2, loaded=True)
        self.storage.add_read(berlin(2026, 12, 30, 10), "other.de", outcome="answered", tier=3, loaded=True)
        self.assertEqual(self.storage.count_loads(SITE, 3, day), 2)
        self.assertEqual(self.storage.count_loads(SITE, 2, day), 1)
        self.assertEqual(self.storage.count_loads(SITE, 3, date(2026, 12, 31)), 1)

    def test_count_loads_on_summer_time_day(self):
        # Berlin is UTC+2 in summer: 01:30 Berlin on 1 July is 23:30 UTC on 30 June.
        self.storage.add_read(berlin(2027, 7, 1, 1, 30), SITE, outcome="answered", tier=3, loaded=True)
        self.assertEqual(self.storage.count_loads(SITE, 3, date(2027, 7, 1)), 1)
        self.assertEqual(self.storage.count_loads(SITE, 3, date(2027, 6, 30)), 0)

    def test_refused_tier3_days_since(self):
        s = self.storage
        s.add_read(berlin(2026, 12, 20, 14), SITE, outcome="refused", tier=3, loaded=True)
        s.add_read(berlin(2026, 12, 24, 0, 30), SITE, outcome="refused", tier=3, loaded=True)
        s.add_read(berlin(2026, 12, 24, 14), SITE, outcome="refused", tier=3, loaded=True)
        s.add_read(berlin(2026, 12, 26, 14), SITE, outcome="refused", tier=2, loaded=True)
        s.add_read(berlin(2026, 12, 27, 14), SITE, outcome="answered", tier=3, loaded=True)
        s.add_read(berlin(2026, 12, 28, 14), "other.de", outcome="refused", tier=3, loaded=True)
        s.add_read(berlin(2026, 12, 29, 23, 30), SITE, outcome="refused", tier=3, loaded=True)
        days = s.refused_tier3_days(SITE, since=berlin(2026, 12, 23))
        self.assertEqual(days, [date(2026, 12, 24), date(2026, 12, 29)])

    # NFR "Home connection": caps hold across restarts.
    def test_counts_survive_a_new_storage(self):
        day = date(2026, 12, 30)
        for hour in (8, 10, 12):
            self.storage.add_read(berlin(2026, 12, 30, hour), SITE, outcome="answered", tier=3, loaded=True)
        self.storage.add_read(berlin(2026, 12, 30, 14), SITE, outcome="failed", tier=3, loaded=False)
        self.storage.add_read(berlin(2026, 12, 30, 9), SITE, outcome="answered", tier=2, loaded=True)
        self.storage.update_site_state(SITE, stopped_day="2026-12-30")
        before = (
            self.storage.count_loads(SITE, 3, day),
            self.storage.last_load_at(SITE, 3),
            self.storage.last_load_at(SITE, 2),
        )
        reopened = Storage(self.db_path)
        after = (
            reopened.count_loads(SITE, 3, day),
            reopened.last_load_at(SITE, 3),
            reopened.last_load_at(SITE, 2),
        )
        self.assertEqual(before, after)
        self.assertEqual(after[0], 3)
        self.assertEqual(after[1], berlin(2026, 12, 30, 12).astimezone(UTC))
        self.assertEqual(reopened.get_site_state(SITE)["stopped_day"], "2026-12-30")

    def test_prune_keeps_30_days(self):
        now = berlin(2026, 12, 30, 12)
        self.storage.add_read(now - timedelta(days=31), SITE, outcome="answered", tier=1, loaded=True)
        self.storage.add_read(now - timedelta(days=29), SITE, outcome="answered", tier=1, loaded=True)
        removed = self.storage.prune_reads(now)
        self.assertEqual(removed, 1)
        rows = self.storage.list_reads(SITE)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["at"], (now - timedelta(days=29)).astimezone(UTC).isoformat())

    def test_index_exists_and_no_page_loads_table(self):
        import sqlite3
        with sqlite3.connect(self.db_path) as conn:
            names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master")}
        self.assertIn("reads", names)
        self.assertIn("site_state", names)
        self.assertIn("reads_site_at", names)
        self.assertNotIn("page_loads", names)


class PlanCheckTest(unittest.TestCase):
    """Task 6: plan_check and next_slot (FR1, FR2, FR6, FR7, FR8)."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self._tmp.name) / "rentals.db")
        self.storage = Storage(self.db_path)

    def tearDown(self):
        self._tmp.cleanup()

    def load(self, at, tier, storage=None):
        (storage or self.storage).add_read(at, SITE, outcome="answered", tier=tier, loaded=True)

    def tier3_running(self, now):
        self.storage.update_site_state(
            SITE, tier3_until=(now + timedelta(days=3)).astimezone(UTC).isoformat()
        )

    # FR1
    def test_api_site_uses_api(self):
        plan = page_tiers.plan_check(self.storage, SITE, True, berlin(2026, 12, 30, 10))
        self.assertEqual(plan, page_tiers.Plan("api", None))

    def test_api_wins_over_stopped_day_and_tier3(self):
        now = berlin(2026, 12, 30, 10)
        self.tier3_running(now)
        self.storage.update_site_state(SITE, stopped_day="2026-12-30")
        self.assertEqual(page_tiers.plan_check(self.storage, SITE, True, now).action, "api")

    # FR12: paused comes first, even before the API.
    def test_paused_site_is_paused(self):
        self.storage.update_site_state(SITE, paused_at=berlin(2026, 12, 29).astimezone(UTC).isoformat())
        plan = page_tiers.plan_check(self.storage, SITE, True, berlin(2026, 12, 30, 10))
        self.assertEqual(plan, page_tiers.Plan("paused", None))

    # FR2
    def test_no_state_means_ordinary(self):
        plan = page_tiers.plan_check(self.storage, SITE, False, berlin(2026, 12, 30, 10))
        self.assertEqual(plan, page_tiers.Plan("ordinary", None))

    def test_tier3_period_over_means_ordinary(self):
        now = berlin(2026, 12, 30, 10)
        self.storage.update_site_state(SITE, tier3_until=(now - timedelta(minutes=1)).astimezone(UTC).isoformat())
        self.assertEqual(page_tiers.plan_check(self.storage, SITE, False, now).action, "ordinary")

    # FR7
    def test_ordinary_waits_an_hour_after_last_load(self):
        self.load(berlin(2026, 12, 30, 10, 0), tier=2)
        plan = page_tiers.plan_check(self.storage, SITE, False, berlin(2026, 12, 30, 10, 20))
        self.assertEqual(plan.action, "wait")
        self.assertEqual(plan.not_before, berlin(2026, 12, 30, 11, 0))

    def test_ordinary_allowed_after_an_hour(self):
        self.load(berlin(2026, 12, 30, 10, 0), tier=2)
        plan = page_tiers.plan_check(self.storage, SITE, False, berlin(2026, 12, 30, 11, 0))
        self.assertEqual(plan, page_tiers.Plan("ordinary", None))

    def test_tier3_loads_do_not_count_for_ordinary(self):
        self.load(berlin(2026, 12, 30, 10, 0), tier=3)
        plan = page_tiers.plan_check(self.storage, SITE, False, berlin(2026, 12, 30, 10, 20))
        self.assertEqual(plan.action, "ordinary")

    # FR8
    def test_last_resort_when_period_running(self):
        now = berlin(2026, 12, 30, 10)
        self.tier3_running(now)
        self.assertEqual(page_tiers.plan_check(self.storage, SITE, False, now), page_tiers.Plan("last_resort", None))

    def test_seventh_last_resort_load_moves_to_next_day(self):
        now = berlin(2026, 12, 30, 21, 0)
        self.tier3_running(now)
        for hour in (7, 9, 11, 13, 15, 17):
            self.load(berlin(2026, 12, 30, hour), tier=3)
        expected = berlin(2026, 12, 31, 7, 0)
        plan = page_tiers.plan_check(self.storage, SITE, False, now)
        self.assertEqual(plan.action, "wait")
        self.assertEqual(plan.not_before, expected)
        reopened = Storage(self.db_path)
        self.assertEqual(page_tiers.plan_check(reopened, SITE, False, now), plan)
        self.assertEqual(page_tiers.next_slot(reopened, SITE, now), expected)

    def test_second_last_resort_load_two_hours_later(self):
        now = berlin(2026, 12, 30, 8, 30)
        self.tier3_running(now)
        self.load(berlin(2026, 12, 30, 8, 0), tier=3)
        plan = page_tiers.plan_check(self.storage, SITE, False, now)
        self.assertEqual(plan, page_tiers.Plan("wait", berlin(2026, 12, 30, 10, 0)))
        reopened = Storage(self.db_path)
        self.assertEqual(page_tiers.plan_check(reopened, SITE, False, now), plan)
        self.assertEqual(
            page_tiers.plan_check(reopened, SITE, False, berlin(2026, 12, 30, 10, 0)).action, "last_resort"
        )

    def test_last_resort_cap_counts_berlin_day_only(self):
        now = berlin(2026, 12, 31, 7, 0)
        self.tier3_running(now)
        for hour in (7, 9, 11, 13, 15, 17):
            self.load(berlin(2026, 12, 30, hour), tier=3)
        self.assertEqual(page_tiers.plan_check(self.storage, SITE, False, now).action, "last_resort")

    # FR6
    def test_stopped_today_waits_until_next_morning(self):
        now = berlin(2026, 12, 30, 10)
        self.tier3_running(now)
        self.storage.update_site_state(SITE, stopped_day="2026-12-30")
        plan = page_tiers.plan_check(self.storage, SITE, False, now)
        self.assertEqual(plan, page_tiers.Plan("wait", berlin(2026, 12, 31, 7, 0)))
        self.assertEqual(page_tiers.next_slot(self.storage, SITE, now), berlin(2026, 12, 31, 7, 0))

    def test_stopped_yesterday_does_not_stop_today(self):
        now = berlin(2026, 12, 31, 7, 0)
        self.tier3_running(now)
        self.storage.update_site_state(SITE, stopped_day="2026-12-30")
        self.assertEqual(page_tiers.plan_check(self.storage, SITE, False, now).action, "last_resort")

    def test_stopped_just_after_midnight_utc_is_berlin_day(self):
        # 00:30 Berlin on the 31st is still the 30th in UTC: the stop of the 30th no longer applies.
        now = berlin(2026, 12, 31, 0, 30)
        self.storage.update_site_state(SITE, stopped_day="2026-12-30")
        self.assertEqual(page_tiers.plan_check(self.storage, SITE, False, now).action, "ordinary")

    # next_slot and the 07:00-23:00 window
    def test_next_slot_now_when_free(self):
        now = berlin(2026, 12, 30, 10)
        self.assertEqual(page_tiers.next_slot(self.storage, SITE, now), now)

    def test_next_slot_ordinary_gap(self):
        self.load(berlin(2026, 12, 30, 10, 0), tier=2)
        self.assertEqual(
            page_tiers.next_slot(self.storage, SITE, berlin(2026, 12, 30, 10, 20)), berlin(2026, 12, 30, 11, 0)
        )

    def test_next_slot_uses_current_tier(self):
        now = berlin(2026, 12, 30, 9, 0)
        self.tier3_running(now)
        self.load(berlin(2026, 12, 30, 8, 30), tier=2)
        self.load(berlin(2026, 12, 30, 8, 0), tier=3)
        self.assertEqual(page_tiers.next_slot(self.storage, SITE, now), berlin(2026, 12, 30, 10, 0))

    def test_slot_after_23_moves_to_next_morning(self):
        self.load(berlin(2026, 12, 30, 22, 30), tier=2)
        now = berlin(2026, 12, 30, 22, 40)
        expected = berlin(2026, 12, 31, 7, 0)
        self.assertEqual(page_tiers.next_slot(self.storage, SITE, now), expected)
        self.assertEqual(page_tiers.plan_check(self.storage, SITE, False, now), page_tiers.Plan("wait", expected))

    def test_slot_at_23_stays(self):
        self.load(berlin(2026, 12, 30, 22, 0), tier=2)
        self.assertEqual(
            page_tiers.next_slot(self.storage, SITE, berlin(2026, 12, 30, 22, 10)), berlin(2026, 12, 30, 23, 0)
        )

    def test_slot_before_7_moves_to_7(self):
        self.assertEqual(
            page_tiers.next_slot(self.storage, SITE, berlin(2026, 12, 30, 5, 0)), berlin(2026, 12, 30, 7, 0)
        )

    def test_slot_late_at_night_moves_to_next_morning(self):
        self.assertEqual(
            page_tiers.next_slot(self.storage, SITE, berlin(2026, 12, 30, 23, 30)), berlin(2026, 12, 31, 7, 0)
        )

    def test_next_morning_on_clock_change(self):
        # 28 March 2027 starts summer time: 07:00 Berlin is 05:00 UTC.
        now = berlin(2027, 3, 27, 12)
        self.storage.update_site_state(SITE, stopped_day="2027-03-27")
        slot = page_tiers.next_slot(self.storage, SITE, now)
        self.assertEqual(slot, datetime(2027, 3, 28, 5, 0, tzinfo=UTC))
        self.assertEqual(slot.astimezone(BERLIN).hour, 7)


LISTING = {"id": 7, "url": "https://www.fewo-direkt.de/ferienwohnung/123", "guests": 4}
CHECK_IN = date(2027, 10, 2)
NIGHTS = 7
FREE = page_tiers.StayAnswer("free", "answered", total_price=9984.0, currency="EUR")


class FakeApi:
    def __init__(self, answer=FREE, error=None):
        self.answer, self.error, self.calls = answer, error, []

    def read(self, url, check_in, nights, guests):
        self.calls.append((url, check_in, nights, guests))
        if self.error:
            raise self.error
        return self.answer


class FakeAdapter:
    site = SITE

    def __init__(self, api_reader=None, answer=FREE):
        self.api_reader = api_reader
        self.answer = answer
        self.texts = []

    def page_request(self, url, check_in, nights, guests):
        return f"{url}?chkin={check_in.isoformat()}&nights={nights}&adults={guests}", ["verfügbar"]

    def read_text(self, text, check_in, nights):
        self.texts.append(text)
        return self.answer


class FakeLoad:
    def __init__(self, *results):
        self.results = list(results) or [page_reader_client.LoadResult("ok", "Deine Daten sind verfügbar", None)]
        self.calls = []

    def __call__(self, url, wait_for, browser, timeout=25):
        self.calls.append({"url": url, "wait_for": wait_for, "browser": browser})
        result = self.results[0] if len(self.results) == 1 else self.results.pop(0)
        return result


OK = page_reader_client.LoadResult("ok", "Deine Daten sind verfügbar", None)
REFUSED = page_reader_client.LoadResult("refused", "", None)
ERROR = page_reader_client.LoadResult("error", "HTTP 500", None)


class ReadStayTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.storage = Storage(str(Path(self._tmp.name) / "rentals.db"))

    def tearDown(self):
        self._tmp.cleanup()

    def read(self, adapter, now, load, on_demand=False):
        return page_tiers.read_stay(
            self.storage, adapter, LISTING, CHECK_IN, NIGHTS, now, on_demand=on_demand, load=load,
        )

    def rows(self):
        return self.storage.list_reads(SITE)

    def assert_one_new_row(self, before):
        self.assertEqual(len(self.rows()), before + 1)
        return self.rows()[-1]

    # AC1
    def test_api_answers_and_reader_is_not_called(self):
        api, load = FakeApi(), FakeLoad()
        answer = self.read(FakeAdapter(api_reader=api), berlin(2026, 12, 30, 2, 0), load)
        self.assertEqual(answer, FREE)
        self.assertEqual(api.calls, [(LISTING["url"], CHECK_IN, NIGHTS, 4)])
        self.assertEqual(load.calls, [])
        row = self.assert_one_new_row(0)
        self.assertEqual((row["tier"], row["loaded"], row["outcome"]), (1, 0, "answered"))

    # AC3
    def test_api_error_fails_without_browser_and_api_is_used_next_time(self):
        api, load = FakeApi(error=RuntimeError("500")), FakeLoad()
        adapter = FakeAdapter(api_reader=api)
        with self.assertLogs("page_tiers", level="WARNING"):
            answer = self.read(adapter, berlin(2026, 12, 30, 10, 0), load)
        self.assertEqual((answer.state, answer.outcome), ("unknown", "failed"))
        self.assertEqual(load.calls, [])
        row = self.assert_one_new_row(0)
        self.assertEqual((row["tier"], row["loaded"], row["outcome"]), (1, 0, "failed"))
        api.error = None
        self.assertEqual(self.read(adapter, berlin(2026, 12, 30, 10, 5), load), FREE)
        self.assertEqual(len(api.calls), 2)
        self.assertEqual(load.calls, [])
        self.assert_one_new_row(1)

    def test_api_without_answer_fails(self):
        load = FakeLoad()
        answer = self.read(FakeAdapter(api_reader=FakeApi(answer=None)), berlin(2026, 12, 30, 10, 0), load)
        self.assertEqual(answer.outcome, "failed")
        self.assertEqual(load.calls, [])

    # AC2
    def test_ordinary_load_answers_from_page(self):
        adapter, load = FakeAdapter(), FakeLoad(OK)
        now = berlin(2026, 12, 30, 10, 0)
        answer = self.read(adapter, now, load, on_demand=True)
        self.assertEqual(answer, FREE)
        self.assertEqual(len(load.calls), 1)
        call = load.calls[0]
        self.assertEqual(call["browser"], "ordinary")
        self.assertEqual(call["url"], f"{LISTING['url']}?chkin=2027-10-02&nights=7&adults=4")
        self.assertEqual(call["wait_for"], ["verfügbar"])
        self.assertEqual(adapter.texts, ["Deine Daten sind verfügbar"])
        row = self.assert_one_new_row(0)
        self.assertEqual(row["at"], now.astimezone(UTC).isoformat())
        self.assertEqual((row["listing_id"], row["check_in"], row["nights"]), (7, "2027-10-02", 7))
        self.assertEqual((row["tier"], row["loaded"], row["outcome"], row["on_demand"]), (2, 1, "answered", 1))

    def test_unclear_page_is_recorded_as_unclear(self):
        unclear = page_tiers.StayAnswer("unknown", "unclear")
        answer = self.read(FakeAdapter(answer=unclear), berlin(2026, 12, 30, 10, 0), FakeLoad(OK))
        self.assertEqual(answer, unclear)
        self.assertEqual(self.rows()[-1]["outcome"], "unclear")

    def test_reader_error_is_failed(self):
        answer = self.read(FakeAdapter(), berlin(2026, 12, 30, 10, 0), FakeLoad(ERROR))
        self.assertEqual((answer.state, answer.outcome), ("unknown", "failed"))
        row = self.assert_one_new_row(0)
        self.assertEqual((row["tier"], row["outcome"]), (2, "failed"))

    # AC4
    def test_ordinary_refusal_switches_to_last_resort_for_seven_days(self):
        adapter, load = FakeAdapter(), FakeLoad(REFUSED)
        refused_at = berlin(2026, 12, 30, 10, 0)
        answer = self.read(adapter, refused_at, load)
        self.assertEqual((answer.state, answer.outcome), ("unknown", "refused"))
        self.assertEqual(len(load.calls), 1)
        row = self.assert_one_new_row(0)
        self.assertEqual((row["tier"], row["loaded"], row["outcome"]), (2, 1, "refused"))
        until = datetime.fromisoformat(self.storage.get_site_state(SITE)["tier3_until"])
        self.assertEqual(until, (refused_at + timedelta(days=7)).astimezone(UTC))

        load = FakeLoad(OK)
        self.read(adapter, berlin(2026, 12, 30, 12, 0), load)
        self.read(adapter, berlin(2027, 1, 5, 12, 0), load)
        self.assertEqual([c["browser"] for c in load.calls], ["last_resort", "last_resort"])
        self.assertEqual([r["tier"] for r in self.rows()[1:]], [3, 3])

    def test_last_resort_refusal_is_recorded(self):
        self.storage.update_site_state(
            SITE, tier3_until=(berlin(2026, 12, 30, 10, 0) + timedelta(days=7)).astimezone(UTC).isoformat())
        answer = self.read(FakeAdapter(), berlin(2026, 12, 30, 12, 0), FakeLoad(REFUSED))
        self.assertEqual(answer.outcome, "refused")
        row = self.assert_one_new_row(0)
        self.assertEqual((row["tier"], row["loaded"], row["outcome"]), (3, 1, "refused"))

    # AC5
    def test_after_seven_days_ordinary_again_and_new_refusal_restarts(self):
        adapter = FakeAdapter()
        self.read(adapter, berlin(2026, 12, 30, 10, 0), FakeLoad(REFUSED))
        day8 = berlin(2027, 1, 6, 10, 30)
        load = FakeLoad(OK)
        self.assertEqual(self.read(adapter, day8, load), FREE)
        self.assertEqual(load.calls[0]["browser"], "ordinary")
        self.assertIsNone(self.storage.get_site_state(SITE)["tier3_until"])

        refused_at = berlin(2027, 1, 6, 11, 30)
        load = FakeLoad(REFUSED)
        self.assertEqual(self.read(adapter, refused_at, load).outcome, "refused")
        self.assertEqual(load.calls[0]["browser"], "ordinary")
        until = datetime.fromisoformat(self.storage.get_site_state(SITE)["tier3_until"])
        self.assertEqual(until, (refused_at + timedelta(days=7)).astimezone(UTC))
        load = FakeLoad(OK)
        self.read(adapter, berlin(2027, 1, 6, 13, 0), load)
        self.assertEqual(load.calls[0]["browser"], "last_resort")

    # AC7
    def test_check_inside_ordinary_gap_is_postponed(self):
        adapter = FakeAdapter()
        self.read(adapter, berlin(2026, 12, 30, 10, 0), FakeLoad(OK))
        load = FakeLoad(OK)
        answer = self.read(adapter, berlin(2026, 12, 30, 10, 20), load)
        self.assertEqual((answer.state, answer.outcome), ("unknown", "postponed"))
        self.assertEqual(answer.not_before, berlin(2026, 12, 30, 11, 0).astimezone(UTC))
        self.assertEqual(load.calls, [])
        row = self.assert_one_new_row(1)
        self.assertEqual((row["tier"], row["loaded"], row["outcome"]), (None, 0, "postponed"))
        self.assertEqual(row["not_before"], berlin(2026, 12, 30, 11, 0).astimezone(UTC).isoformat())

    def test_reader_cap_is_postponed(self):
        next_at = berlin(2026, 12, 30, 11, 0).astimezone(UTC)
        load = FakeLoad(page_reader_client.LoadResult("capped", "", next_at))
        answer = self.read(FakeAdapter(), berlin(2026, 12, 30, 10, 0), load)
        self.assertEqual((answer.outcome, answer.not_before), ("postponed", next_at))
        self.assertEqual(len(load.calls), 1)
        row = self.assert_one_new_row(0)
        self.assertEqual((row["tier"], row["loaded"], row["outcome"]), (2, 0, "postponed"))
        self.assertEqual(row["not_before"], next_at.isoformat())
        self.assertIsNone(self.storage.get_site_state(SITE)["tier3_until"])

    def test_reader_cap_without_time_uses_next_slot(self):
        now = berlin(2026, 12, 30, 10, 0)
        answer = self.read(FakeAdapter(), now, FakeLoad(page_reader_client.LoadResult("capped", "", None)))
        self.assertEqual(answer.outcome, "postponed")
        self.assertIsNotNone(answer.not_before)
        self.assertGreaterEqual(answer.not_before, now)

    def test_stopped_day_is_postponed_to_next_morning(self):
        self.storage.update_site_state(SITE, stopped_day="2026-12-30")
        load = FakeLoad(OK)
        answer = self.read(FakeAdapter(), berlin(2026, 12, 30, 15, 0), load)
        self.assertEqual(answer.outcome, "postponed")
        self.assertEqual(answer.not_before, berlin(2026, 12, 31, 7, 0).astimezone(UTC))
        self.assertEqual(load.calls, [])

    # FR12
    def test_paused_site_records_paused_and_loads_nothing(self):
        self.storage.update_site_state(SITE, paused_at=berlin(2026, 12, 29).astimezone(UTC).isoformat())
        api, load = FakeApi(), FakeLoad(OK)
        for adapter in (FakeAdapter(), FakeAdapter(api_reader=api)):
            answer = self.read(adapter, berlin(2026, 12, 30, 10, 0), load)
            self.assertEqual((answer.state, answer.outcome, answer.not_before), ("unknown", "paused", None))
        self.assertEqual(load.calls, [])
        self.assertEqual(api.calls, [])
        self.assertEqual([(r["tier"], r["loaded"], r["outcome"]) for r in self.rows()],
                         [(None, 0, "paused"), (None, 0, "paused")])

    # AC14 / FR14
    def test_api_and_last_resort_give_equal_answers(self):
        from_api = self.read(FakeAdapter(api_reader=FakeApi(answer=FREE)), berlin(2026, 12, 30, 9, 0), FakeLoad())
        self.storage.update_site_state(
            SITE, tier3_until=(berlin(2026, 12, 30, 9, 0) + timedelta(days=7)).astimezone(UTC).isoformat())
        load = FakeLoad(OK)
        from_page = self.read(FakeAdapter(answer=page_tiers.StayAnswer(
            "free", "answered", total_price=9984.0, currency="EUR")), berlin(2026, 12, 30, 10, 0), load)
        self.assertEqual(load.calls[0]["browser"], "last_resort")
        self.assertEqual(from_api, from_page)
        fields = {f.name for f in dataclasses.fields(page_tiers.StayAnswer)}
        self.assertFalse({name for name in fields if "tier" in name or "browser" in name})

    def test_default_load_is_the_reader_client(self):
        import inspect
        self.assertIsNone(inspect.signature(page_tiers.read_stay).parameters["load"].default)
        calls = []
        original = page_reader_client.load
        page_reader_client.load = lambda url, wait_for, browser, timeout=25: calls.append(browser) or OK
        try:
            page_tiers.read_stay(self.storage, FakeAdapter(), LISTING, CHECK_IN, NIGHTS, berlin(2026, 12, 30, 10, 0))
        finally:
            page_reader_client.load = original
        self.assertEqual(calls, ["ordinary"])


class FakeSignal:
    def __init__(self):
        self.sent = []

    def send_message(self, number, text):
        self.sent.append((number, text))


OPERATOR = "+491700000000"


class Tier3RefusalTest(unittest.TestCase):
    """Task 8: FR6 day stop, FR11 pause, FR13 resume."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.storage = Storage(str(Path(self._tmp.name) / "rentals.db"))
        self.signal = FakeSignal()
        env = mock.patch.dict(os.environ, {"RENTAL_OPERATOR_NUMBER": OPERATOR})
        env.start()
        self.addCleanup(env.stop)

    def tearDown(self):
        self._tmp.cleanup()

    def read(self, now, load):
        return page_tiers.read_stay(
            self.storage, FakeAdapter(), LISTING, CHECK_IN, NIGHTS, now, load=load, signal_client=self.signal,
        )

    def last_resort_until(self, now):
        self.storage.update_site_state(SITE, tier3_until=(now + timedelta(days=7)).astimezone(UTC).isoformat())

    def state(self):
        return self.storage.get_site_state(SITE)

    # AC6 / FR6
    def test_last_resort_refusal_stops_the_site_for_the_day(self):
        self.last_resort_until(berlin(2026, 12, 30, 8, 0))
        answer = self.read(berlin(2026, 12, 30, 14, 0), FakeLoad(REFUSED))
        self.assertEqual(answer.outcome, "refused")
        self.assertEqual(self.state()["stopped_day"], "2026-12-30")
        load = FakeLoad(OK)
        for hour in (16, 18, 20, 22):
            later = self.read(berlin(2026, 12, 30, hour, 30), load)
            self.assertEqual(later.outcome, "postponed")
            self.assertEqual(later.not_before, berlin(2026, 12, 31, 7, 0).astimezone(UTC))
        self.assertEqual(load.calls, [])
        self.assertEqual(page_tiers.next_slot(self.storage, SITE, berlin(2026, 12, 30, 16, 0)),
                         berlin(2026, 12, 31, 7, 0).astimezone(UTC))
        self.assertEqual(self.signal.sent, [])
        self.assertIsNone(self.state()["paused_at"])

    def test_stopped_day_is_berlin_day(self):
        # 00:30 Berlin on the 31st is still the 30th in UTC.
        self.last_resort_until(berlin(2026, 12, 30, 8, 0))
        self.read(berlin(2026, 12, 31, 0, 30), FakeLoad(REFUSED))
        self.assertEqual(self.state()["stopped_day"], "2026-12-31")

    def test_ordinary_refusal_does_not_stop_the_day(self):
        self.read(berlin(2026, 12, 30, 10, 0), FakeLoad(REFUSED))
        self.assertIsNone(self.state()["stopped_day"])

    def refuse_mon_wed(self):
        self.last_resort_until(berlin(2027, 1, 4, 8, 0))           # Monday
        self.read(berlin(2027, 1, 4, 14, 0), FakeLoad(REFUSED))
        self.read(berlin(2027, 1, 6, 14, 0), FakeLoad(REFUSED))    # Wednesday

    # AC11 / FR11
    def test_two_days_do_not_pause(self):
        self.refuse_mon_wed()
        self.assertIsNone(self.state()["paused_at"])
        self.assertEqual(self.signal.sent, [])

    def test_third_day_within_a_week_pauses_and_tells_the_operator_once(self):
        self.refuse_mon_wed()
        friday = berlin(2027, 1, 8, 14, 0)
        with self.assertLogs("operator_alert", level="WARNING") as logs:
            answer = self.read(friday, FakeLoad(REFUSED))
        self.assertEqual(answer.outcome, "refused")
        state = self.state()
        self.assertEqual(state["paused_at"], friday.astimezone(UTC).isoformat())
        self.assertTrue(state["paused_note"])
        self.assertEqual(len(self.signal.sent), 1)
        number, text = self.signal.sent[0]
        self.assertEqual(number, OPERATOR)
        self.assertIn(SITE, text)
        for day in ("04.01.2027", "06.01.2027", "08.01.2027"):
            self.assertIn(day, text)
        self.assertTrue(any(text in line for line in logs.output))

        # FR12: no loads while paused, and no second message
        load = FakeLoad(REFUSED)
        for day, hour in ((8, 18), (9, 10), (12, 10)):
            later = self.read(berlin(2027, 1, day, hour, 0), load)
            self.assertEqual(later.outcome, "paused")
        self.assertEqual(load.calls, [])
        self.assertEqual(len(self.signal.sent), 1)

    def test_three_days_spread_over_more_than_a_week_do_not_pause(self):
        self.last_resort_until(berlin(2027, 1, 1, 8, 0))
        self.read(berlin(2027, 1, 1, 10, 0), FakeLoad(REFUSED))
        self.read(berlin(2027, 1, 5, 10, 0), FakeLoad(REFUSED))
        self.last_resort_until(berlin(2027, 1, 8, 8, 0))
        self.read(berlin(2027, 1, 8, 11, 0), FakeLoad(REFUSED))   # 1 Jan is more than 7 days ago
        self.assertIsNone(self.state()["paused_at"])
        self.assertEqual(self.signal.sent, [])

    # AC13 / FR13
    def test_resume_reads_with_ordinary_browser_again(self):
        self.refuse_mon_wed()
        self.read(berlin(2027, 1, 8, 14, 0), FakeLoad(REFUSED))
        resumed = berlin(2027, 1, 8, 16, 0)
        page_tiers.resume(self.storage, SITE, resumed)
        state = self.state()
        self.assertIsNone(state["paused_at"])
        self.assertIsNone(state["tier3_until"])
        self.assertIsNone(state["stopped_day"])
        self.assertEqual(state["resumed_at"], resumed.astimezone(UTC).isoformat())
        load = FakeLoad(OK)
        answer = self.read(berlin(2027, 1, 8, 16, 5), load)
        self.assertEqual(answer.outcome, "answered")
        self.assertEqual([c["browser"] for c in load.calls], ["ordinary"])

    def test_one_refusal_after_resume_does_not_pause_again(self):
        self.refuse_mon_wed()
        self.read(berlin(2027, 1, 8, 10, 0), FakeLoad(REFUSED))
        page_tiers.resume(self.storage, SITE, berlin(2027, 1, 8, 12, 0))
        self.read(berlin(2027, 1, 8, 12, 5), FakeLoad(REFUSED))          # ordinary refused: tier 3 from now
        answer = self.read(berlin(2027, 1, 8, 14, 0), FakeLoad(REFUSED))  # tier 3 refused
        self.assertEqual(answer.outcome, "refused")
        self.assertEqual(self.state()["stopped_day"], "2027-01-08")
        self.assertIsNone(self.state()["paused_at"])
        self.assertEqual(len(self.signal.sent), 1)


if __name__ == "__main__":
    unittest.main()
