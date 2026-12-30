"""Spec 015: the operator CLI `reading_admin.py` (FR10, FR13; AC10, AC13)."""

import io
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import page_tiers
import reading_admin
from storage import Storage

UTC = timezone.utc
BERLIN = ZoneInfo("Europe/Berlin")
SITE = "fewo-direkt.de"
OTHER = "other.example"


def berlin(y, m, d, hh=12, mm=0):
    return datetime(y, m, d, hh, mm, tzinfo=BERLIN)


class ReadingAdminBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.storage = Storage(str(Path(self._tmp.name) / "rentals.db"))
        self.now = berlin(2026, 12, 30, 15, 0)
        with self.storage._connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO listings (scope_id, label, url, adapter_id, check_in, check_out)
                VALUES ('scope', 'Seeblick', 'https://www.fewo-direkt.de/x', 'fewo', '2027-02-01', '2027-02-04')
                """
            )
            self.listing_id = cursor.lastrowid
            conn.commit()

    def tearDown(self):
        self._tmp.cleanup()

    def run_cli(self, *argv):
        out = io.StringIO()
        code = reading_admin.main(list(argv), storage=self.storage, now=self.now, out=out)
        return code, out.getvalue()


class LogTest(ReadingAdminBase):
    def add_four(self):
        common = dict(listing_id=self.listing_id, check_in="2027-02-01", nights=3)
        self.storage.add_read(berlin(2026, 12, 30, 8, 5), SITE, "answered", tier=1, **common)
        self.storage.add_read(berlin(2026, 12, 30, 9, 10), SITE, "answered", tier=2, loaded=True, **common)
        self.storage.add_read(berlin(2026, 12, 30, 9, 30), SITE, "postponed", tier=2,
                              not_before=berlin(2026, 12, 30, 10, 10), on_demand=True, **common)
        self.storage.add_read(berlin(2026, 12, 30, 11, 45), SITE, "answered", tier=3, loaded=True, **common)

    # AC10
    def test_log_prints_one_line_per_check_with_time_listing_tier_outcome(self):
        self.add_four()
        code, text = self.run_cli("log")
        self.assertEqual(code, 0)
        lines = text.strip().splitlines()
        self.assertEqual(len(lines), 4)
        for line, (clock, tier) in zip(lines, [("08:05", 1), ("09:10", 2), ("09:30", 2), ("11:45", 3)]):
            self.assertIn(f"2026-12-30 {clock}", line)   # Berlin, not UTC
            self.assertIn("Seeblick", line)
            self.assertIn("2027-02-01", line)
            self.assertIn("3 nights", line)
            self.assertIn(f"tier {tier}", line)
        self.assertIn("answered", lines[0])
        self.assertIn("postponed", lines[2])
        self.assertIn("not before 2026-12-30 10:10", lines[2])
        for i in (0, 1, 3):
            self.assertNotIn("not before", lines[i])

    def test_log_filters_by_site(self):
        self.add_four()
        self.storage.add_read(berlin(2026, 12, 30, 12, 0), OTHER, "refused", tier=2, loaded=True)
        _, text = self.run_cli("log", "--site", OTHER)
        lines = text.strip().splitlines()
        self.assertEqual(len(lines), 1)
        self.assertIn(OTHER, lines[0])
        self.assertIn("refused", lines[0])
        _, text = self.run_cli("log", "--site", SITE)
        self.assertEqual(len(text.strip().splitlines()), 4)

    def test_log_filters_by_days(self):
        self.add_four()
        self.storage.add_read(self.now - timedelta(days=3), SITE, "failed", tier=1)
        _, text = self.run_cli("log", "--days", "1")
        self.assertEqual(len(text.strip().splitlines()), 4)
        _, text = self.run_cli("log", "--days", "5")
        self.assertEqual(len(text.strip().splitlines()), 5)

    def test_row_without_listing_or_tier(self):
        self.storage.add_read(berlin(2026, 12, 30, 9, 0), SITE, "paused")
        _, text = self.run_cli("log")
        line = text.strip()
        self.assertIn("2026-12-30 09:00", line)
        self.assertIn("paused", line)
        self.assertIn("tier -", line)

    def test_empty_log_says_so(self):
        code, text = self.run_cli("log")
        self.assertEqual(code, 0)
        self.assertIn("No checks", text)


class StatusResumeTest(ReadingAdminBase):
    def test_status_ordinary_with_loads_today(self):
        self.storage.add_read(berlin(2026, 12, 30, 9, 0), SITE, "answered", tier=2, loaded=True)
        self.storage.add_read(berlin(2026, 12, 30, 11, 0), SITE, "answered", tier=2, loaded=True)
        self.storage.add_read(berlin(2026, 12, 29, 11, 0), SITE, "answered", tier=2, loaded=True)
        _, text = self.run_cli("status")
        self.assertIn(SITE, text)
        self.assertIn("tier 2 (ordinary)", text)
        self.assertIn("tier 2: 2", text)
        self.assertIn("tier 3: 0", text)
        self.assertNotIn("PAUSED", text)
        self.assertNotIn("stopped", text)

    def test_status_last_resort_shows_until_in_berlin(self):
        until = berlin(2027, 1, 5, 10, 0)
        self.storage.update_site_state(SITE, tier3_until=until.astimezone(UTC).isoformat())
        self.storage.update_site_state(SITE, stopped_day="2026-12-30")
        _, text = self.run_cli("status")
        self.assertIn("tier 3 (last resort) until 2027-01-05 10:00", text)
        self.assertIn("stopped for today", text)

    def test_status_with_no_sites(self):
        _, text = self.run_cli("status")
        self.assertIn("No sites", text)

    # AC13
    def test_resume_unpauses_and_status_shows_ordinary(self):
        self.storage.update_site_state(
            SITE, paused_at=berlin(2026, 12, 29, 14, 0).astimezone(UTC).isoformat(),
            paused_note="refused on 3 days",
            tier3_until=berlin(2027, 1, 2, 10, 0).astimezone(UTC).isoformat(),
            stopped_day="2026-12-29",
        )
        _, before = self.run_cli("status")
        self.assertIn("PAUSED since 2026-12-29 14:00", before)
        code, text = self.run_cli("resume", SITE)
        self.assertEqual(code, 0)
        self.assertIn(SITE, text)
        state = self.storage.get_site_state(SITE)
        self.assertIsNone(state["paused_at"])
        self.assertIsNotNone(state["resumed_at"])
        _, after = self.run_cli("status")
        self.assertNotIn("PAUSED", after)
        self.assertIn("tier 2 (ordinary)", after)
        self.assertEqual(page_tiers.plan_check(self.storage, SITE, False, self.now).action, "ordinary")

    def test_unknown_command_fails(self):
        out = io.StringIO()
        with self.assertRaises(SystemExit):
            reading_admin.main(["nonsense"], storage=self.storage, now=self.now, out=out)


if __name__ == "__main__":
    unittest.main()
