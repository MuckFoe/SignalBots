import os
import sqlite3
import tempfile
import unittest
from datetime import date

from scrape_types import ScrapeResult
import listing_facts
from storage import MIGRATION, Storage

PERSON_COLUMNS = {"sender", "requested_by", "added_by", "paid_by", "created_by", "member_sender", "from_sender", "to_sender"}

OLD_SCOPE, OLD_GROUP = "group:c2lnbmFsLWdyb3Vw", "c2lnbmFsLWdyb3Vw"
NEW_SCOPE, NEW_GROUP = "group:120363000000000000@g.us", "120363000000000000@g.us"
ANNA_SIGNAL, ANNA_WA = "70a4ae95-d4df-444f-86eb-a9a1dc1416d6", "40631279829046@lid"


class SpecCoverageTests(unittest.TestCase):
    def test_every_scoped_table_and_person_column_is_handled(self) -> None:
        path = os.path.join(tempfile.mkdtemp(), "r.db")
        Storage(path)
        conn = sqlite3.connect(path)
        handled_tables = set(MIGRATION.scope_tables) | set(MIGRATION.transient_tables)
        handled_people = {(table, column) for table, column, _ in MIGRATION.person_columns}
        for (table,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"):
            columns = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
            if "scope_id" in columns:
                self.assertIn(table, handled_tables, f"{table}.scope_id is not moved")
            if table in MIGRATION.transient_tables:
                continue
            for column in columns & PERSON_COLUMNS:
                self.assertIn((table, column), handled_people, f"{table}.{column} is not merged")


class MoveAndMergeTests(unittest.TestCase):
    def test_listings_settings_and_admins_move(self) -> None:
        st = Storage(os.path.join(tempfile.mkdtemp(), "r.db"))
        st.register_group(OLD_GROUP)
        st.set_language(OLD_SCOPE, "de")
        st.add_admin(OLD_SCOPE, ANNA_SIGNAL)
        st.add_custom_host(OLD_SCOPE, "example-rentals.de", "json_ld")
        st.add_listing(
            OLD_SCOPE, "Haus am See", "https://example-rentals.de/1", "json_ld",
            date(2027, 7, 1), date(2027, 7, 8), 2, ScrapeResult(), None, None, added_by=ANNA_SIGNAL,
        )

        st.move_scope(OLD_SCOPE, NEW_SCOPE, OLD_GROUP, NEW_GROUP)
        self.assertEqual([row["label"] for row in st.list_listings(NEW_SCOPE)], ["Haus am See"])
        self.assertEqual(st.list_listings(OLD_SCOPE), [])
        self.assertEqual(st.get_language(NEW_SCOPE), "de")
        self.assertEqual([row["host_pattern"] for row in st.list_custom_hosts(NEW_SCOPE)], ["example-rentals.de"])
        self.assertEqual(st.list_groups(), [NEW_GROUP])
        self.assertEqual(st.migration_members(NEW_SCOPE), [])

        st.merge_member(NEW_SCOPE, ANNA_SIGNAL, ANNA_WA)
        self.assertTrue(st.is_admin(NEW_SCOPE, ANNA_WA))
        self.assertEqual(st.list_listings(NEW_SCOPE)[0]["added_by"], ANNA_WA)


class ListingFileTests(unittest.TestCase):
    def _store(self):
        path = os.path.join(tempfile.mkdtemp(), "r.db")
        st = Storage(path)
        st.add_listing(
            OLD_SCOPE, "Haus am See", "https://example-rentals.de/1", "json_ld",
            date(2027, 7, 1), date(2027, 7, 8), 2, ScrapeResult(), None, None, added_by=ANNA_SIGNAL,
        )
        listing_id = st.list_listings(OLD_SCOPE)[0]["id"]
        with st._connect() as conn:
            listing_facts.upsert_note(conn, OLD_SCOPE, listing_id, "fireplace", "Kamin", "Kamin", ANNA_SIGNAL, date(2026, 12, 1))
            conn.commit()
        return path, st, listing_id

    def _count(self, path, scope=None):
        conn = sqlite3.connect(path)
        sql = "SELECT COUNT(*) FROM listing_fact" + (" WHERE scope_id = ?" if scope else "")
        return conn.execute(sql, (scope,) if scope else ()).fetchone()[0]

    def test_untrack_deletes_listing_file(self) -> None:
        path, st, _ = self._store()
        self.assertEqual(self._count(path), 1)
        self.assertTrue(st.delete_listing(OLD_SCOPE, "Haus am See"))
        self.assertEqual(self._count(path), 0)

    def test_move_and_merge_carry_the_file(self) -> None:
        path, st, _ = self._store()
        st.move_scope(OLD_SCOPE, NEW_SCOPE, OLD_GROUP, NEW_GROUP)
        self.assertEqual(self._count(path, NEW_SCOPE), 1)
        self.assertEqual(self._count(path, OLD_SCOPE), 0)
        st.merge_member(NEW_SCOPE, ANNA_SIGNAL, ANNA_WA)
        conn = sqlite3.connect(path)
        self.assertEqual(conn.execute("SELECT author_member_id FROM listing_fact").fetchone()[0], ANNA_WA)

    def test_restart_keeps_rows(self) -> None:
        path, _, _ = self._store()
        Storage(path)
        self.assertEqual(self._count(path), 1)


class TripWiringTests(unittest.TestCase):
    def _store(self):
        import trip_store
        path = os.path.join(tempfile.mkdtemp(), "r.db")
        st = Storage(path)
        for n in (1, 2):
            st.add_listing(
                OLD_SCOPE, f"Haus {n}", f"https://example-rentals.de/{n}", "json_ld",
                date(2027, 7, 1), date(2027, 7, 8), 2, ScrapeResult(), None, None, added_by=ANNA_SIGNAL,
            )
        ids = [r["id"] for r in st.list_listings(OLD_SCOPE)]
        with st._connect() as conn:
            trip = trip_store.create_trip(conn, OLD_SCOPE, "Sommer")
            tid = trip.id
            trip_store.add_to_trips(conn, OLD_SCOPE, ids[0], [tid])
            trip_store.add_to_trips(conn, OLD_SCOPE, ids[1], [tid])
            for i in ids:
                trip_store.save_check_state(conn, OLD_SCOPE, i, tid, {"a": 1}, 10, 5.0, "2026-12-01T00:00:00")
            trip_store.set_pending_question(conn, OLD_SCOPE, ids[0], "2026-12-01T00:00:00")
            trip_store.set_pending_delete(conn, OLD_SCOPE, tid, "2026-12-01T00:00:00")
            conn.commit()
        return path, st, ids, tid

    def _n(self, path, table, scope=None):
        conn = sqlite3.connect(path)
        sql = f"SELECT COUNT(*) FROM {table}" + (" WHERE scope_id = ?" if scope else "")
        return conn.execute(sql, (scope,) if scope else ()).fetchone()[0]

    def test_move_carries_trips_and_drops_pending(self) -> None:
        path, st, _, _ = self._store()
        st.move_scope(OLD_SCOPE, NEW_SCOPE, OLD_GROUP, NEW_GROUP)
        for table, n in (("trips", 1), ("trip_listings", 2), ("trip_check_state", 2)):
            self.assertEqual(self._n(path, table, NEW_SCOPE), n, table)
            self.assertEqual(self._n(path, table, OLD_SCOPE), 0, table)
        self.assertEqual(self._n(path, "pending_trip_question"), 0)
        self.assertEqual(self._n(path, "pending_trip_delete"), 0)

    def test_move_drops_pending_add_trips(self) -> None:
        path, st, _, tid = self._store()
        with st._connect() as conn:
            conn.execute("INSERT INTO pending_add_trips VALUES (?, ?, ?)", (OLD_SCOPE, ANNA_SIGNAL, str(tid)))
            conn.commit()
        self.assertEqual(self._n(path, "pending_add_trips"), 1)
        st.move_scope(OLD_SCOPE, NEW_SCOPE, OLD_GROUP, NEW_GROUP)
        self.assertEqual(self._n(path, "pending_add_trips"), 0)

    def test_restart_keeps_trips(self) -> None:
        path, _, _, _ = self._store()
        Storage(path)
        self.assertEqual(self._n(path, "trips"), 1)
        self.assertEqual(self._n(path, "trip_listings"), 2)
        self.assertEqual(self._n(path, "trip_check_state"), 2)

    def test_untrack_leaves_no_link_or_state_but_trip_stays(self) -> None:
        path, st, ids, _ = self._store()
        self.assertTrue(st.delete_listing(OLD_SCOPE, "Haus 1"))
        conn = sqlite3.connect(path)
        for table in ("trip_listings", "trip_check_state"):
            self.assertEqual(conn.execute(f"SELECT COUNT(*) FROM {table} WHERE listing_id = ?", (ids[0],)).fetchone()[0], 0)
            self.assertEqual(conn.execute(f"SELECT COUNT(*) FROM {table} WHERE listing_id = ?", (ids[1],)).fetchone()[0], 1)
        self.assertEqual(self._n(path, "trips"), 1)

    def test_trip_delete_leaves_no_state(self) -> None:
        import trip_store
        path, st, _, tid = self._store()
        with st._connect() as conn:
            trip_store.delete_trip(conn, OLD_SCOPE, tid)
        self.assertEqual(self._n(path, "trip_check_state"), 0)
        self.assertEqual(self._n(path, "trip_listings"), 0)

    def test_pre_feature_database_starts_cleanly(self) -> None:
        path, st, ids, _ = self._store()
        conn = sqlite3.connect(path)
        for t in ("trip_check_state", "trip_listings", "trips", "pending_trip_question", "pending_trip_delete"):
            conn.execute(f"DROP TABLE {t}")
        conn.commit()
        before = conn.execute("SELECT * FROM listings ORDER BY id").fetchall()
        conn.close()
        Storage(path)
        conn = sqlite3.connect(path)
        self.assertEqual(conn.execute("SELECT * FROM listings ORDER BY id").fetchall(), before)
        self.assertEqual(self._n(path, "trips"), 0)


REQ_TABLES = ("trip_requirement", "trip_requirement_result", "listing_page", "requirement_page_answer")
AT = "2026-12-01T00:00:00"


class RequirementWiringTests(unittest.TestCase):
    """Spec 014 NFR Durable and NFR Per chat: the four requirement tables."""

    def _store(self):
        import trip_store
        path = os.path.join(tempfile.mkdtemp(), "r.db")
        st = Storage(path)
        for n in (1, 2):
            st.add_listing(
                OLD_SCOPE, f"Haus {n}", f"https://example-rentals.de/{n}", "json_ld",
                date(2027, 7, 1), date(2027, 7, 8), 2, ScrapeResult(), None, None, added_by=ANNA_SIGNAL,
            )
        ids = [r["id"] for r in st.list_listings(OLD_SCOPE)]
        with st._connect() as conn:
            tids = [trip_store.create_trip(conn, OLD_SCOPE, name).id for name in ("Sommer", "Ski")]
            for tid in tids:
                trip_store.add_to_trips(conn, OLD_SCOPE, ids[0], [tid])
                trip_store.add_to_trips(conn, OLD_SCOPE, ids[1], [tid])
                conn.execute(
                    "INSERT INTO trip_requirement (scope_id, trip_id, name, name_key, kind, subject, wanted) "
                    "VALUES (?, ?, 'Sauna', 'sauna', 'yes_no', 'sauna', 1)", (OLD_SCOPE, tid))
                for i in ids:
                    conn.execute(
                        "INSERT INTO trip_requirement_result (scope_id, trip_id, listing_id, req_key, result, checked_at) "
                        "VALUES (?, ?, ?, 'guests', 'met', ?)", (OLD_SCOPE, tid, i, AT))
            for i in ids:
                conn.execute("INSERT INTO listing_page (scope_id, listing_id, page_text, text_hash, read_at) "
                             "VALUES (?, ?, 'text', 'h', ?)", (OLD_SCOPE, i, AT))
                conn.execute(
                    "INSERT INTO requirement_page_answer (scope_id, listing_id, question_key, text_hash, verdict, asked_at) "
                    "VALUES (?, ?, 'sauna', 'h', 'has', ?)", (OLD_SCOPE, i, AT))
            conn.commit()
        return path, st, ids, tids

    def _n(self, path, table, where="", params=()):
        conn = sqlite3.connect(path)
        try:
            return conn.execute(f"SELECT COUNT(*) FROM {table}" + (f" WHERE {where}" if where else ""), params).fetchone()[0]
        finally:
            conn.close()

    def test_tables_are_scoped(self) -> None:
        for table in REQ_TABLES:
            self.assertIn(table, MIGRATION.scope_tables)

    def test_move_carries_all_four_tables(self) -> None:
        path, st, _, _ = self._store()
        st.move_scope(OLD_SCOPE, NEW_SCOPE, OLD_GROUP, NEW_GROUP)
        for table, n in (("trip_requirement", 2), ("trip_requirement_result", 4),
                         ("listing_page", 2), ("requirement_page_answer", 2)):
            self.assertEqual(self._n(path, table, "scope_id = ?", (NEW_SCOPE,)), n, table)
            self.assertEqual(self._n(path, table, "scope_id = ?", (OLD_SCOPE,)), 0, table)

    def test_restart_keeps_rows(self) -> None:
        path, _, _, _ = self._store()
        Storage(path)
        for table, n in (("trip_requirement", 2), ("trip_requirement_result", 4),
                         ("listing_page", 2), ("requirement_page_answer", 2)):
            self.assertEqual(self._n(path, table), n, table)

    def test_trip_delete_removes_its_requirements_and_results_only(self) -> None:
        import trip_store
        path, st, _, tids = self._store()
        conn = sqlite3.connect(path)  # foreign keys off, as in a plain connection
        conn.row_factory = sqlite3.Row
        trip_store.delete_trip(conn, OLD_SCOPE, tids[0])
        conn.close()
        for table, left in (("trip_requirement", 1), ("trip_requirement_result", 2)):
            self.assertEqual(self._n(path, table, "trip_id = ?", (tids[0],)), 0, table)
            self.assertEqual(self._n(path, table, "trip_id = ?", (tids[1],)), left, table)

    def test_untrack_removes_the_listings_rows_only(self) -> None:
        path, st, ids, _ = self._store()
        self.assertTrue(st.delete_listing(OLD_SCOPE, "Haus 1"))
        for table, left in (("trip_requirement_result", 2), ("listing_page", 1), ("requirement_page_answer", 1)):
            self.assertEqual(self._n(path, table, "listing_id = ?", (ids[0],)), 0, table)
            self.assertEqual(self._n(path, table, "listing_id = ?", (ids[1],)), left, table)
        self.assertEqual(self._n(path, "trip_requirement"), 2)


if __name__ == "__main__":
    unittest.main()
