"""Spec 011 task 5: rough watches, calendars and stay changes in storage (watch_store)."""
from __future__ import annotations

import sqlite3
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path

from scrape_types import ScrapeResult
from storage import Storage

URL = "https://www.fewo-direkt.de/ferienwohnung-ferienhaus/p11203372"
OTHER = "https://www.fewo-direkt.de/ferienwohnung-ferienhaus/p5063037"
NOW = datetime(2026, 12, 31, 11, 51, tzinfo=timezone.utc)
NEW_COLUMNS = {"listings": ("kind", "lengths", "baseline_at", "failed_days", "last_failed_day", "unreadable_told",
                            "ended_at"),
               "pending_listing_adds": ("kind", "lengths"),
               "page_answers": ("price_estimated", "tries")}


def day(iso, state="available", selectable=True, price=600):
    return {"date": iso, "state": state, "selectable": selectable, "price": price}


class StaysStorageTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = str(Path(folder.name) / "rentals.db")
        self.storage = Storage(self.path)

    def add(self, label, url=URL, scope="chat-1", lengths=(), check_in=date(2027, 8, 15), check_out=date(2027, 8, 29)):
        self.assertTrue(self.storage.add_listing(scope, label, url, "fewo_direkt", check_in, check_out, 10,
                                                 ScrapeResult(title=label), None, None, lengths=lengths))
        return next(r for r in self.storage.list_listings(scope) if r["label"] == label)

    def rows(self, sql, *args):
        with sqlite3.connect(self.path) as conn:
            return conn.execute(sql, args).fetchall()

    # --- schema ---

    def test_today_s_database_opens_unchanged(self):
        self.add("Almhütte")
        self.add("Villa", url=OTHER)
        self.storage.save_page_answer(URL, "2027-08-15", 14, 10, "not_free", None, "EUR", {}, NOW)
        with sqlite3.connect(self.path) as conn:  # back to the schema before spec 011 task 5
            for table, columns in NEW_COLUMNS.items():
                for column in columns:
                    conn.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
            conn.execute("DROP INDEX stay_changes_listing")
            conn.execute("DROP TABLE stay_changes")
            conn.execute("DROP TABLE calendars")
        before = self.rows("SELECT * FROM listings ORDER BY id"), self.rows("SELECT * FROM page_answers")

        Storage(self.path)
        listings = self.rows("SELECT * FROM listings ORDER BY id")
        self.assertEqual([row[:len(before[0][0])] for row in listings], before[0])
        self.assertEqual(self.rows("SELECT kind, lengths FROM listings"), [("exact", ""), ("exact", "")])
        self.assertEqual(self.rows("SELECT state, price_estimated, tries FROM page_answers"), [("not_free", 0, 0)])

        again = self.rows("SELECT * FROM listings ORDER BY id"), self.rows("SELECT * FROM page_answers")
        Storage(self.path)
        self.assertEqual((self.rows("SELECT * FROM listings ORDER BY id"), self.rows("SELECT * FROM page_answers")),
                         again)

    def test_rough_watch_is_saved_with_its_period_and_lengths(self):
        row = self.add("Almhütte Oktober", lengths=(7, 4, 7), check_in=date(2027, 10, 1), check_out=date(2027, 10, 31))
        self.assertEqual((row["kind"], row["lengths"], row["check_in"], row["check_out"]),
                         ("rough", "4,7", "2027-10-01", "2027-10-31"))
        self.assertEqual(self.add("Almhütte August")["kind"], "exact")

    def test_pending_add_keeps_kind_and_lengths_through_later_steps(self):
        self.storage.start_pending_listing_add("chat-1", "anna")
        self.storage.update_pending_listing_add("chat-1", "anna", "lengths", url=URL, kind="rough", lengths="7,14")
        self.storage.update_pending_listing_add("chat-1", "anna", "guests", url=URL)
        row = self.storage.get_pending_listing_add("chat-1", "anna")
        self.assertEqual((row["kind"], row["lengths"]), ("rough", "7,14"))
        with self.assertRaises(ValueError):
            self.storage.update_pending_listing_add("chat-1", "anna", "guests", kind="vague")

    # --- page answers ---

    def test_estimated_price_and_tries(self):
        self.storage.count_page_try(URL, "2027-10-02", 7, 10)
        self.storage.count_page_try(URL, "2027-10-02", 7, 10)
        self.assertEqual(self.storage.get_page_answer(URL, "2027-10-02", 7, 10)["tries"], 2)
        self.storage.save_page_answer(URL, "2027-10-02", 7, 10, "free", 3731.0, "EUR", {}, NOW, price_estimated=True)
        answer = self.storage.get_page_answer(URL, "2027-10-02", 7, 10)
        self.assertEqual((answer["state"], answer["price_estimated"], answer["tries"]), ("free", 1, 0))

    # --- calendars ---

    def test_calendar_replaces_the_earlier_one_and_reads_back_in_order(self):
        self.assertEqual(self.storage.get_calendar(URL, 10), ([], None))
        self.storage.save_calendar(URL, 10, [day("2027-07-04", "available", False, None), day("2027-07-03")], NOW)
        newer = datetime(2027, 1, 1, 9, tzinfo=timezone.utc)
        self.storage.save_calendar(URL, 10, [day("2027-07-10"), day("2027-07-03", "unavailable", False, None)], newer)
        days, read_at = self.storage.get_calendar(URL, 10)
        self.assertEqual(days, [day("2027-07-03", "unavailable", False, None), day("2027-07-10")])
        self.assertEqual(read_at, "2027-01-01T09:00:00+00:00")

    def test_calendar_per_guest_count_and_empty_keeps_the_old(self):
        self.storage.save_calendar(URL, 10, [day("2027-07-03")], NOW)
        self.storage.save_calendar(URL, 8, [day("2027-07-03", price=550)], NOW)
        self.storage.save_calendar(URL, 10, [], NOW)
        self.assertEqual(self.storage.get_calendar(URL, 10)[0], [day("2027-07-03")])
        self.assertEqual(self.storage.get_calendar(URL, 8)[0][0]["price"], 550)

    # --- stay changes ---

    def test_changes_unsent_sent_and_dropped(self):
        row = self.add("Almhütte Oktober", lengths=(7,), check_in=date(2027, 10, 1), check_out=date(2027, 10, 31))
        self.storage.add_stay_change(row["id"], "2027-10-02", 7, "free", 3731.0, True, NOW)
        self.storage.add_stay_change(row["id"], "2027-10-09", 7, "not_free", None, False, NOW)
        changes = self.storage.unsent_stay_changes(row["id"])
        self.assertEqual([(c["check_in"], c["new_state"], c["price_estimated"]) for c in changes],
                         [("2027-10-02", "free", 1), ("2027-10-09", "not_free", 0)])
        self.storage.mark_stay_changes_sent([changes[0]["id"]], NOW)
        self.storage.drop_stay_changes([changes[1]["id"]])
        self.assertEqual(self.storage.unsent_stay_changes(row["id"]), [])

    # --- removing and moving ---

    def test_fr16_remove_leaves_no_changes_and_keeps_answers_another_chat_needs(self):
        mine = self.add("Almhütte Oktober", lengths=(7,), check_in=date(2027, 10, 1), check_out=date(2027, 10, 31))
        self.add("Almhütte", scope="chat-2")
        self.storage.add_stay_change(mine["id"], "2027-10-02", 7, "free", 3731.0, True, NOW)
        self.storage.save_page_answer(URL, "2027-10-02", 7, 10, "free", 3731.0, "EUR", {}, NOW, price_estimated=True)
        self.storage.save_calendar(URL, 10, [day("2027-10-02")], NOW)

        self.assertTrue(self.storage.delete_listing("chat-1", "Almhütte Oktober"))
        self.assertEqual(self.rows("SELECT COUNT(*) FROM stay_changes"), [(0,)])
        self.assertIsNotNone(self.storage.get_page_answer(URL, "2027-10-02", 7, 10))
        self.assertEqual(len(self.storage.get_calendar(URL, 10)[0]), 1)

        self.assertTrue(self.storage.delete_listing("chat-2", "Almhütte"))
        self.assertIsNone(self.storage.get_page_answer(URL, "2027-10-02", 7, 10))
        self.assertEqual(self.storage.get_calendar(URL, 10), ([], None))

    def test_rough_watch_survives_a_group_move(self):
        row = self.add("Almhütte Oktober", scope="group.old", lengths=(7, 14), check_in=date(2027, 7, 1),
                       check_out=date(2027, 9, 30))
        self.storage.add_stay_change(row["id"], "2027-07-03", 7, "free", 4200.0, True, NOW)
        self.storage.move_scope("group.old", "group.new", "old", "new")
        moved = self.storage.list_listings("group.new")
        self.assertEqual([(r["label"], r["kind"], r["lengths"]) for r in moved], [("Almhütte Oktober", "rough", "7,14")])
        self.assertEqual(len(self.storage.unsent_stay_changes(moved[0]["id"])), 1)
        self.assertEqual(self.storage.list_listings("group.old"), [])


if __name__ == "__main__":
    unittest.main()
