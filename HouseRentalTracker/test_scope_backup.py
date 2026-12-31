import copy
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from datetime import date, datetime, timezone

import action_plan
import listing_facts
import page_store
import requirement_store
import scope_backup
import trip_store
from requirement_parse import Condition
from scope_backup import Changed, InUse, Refused
from scrape_types import ScrapeResult
from storage import BACKUP, Storage

GROUP_A, GROUP_B, GROUP_NEW = "Z3JvdXAtYQ", "Z3JvdXAtYg", "120363000000000000@g.us"
A, B, NEW = f"group:{GROUP_A}", f"group:{GROUP_B}", f"group:{GROUP_NEW}"
ANNA, BEN, CARLA = "+491700000001", "70a4ae95-d4df-444f-86eb-a9a1dc1416d6", "+491700000003"
WROTE_ONCE, WROTE_DIRECTLY = "+491700000008", "+491700000009"  # in no other row
SITE = "example-rentals.de"
LAKE, FOREST, SHARED = (f"https://{SITE}/{name}" for name in ("lake", "forest", "shared"))
NOW = datetime(2027, 3, 3, 12, 0)
READ_AT = datetime(2027, 3, 1, 8, 0, tzinfo=timezone.utc)
AT = "2027-03-01T08:00:00"
STAY = ("2027-07-01", 7, 4)
HERE = os.path.dirname(os.path.abspath(__file__))
FIXTURE = os.path.join(HERE, "backup_fixture_v1.json")
# Kept for all chats together, so filling a chat does not have to add to them.
SHARED_CACHE = ("reads", "calendars", "page_answers", "site_state", "bot_state")
CONTENT_TABLES = ("chat_admins", "chat_settings", "command_usage", "custom_hosts", "listing_fact", "listing_page",
                  "listings", "requirement_page_answer", "trip_check_state", "trip_listings", "trip_requirement",
                  "trip_requirement_result", "trips")
PENDING_TABLES = ("pending_add_trips", "pending_listing_adds", "pending_plan", "pending_trip_delete",
                  "pending_trip_question")


def add_listing(st: Storage, scope: str, label: str, url: str, sender: str) -> int:
    st.add_listing(scope, label, url, "json_ld", date(2027, 7, 1), date(2027, 7, 8), 4,
                   ScrapeResult(available=True, total_price=700.0), 90, 80.5, added_by=sender)
    return st._find_listing(scope, label)["id"]


def fill(st: Storage, scope: str, group: str, first: str, second: str, urls: tuple[str, str]) -> None:
    st.register_group(group)
    st.register_contact(first)
    st.register_contact(second)
    st.set_language(scope, "de")
    st.set_drive_origin(scope, "Ulm", 48.4, 10.0)
    st.add_admin(scope, first)
    st.add_custom_host(scope, SITE, "json_ld")
    st.bump_command_usage(scope, second, "help")
    ids = [add_listing(st, scope, f"Haus {n}", url, first) for n, url in enumerate(urls, 1)]
    st.apply_poll_result(ids[0], ScrapeResult(available=True, total_price=650.0), 90, 80.5)
    st.add_stay_change(ids[0], "2027-07-01", 7, "free", 650.0, False, READ_AT)
    st.start_pending_listing_add(scope, second)
    action_plan._save(st, scope, first, "lösche beide", [])
    with closing(st._connect()) as conn:
        trip = trip_store.create_trip(conn, scope, "Sommer", date(2027, 7, 1), date(2027, 7, 8), 4)
        new, _ = requirement_store.put(conn, scope, trip.id, "Sauna", Condition(kind="yes_no", subject="sauna", wanted=True))
        for lid in ids:
            trip_store.add_to_trips(conn, scope, lid, [trip.id])
            trip_store.save_check_state(conn, scope, lid, trip.id, {"total_price": 650.0}, 90, 80.5, AT)
            requirement_store.save_results(conn, scope, trip.id, lid, {f"req:{new.id}": ("met", "Sauna")}, AT)
            listing_facts.upsert_note(conn, scope, lid, "fireplace", "Kamin", "hat einen Kamin", second, date(2027, 3, 1))
            page_store.keep(conn, scope, lid, "Haus mit Sauna", AT)
            conn.execute("INSERT INTO requirement_page_answer VALUES (?, ?, 'sauna', 'h', 'has', 'mit Sauna', ?)",
                         (scope, lid, AT))
        trip_store.set_pending_question(conn, scope, ids[0], AT)
        trip_store.set_pending_delete(conn, scope, trip.id, AT)
        conn.execute("INSERT INTO pending_add_trips VALUES (?, ?, ?)", (scope, first, str(trip.id)))
        conn.commit()


class BackupTestCase(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.storage = Storage(os.path.join(folder.name, "r.db"))

    def sql(self, statement: str, params: tuple = ()) -> list[tuple]:
        with closing(sqlite3.connect(self.storage.db_path)) as conn:
            rows = conn.execute(statement, params).fetchall()
            conn.commit()
        return rows

    def dump(self) -> dict[str, list[tuple]]:
        tables = self.sql("SELECT name FROM sqlite_master WHERE type = 'table' AND name != 'sqlite_sequence'")
        return {table: sorted(self.sql(f"SELECT * FROM {table}"), key=repr) for (table,) in tables}

    def assert_no_trace(self, *needles: str) -> None:
        for table, rows in self.dump().items():
            for row in rows:
                for needle in needles:
                    self.assertFalse(any(needle in str(value) for value in row), f"{needle} left in {table}")


class CoverageTests(BackupTestCase):
    def uncovered(self) -> list[str]:
        with closing(sqlite3.connect(self.storage.db_path)) as conn:
            return scope_backup.uncovered(conn, BACKUP)

    def test_every_table_is_scoped_a_child_or_listed(self) -> None:
        self.assertEqual(self.uncovered(), [])
        fill(self.storage, A, GROUP_A, ANNA, BEN, (LAKE, SHARED))  # creates the tables made on first use
        self.assertEqual(self.uncovered(), [])

    def test_an_unknown_table_is_reported(self) -> None:
        self.sql("CREATE TABLE notes (author TEXT)")
        self.assertEqual(self.uncovered(), ["notes"])

    def test_the_module_is_the_same_in_every_bot(self) -> None:
        with open(os.path.join(HERE, "scope_backup.py"), "rb") as handle:
            own = handle.read()
        for bot in ("HouseChoreTracker", "HouseExpenseTracker"):
            path = os.path.join(HERE, "..", bot, "scope_backup.py")
            if os.path.exists(path):
                with open(path, "rb") as handle:
                    self.assertEqual(handle.read(), own, bot)


class ExportAndDeleteTests(BackupTestCase):
    def test_deleting_a_leaves_no_trace_and_b_identical(self) -> None:
        st = self.storage
        fill(st, B, GROUP_B, BEN, CARLA, (FOREST, SHARED))
        before = self.dump()
        fill(st, A, GROUP_A, ANNA, BEN, (LAKE, SHARED))
        for table, rows in self.dump().items():
            if table not in SHARED_CACHE:
                self.assertGreater(len(rows), len(before[table]), f"fill {table}")

        part = json.loads(json.dumps(st.backup_export(A, GROUP_A)))
        self.assertEqual(part["version"], 1)
        self.assertEqual(part["counts"], {table: len(rows) for table, rows in part["tables"].items()})
        self.assertEqual(set(part["tables"]),
                         {*CONTENT_TABLES, *PENDING_TABLES, "listing_changes", "stay_changes", "chat_groups", "contacts"})
        self.assertEqual(part["counts"]["listing_changes"], 3)
        self.assertEqual([row["number"] for row in part["tables"]["contacts"]], [ANNA])
        st.backup_delete(A, GROUP_A, part["digest"])

        self.assertEqual(self.dump(), before)
        self.assert_no_trace(A, GROUP_A, ANNA)

    def test_tables_made_on_first_use_may_be_missing(self) -> None:
        st = self.storage
        add_listing(st, A, "Haus", LAKE, ANNA)
        self.sql("DROP TABLE pending_add_trips")
        self.assertNotIn("pending_plan", self.dump())
        part = st.backup_export(A, GROUP_A)
        st.backup_delete(A, GROUP_A, part["digest"])
        self.assertEqual(st.backup_count(A, GROUP_A), {})
        st.backup_import(part, A, NEW, GROUP_NEW, NOW)
        self.assertEqual(len(st.list_listings(NEW)), 1)

    def test_pending_rows_import_even_where_their_table_is_missing(self) -> None:
        st = self.storage
        fill(st, A, GROUP_A, ANNA, BEN, (LAKE, SHARED))
        part = st.backup_export(A, GROUP_A)
        st.backup_delete(A, GROUP_A, part["digest"])
        self.sql("DROP TABLE pending_plan")
        self.sql("DROP TABLE pending_add_trips")
        st.backup_import(part, A, NEW, GROUP_NEW, NOW)
        self.assertEqual(len(st.list_listings(NEW)), 2)

    def test_deleted_listings_and_trips_leave_nothing_behind(self) -> None:
        st = self.storage
        fill(st, A, GROUP_A, ANNA, BEN, (LAKE, SHARED))
        with closing(st._connect()) as conn:
            trip_store.delete_trip(conn, A, trip_store.list_trips(conn, A)[0].trip.id)
        lid = st._find_listing(A, "Haus 1")["id"]
        st.delete_listing(A, "Haus 1")
        # A poll that overlaps with the deletion can still write a change.
        self.sql("INSERT INTO listing_changes (listing_id, snapshot_json) VALUES (?, '{}')", (lid,))
        st.add_stay_change(lid, "2027-07-01", 7, "free", 650.0, False, READ_AT)
        st.backup_delete(A, GROUP_A, st.backup_export(A, GROUP_A)["digest"])
        self.assertEqual({table for table, rows in self.dump().items() if rows}, {"bot_state"})

    def test_contacts_that_no_chat_uses_go_too(self) -> None:
        st = self.storage
        fill(st, A, GROUP_A, ANNA, BEN, (LAKE, SHARED))
        fill(st, B, GROUP_B, BEN, CARLA, (SHARED, SHARED))
        st.set_language(f"dm:{WROTE_DIRECTLY}", "en")
        for number in (WROTE_ONCE, WROTE_DIRECTLY):
            st.register_contact(number)
        st.backup_delete(A, GROUP_A, st.backup_export(A, GROUP_A)["digest"])
        left = {row[0] for row in self.sql("SELECT number FROM contacts")}
        self.assertEqual(left, {BEN, CARLA, WROTE_DIRECTLY})

    def test_direct_chat(self) -> None:
        st = self.storage
        st.register_contact(ANNA)
        add_listing(st, f"dm:{ANNA}", "Haus", LAKE, ANNA)
        st.backup_delete(f"dm:{ANNA}", None, st.backup_export(f"dm:{ANNA}", None)["digest"])
        self.assert_no_trace(ANNA)

    def test_a_change_after_the_export_stops_the_delete(self) -> None:
        st = self.storage
        fill(st, A, GROUP_A, ANNA, BEN, (LAKE, SHARED))
        st.save_page_answer(LAKE, *STAY, "free", 700.0, "EUR", {}, READ_AT)
        digest = st.backup_export(A, GROUP_A)["digest"]
        self.sql("INSERT INTO listing_changes (listing_id, snapshot_json) SELECT id, '{}' FROM listings WHERE url = ?",
                 (LAKE,))
        before = self.dump()
        with self.assertRaises(Changed):
            st.backup_delete(A, GROUP_A, digest)
        self.assertEqual(self.dump(), before)

    def test_summary_names_amounts_in_both_languages(self) -> None:
        fill(self.storage, A, GROUP_A, ANNA, BEN, (LAKE, SHARED))
        counts = self.storage.backup_count(A, GROUP_A)
        self.assertEqual(scope_backup.summarize(BACKUP, counts, "de"),
                         ["2 Unterkünfte", "1 Reisen", "1 Anforderungen", "2 Angaben zu Unterkünften"])
        self.assertEqual(scope_backup.summarize(BACKUP, counts, "en"),
                         ["2 listings", "1 trips", "1 requirements", "2 listing details"])


class SharedPageCacheTests(BackupTestCase):
    def setUp(self) -> None:
        super().setUp()
        st = self.storage
        self.a_lake = add_listing(st, A, "See", LAKE, ANNA)
        self.a_shared = add_listing(st, A, "Beide", SHARED, ANNA)
        self.b_shared = add_listing(st, B, "Beide", SHARED, CARLA)
        for url in (LAKE, SHARED):
            self.save_read(url)

    def save_read(self, url: str) -> None:
        self.storage.save_page_answer(url, *STAY, "free", 700.0, "EUR", {"bedrooms": 2}, READ_AT)
        self.storage.save_calendar(url, 4, [{"date": "2027-07-01", "state": "available", "selectable": True}], READ_AT)

    def urls(self) -> list[str]:
        answers, calendars = (
            [url for (url,) in self.sql(f"SELECT url FROM {table} ORDER BY url")] for table in ("page_answers", "calendars")
        )
        self.assertEqual(answers, calendars)
        return answers

    def test_only_answers_no_other_chat_tracks_go(self) -> None:
        kept = self.storage.get_page_answer(SHARED, *STAY)
        self.storage.backup_delete(A, GROUP_A, None)
        self.assertEqual(self.urls(), [SHARED])
        self.assertEqual(self.storage.get_page_answer(SHARED, *STAY), kept)

    def test_a_read_saved_after_its_listing_was_deleted_goes_too(self) -> None:
        self.storage.delete_listing(A, "See")
        self.save_read(LAKE)
        self.assertEqual(self.urls(), [LAKE, SHARED])
        self.storage.backup_delete(A, GROUP_A, None)
        self.assertEqual(self.urls(), [SHARED])

    def test_only_this_chats_question_is_cleared(self) -> None:
        st = self.storage
        other_stay = ("2027-08-01", 7, 4)
        st.ask_page_answer(SHARED, *STAY, A, READ_AT)
        st.ask_page_answer(SHARED, *other_stay, B, READ_AT)
        st.backup_delete(A, GROUP_A, None)
        answer = st.get_page_answer(SHARED, *STAY)
        self.assertEqual((answer["asked_scope"], answer["asked_at"], answer["total_price"]), (None, None, 700.0))
        self.assertEqual(st.get_page_answer(SHARED, *other_stay)["asked_scope"], B)
        self.assert_no_trace(A)

    def test_reads_stay_and_count_as_before(self) -> None:
        st = self.storage
        for listing_id in (self.a_lake, self.a_shared, self.b_shared, None):
            st.add_read(READ_AT, SITE, "answered", listing_id, *STAY[:2], tier=2, loaded=True)
        st.update_site_state(SITE, tier3_until="2027-04-01")
        columns = "id, at, site, check_in, nights, tier, loaded, outcome, not_before, on_demand"
        before = self.sql(f"SELECT {columns} FROM reads ORDER BY id")
        loads = st.count_loads(SITE, 2, READ_AT.date())
        st.backup_delete(A, GROUP_A, None)
        self.assertEqual(self.sql(f"SELECT {columns} FROM reads ORDER BY id"), before)
        self.assertEqual((loads, st.count_loads(SITE, 2, READ_AT.date())), (4, 4))
        self.assertEqual(self.sql("SELECT listing_id FROM reads ORDER BY id"),
                         [(None,), (None,), (self.b_shared,), (None,)])
        self.assertEqual(st.get_site_state(SITE)["tier3_until"], "2027-04-01")

    def test_the_cache_is_not_in_the_backup(self) -> None:
        self.storage.add_read(READ_AT, SITE, "answered", self.a_lake)
        self.assertFalse({"calendars", "reads", "page_answers", "site_state"} & set(self.storage.backup_export(A, GROUP_A)["tables"]))


class LoadTests(BackupTestCase):
    def setUp(self) -> None:
        super().setUp()
        fill(self.storage, B, GROUP_B, BEN, CARLA, (FOREST, SHARED))
        fill(self.storage, A, GROUP_A, ANNA, BEN, (LAKE, SHARED))
        self.content = self.chat_content(A)
        part = self.storage.backup_export(A, GROUP_A)
        self.storage.backup_delete(A, GROUP_A, part["digest"])
        self.part = json.loads(json.dumps(part))
        self.empty = self.dump()

    def chat_content(self, scope: str) -> dict:
        """What the bot itself reads for the chat, and every stored value except the chat id."""
        st = self.storage
        with closing(st._connect()) as conn:
            trips = trip_store.list_trips(conn, scope)
            seen = {
                "trip_views": [replace(t, trip=replace(t.trip, scope_id="")) for t in trips],
                "requirements": [requirement_store.of_trip(conn, scope, t.trip.id) for t in trips],
                "results": [requirement_store.get_results(conn, scope, t.trip.id, lid)
                            for t in trips for lid in trip_store.listings_of(conn, scope, t.trip.id)],
            }
        labels = [row["label"] for row in st.list_listings(scope)]
        seen["history"] = [[tuple(row) for row in st.listing_history(scope, label)] for label in labels]
        for table in CONTENT_TABLES:
            columns = [row[1] for row in self.sql(f"PRAGMA table_info({table})") if row[1] != "scope_id"]
            seen[table] = sorted(self.sql(f"SELECT {', '.join(columns)} FROM {table} WHERE scope_id = ?", (scope,)), key=repr)
        return seen

    def load(self, part: dict, to: str = NEW, group: str | None = GROUP_NEW, dry_run: bool = False) -> dict:
        return self.storage.backup_import(part, A, to, group, NOW, dry_run)

    def assert_refused(self, part, reason: str) -> None:
        with self.assertRaises(Refused) as caught:
            self.load(part)
        self.assertNotIsInstance(caught.exception, InUse)
        self.assertIn(reason, caught.exception.reason)
        self.assertEqual(self.dump(), self.empty)

    def test_everything_comes_back_in_another_chat(self) -> None:
        self.storage.register_group(GROUP_NEW)  # the target's first message did this
        result = self.load(self.part)
        self.assertEqual(self.chat_content(NEW), self.content)
        self.assertTrue(all(self.content.values()), "every part has content")
        self.assertEqual({table: result["counts"][table] for table in ("listings", "listing_changes", "trips")},
                         {"listings": 2, "listing_changes": 3, "trips": 1})
        self.assertEqual(result["members"], [])  # this bot keeps no member names
        self.assertIn((ANNA,), self.sql("SELECT number FROM contacts"))
        self.assert_no_trace(A, GROUP_A)

    def test_questions_in_progress_are_not_imported(self) -> None:
        self.load(self.part)
        for table in PENDING_TABLES:
            self.assertIn(table, self.part["tables"])
            self.assertEqual(self.sql(f"SELECT * FROM {table} WHERE scope_id = ?", (NEW,)), [])

    def test_untold_stay_changes_do_not_block_a_restore(self) -> None:
        # Ids are never given out again, so another chat's new change cannot be in the way.
        lid = self.storage.list_listings(B)[0]["id"]
        self.storage.add_stay_change(lid, "2027-08-01", 7, "free", None, False, READ_AT)
        taken = {row[0] for row in self.sql("SELECT id FROM stay_changes")}
        exported = self.part["tables"]["stay_changes"]
        self.assertFalse(taken & {row["id"] for row in exported})
        self.assertEqual([row["sent_at"] for row in exported], [None])
        self.assertEqual(self.load(self.part)["counts"]["stay_changes"], 1)
        back = self.sql("SELECT id, listing_id, check_in, sent_at IS NOT NULL FROM stay_changes WHERE id = ?",
                        (exported[0]["id"],))
        self.assertEqual(back, [(exported[0]["id"], exported[0]["listing_id"], "2027-07-01", 1)])
        for row in self.storage.list_listings(NEW):
            self.assertEqual(self.storage.unsent_stay_changes(row["id"]), [])
        self.assertEqual(len(self.storage.unsent_stay_changes(lid)), 2, "the other chat's changes are still to be told")

    def test_restoring_into_the_same_chat(self) -> None:
        self.load(self.part, A, GROUP_A)
        self.assertEqual(self.chat_content(A), self.content)

    def test_dry_run_reports_and_changes_nothing(self) -> None:
        dry = self.load(self.part, dry_run=True)
        self.assertEqual(self.dump(), self.empty)
        self.assertEqual(self.load(self.part), dry)

    def test_a_chat_in_use_is_refused(self) -> None:
        with self.assertRaises(InUse):
            self.load(self.part, B, GROUP_B)
        self.assertEqual(self.dump(), self.empty)

    def test_unreadable_parts_are_refused(self) -> None:
        self.assert_refused({**self.part, "version": 2}, "version")
        part = copy.deepcopy(self.part)
        part["tables"]["listing_changes"].pop()
        self.assert_refused(part, "listing_changes")
        part = copy.deepcopy(self.part)
        part["tables"]["trips"][0]["colour"] = "red"
        self.assert_refused(part, "trips.colour")

    def test_a_change_of_another_chats_listing_is_refused(self) -> None:
        part = copy.deepcopy(self.part)
        part["tables"]["listing_changes"][0]["listing_id"] = self.storage.list_listings(B)[0]["id"]
        self.assert_refused(part, "listing_changes")

    def test_the_stored_fixture_imports(self) -> None:
        with open(FIXTURE, encoding="utf-8") as handle:
            part = json.load(handle)
        self.storage = Storage(os.path.join(os.path.dirname(self.storage.db_path), "fresh.db"))
        self.load(part)
        content = self.chat_content(NEW)
        self.assertEqual([t.trip.name for t in content["trip_views"]], ["Sommer"])
        self.assertEqual([r.name for r in content["requirements"][0]], ["Sauna"])
        self.assertEqual([list(r.values()) for r in content["results"]], [[("met", "Sauna")]] * 2)
        self.assertEqual([len(changes) for changes in content["history"]], [2, 1])
        self.assertEqual([row["url"] for row in self.storage.list_listings(NEW)], [LAKE, SHARED])
        for table in CONTENT_TABLES:
            self.assertEqual(len(content[table]), part["counts"][table], table)


if __name__ == "__main__":
    unittest.main()
