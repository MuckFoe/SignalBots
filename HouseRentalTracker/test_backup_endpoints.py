import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from unittest import mock

import browser_sites
import page_tiers
import poller as poller_module
import requirement_check
import requirement_llm
import scope_guard
import trip_store
from commands import handle_command
from page_reader_client import LoadResult
from poller import Poller
from scrape_types import ScrapeResult
from storage import Storage
from test_scope_backup import A, ANNA, B, BEN, CARLA, FOREST, GROUP_A, GROUP_B, GROUP_NEW, LAKE, NEW, SHARED, fill

with mock.patch("dotenv.load_dotenv"), tempfile.TemporaryDirectory() as _folder:
    with mock.patch.dict(
        os.environ, {"SIGNAL_BOT_NUMBER": "+10000000000", "DATABASE_PATH": os.path.join(_folder, "import.db")}
    ):
        import app as rental_app

HERE = os.path.dirname(os.path.abspath(__file__))
TODAY = date(2027, 3, 3)
PAGE = "<html><body>Haus mit Sauna, 3 Schlafzimmer</body></html>"
FEWO = "https://www.fewo-direkt.de/ferienwohnung-ferienhaus/p1000001"
SHARED_STATE = ("reads", "site_state", "bot_state")  # no chat's data


class Registry:
    """Reads every site; `meanwhile` runs once, during the first read of the given link."""

    def __init__(self) -> None:
        self.url = self.meanwhile = None

    def scrape(self, url, check_in, check_out, guests, adapter_id=None, scope_id=None) -> ScrapeResult:
        if url == self.url and self.meanwhile:
            meanwhile, self.meanwhile = self.meanwhile, None
            meanwhile()
        return ScrapeResult(available=True, total_price=999.0, bedrooms=3, title="Haus", page_html=PAGE,
                            page_text="Haus mit Sauna, 3 Schlafzimmer")


class EndpointTestCase(unittest.TestCase):
    def setUp(self) -> None:
        for scope_id in scope_guard.blocked():
            scope_guard.unblock(scope_id)
        while not rental_app.outbound_messages.empty():
            rental_app.outbound_messages.get()
            rental_app.outbound_messages.task_done()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.storage = Storage(os.path.join(folder.name, "r.db"))
        self.registry = Registry()
        self.signal, self.whatsapp = mock.Mock(), mock.Mock()
        self.replace(rental_app, "storage", self.storage)
        self.replace(rental_app, "registry", self.registry)
        self.replace(rental_app, "poller", Poller(self.storage, self.registry, today=lambda: TODAY))
        self.replace(rental_app, "signal", self.signal)
        self.replace(rental_app, "whatsapp", self.whatsapp)
        self.replace(requirement_llm, "_ask", mock.Mock(return_value=None))
        self.replace(poller_module, "driving_time_minutes", mock.Mock(return_value=(90, 80.5)))

    def replace(self, target, name: str, value) -> None:
        patcher = mock.patch.object(target, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def post(self, path: str, **body) -> tuple[int, dict]:
        response = rental_app.app.test_client().post(f"/internal/{path}", json=body)
        return response.status_code, response.get_json()

    def fill_a(self) -> None:
        fill(self.storage, A, GROUP_A, ANNA, BEN, (LAKE, SHARED))

    def fill_b(self) -> None:
        fill(self.storage, B, GROUP_B, BEN, CARLA, (FOREST, SHARED))

    def export(self) -> dict:
        status, part = self.post("backup/export", scope_id=A, group_id=GROUP_A)
        self.assertEqual(status, 200)
        return part

    def delete(self, scope: str = A, group: str | None = GROUP_A, **body) -> tuple[int, dict]:
        return self.post("backup/delete", scope_id=scope, group_id=group, **body)

    def restore(self, part: object, scope: str = A, group: str | None = GROUP_A, **body) -> tuple[int, dict]:
        return self.post("backup/import", part=part, from_scope=A, to_scope=scope, to_group_id=group, **body)

    def say(self, message: str) -> tuple[int, dict]:
        return self.post("handle", scope_id=A, group_id=GROUP_A, sender=ANNA, message=message)

    def delete_and_say(self) -> None:
        """The chat is deleted, and its next message lifts the block before the work ends."""
        self.assertEqual(self.delete()[0], 200)
        self.assertTrue(self.say("deutsch")[1]["reply"])
        self.assertFalse(scope_guard.is_blocked(A))
        self.new_chat = self.rows_of_a()

    def delete_and_restore(self) -> None:
        part = self.export()
        self.assertEqual(self.delete()[0], 200)
        self.assertEqual(self.restore(part)[0], 200)

    def dump(self, without: tuple[str, ...] = SHARED_STATE) -> dict[str, list[tuple]]:
        with closing(sqlite3.connect(self.storage.db_path)) as conn:
            tables = conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name != 'sqlite_sequence'"
            ).fetchall()
            found = {table: sorted(conn.execute(f"SELECT * FROM {table}").fetchall(), key=repr) for (table,) in tables}
        return {table: rows for table, rows in found.items() if rows and table not in without}

    def rows_of_a(self) -> dict[str, int]:
        return self.storage.backup_count(A, GROUP_A)

    def send_all(self) -> None:
        while not rental_app.outbound_messages.empty():
            rental_app._send_next()

    def groups_told(self) -> list[str]:
        self.send_all()
        return [call.args[0] for call in self.signal.send_group_message.mock_calls]


class CopyTests(unittest.TestCase):
    def test_the_guard_is_the_same_in_every_bot(self) -> None:
        with open(os.path.join(HERE, "scope_guard.py"), "rb") as handle:
            own = handle.read()
        for bot in ("HouseChoreTracker", "HouseExpenseTracker"):
            path = os.path.join(HERE, "..", bot, "scope_guard.py")
            if os.path.exists(path):
                with open(path, "rb") as handle:
                    self.assertEqual(handle.read(), own, bot)


class CountTests(EndpointTestCase):
    def test_amounts_and_summary(self) -> None:
        self.fill_a()
        before = self.dump(())
        status, answer = self.post("backup/count", scope_id=A, group_id=GROUP_A, language="en")
        self.assertEqual((status, answer["language"]), (200, "en"))
        self.assertEqual(answer["summary"], ["2 listings", "1 trips", "1 requirements", "2 listing details"])
        shared = sum(answer["counts"].get(table, 0) for table in ("chat_groups", "bot_state", "contacts"))
        self.assertEqual(answer["total"], sum(answer["counts"].values()) - shared)
        self.assertEqual(self.dump(()), before)
        answer = self.post("backup/count", scope_id=A, group_id=GROUP_A)[1]
        self.assertEqual((answer["language"], answer["summary"][0]), ("de", "2 Unterkünfte"))

    def test_a_merely_registered_chat_is_empty(self) -> None:
        self.storage.register_group(GROUP_A)
        answer = self.post("backup/count", scope_id=A, group_id=GROUP_A, language="de")[1]
        self.assertEqual((answer["total"], answer["summary"]), (0, []))


class DeleteTests(EndpointTestCase):
    def test_export_then_delete_leaves_only_the_other_chat(self) -> None:
        self.fill_b()
        before = self.dump(())
        self.fill_a()
        part = self.export()
        self.assertEqual(set(part), {"version", "tables", "counts", "digest"})
        self.assertEqual(self.delete(digest=part["digest"]), (200, {"status": "deleted"}))
        self.assertEqual(self.dump(()), before)
        self.assertEqual(scope_guard.blocked(), [A])

    def test_a_changed_digest_deletes_nothing(self) -> None:
        self.fill_a()
        digest = self.export()["digest"]
        self.storage.bump_command_usage(A, ANNA, "list")
        before = self.dump(())
        self.assertEqual(self.delete(digest=digest), (409, {"error": "changed"}))
        self.assertEqual(self.dump(()), before)
        self.assertFalse(scope_guard.is_blocked(A), "the chat still has its data")

    def test_a_chat_without_data(self) -> None:
        self.assertEqual(self.delete(digest=self.export()["digest"]), (200, {"status": "deleted"}))
        self.assertEqual(self.delete(), (200, {"status": "deleted"}))

    def test_a_repeated_delete_is_not_reported_as_changed(self) -> None:
        self.fill_a()
        digest = self.export()["digest"]
        self.delete(digest=digest)
        self.assertEqual(self.delete(digest=digest), (200, {"status": "deleted"}))
        scope_guard.unblock(A)  # as after a restart of the bot
        self.assertEqual(self.delete(digest=digest), (200, {"status": "deleted"}))

    def test_scope_is_required(self) -> None:
        for path in ("count", "export", "delete"):
            self.assertEqual(self.post(f"backup/{path}", scope_id=None), (400, {"error": "scope_id required"}))


class OvertakenHandleTests(EndpointTestCase):
    def test_a_message_overtaken_by_the_deletion_leaves_nothing(self) -> None:
        self.fill_a()
        written = []

        def handle(*args, **kwargs):
            self.assertEqual(self.delete()[0], 200)
            reply = handle_command(*args, **kwargs)
            written.append(self.dump())
            return reply

        with mock.patch.object(rental_app, "handle_command", handle):
            answer = self.say("deutsch")
        self.assertTrue(written[0], "the late message must write something for this test to mean anything")
        self.assertEqual(answer, (200, {"status": "processed", "reply": ""}))
        self.assertEqual(self.dump(), {})
        self.assertTrue(scope_guard.is_blocked(A))

    def test_a_failed_clean_up_still_gives_no_reply(self) -> None:
        def handle(*args, **kwargs):
            self.delete()
            self.replace(self.storage, "backup_delete", mock.Mock(side_effect=sqlite3.OperationalError("locked")))
            return "late"

        with mock.patch.object(rental_app, "handle_command", handle):
            with self.assertLogs(rental_app.app.logger, "ERROR"):
                self.assertEqual(self.say("help"), (200, {"status": "processed", "reply": ""}))

    def test_the_next_message_lifts_the_guard(self) -> None:
        self.delete()
        self.assertTrue(self.say("deutsch")[1]["reply"])
        self.assertFalse(scope_guard.is_blocked(A))
        self.assertTrue(self.storage.has_language(A))


class SendLoopTests(EndpointTestCase):
    def test_queued_messages_to_deleted_chats_are_dropped(self) -> None:
        for scope in (A, NEW, f"dm:{ANNA}", B, f"dm:{BEN}"):
            rental_app._notify_scope(scope, "hi")
        for scope, group in ((A, GROUP_A), (NEW, GROUP_NEW), (f"dm:{ANNA}", None)):
            self.delete(scope, group)
        self.send_all()
        self.signal.send_group_message.assert_called_once_with(GROUP_B, "hi")
        self.signal.send_message.assert_called_once_with(BEN, "hi")
        self.whatsapp.send_message.assert_not_called()
        self.assertEqual(rental_app.outbound_messages.unfinished_tasks, 0)

    def test_after_the_next_message_only_new_alerts_are_sent(self) -> None:
        rental_app._notify_scope(A, "old")
        self.delete_and_say()
        rental_app._notify_scope(A, "new")
        self.send_all()
        self.signal.send_group_message.assert_called_once_with(GROUP_A, "new")


class PollTests(EndpointTestCase):
    """The nightly poll, overtaken by a deletion of A while it reads a house of A."""

    def setUp(self) -> None:
        super().setUp()
        self.fill_b()
        self.only_b = self.dump()
        self.fill_a()

    def poll_while(self, meanwhile, url: str = LAKE) -> None:
        self.registry.url, self.registry.meanwhile = url, meanwhile
        rental_app._run_poll()
        self.assertIsNone(self.registry.meanwhile, "the poll must have read the house")

    def test_without_a_deletion_the_poll_alerts_and_writes(self) -> None:
        before = self.rows_of_a()
        self.poll_while(lambda: None)
        self.assertIn(GROUP_A, self.groups_told())
        self.assertGreater(self.rows_of_a()["listing_fact"], before["listing_fact"])

    def test_deleted_during_the_poll(self) -> None:
        self.poll_while(self.delete)
        self.assertEqual(self.rows_of_a(), {})
        self.assertEqual(set(self.groups_told()), {GROUP_B})

    def test_deleted_and_in_use_again_during_the_poll(self) -> None:
        self.poll_while(self.delete_and_say)
        self.assertEqual(self.rows_of_a(), self.new_chat)
        for table in ("listing_fact", "listing_page", "trip_check_state", "trip_requirement_result"):
            self.assertNotIn(table, self.new_chat)
        self.assertEqual(set(self.groups_told()), {GROUP_B})

    def test_a_house_outside_a_trip(self) -> None:
        with closing(self.storage._connect()) as conn:
            trip_store.delete_trip(conn, A, trip_store.list_trips(conn, A)[0].trip.id)
        self.poll_while(self.delete_and_say)
        self.assertEqual(self.rows_of_a(), self.new_chat)
        self.assertEqual(set(self.groups_told()), {GROUP_B})

    def test_deleted_and_restored_during_the_poll(self) -> None:
        # The rows are back with their ids: the old read must not change them.
        self.registry.url = LAKE
        row = self.storage._find_listing(A, "Haus 1")
        self.registry.meanwhile = self.delete_and_restore
        outcomes = rental_app.poller.poll_targets(row)
        self.assertEqual(outcomes, [])
        with closing(self.storage._connect()) as conn:
            trip = trip_store.list_trips(conn, A)[0].trip.id
            self.assertEqual(trip_store.get_check_state(conn, row["id"], trip)["total_price"], 650.0)

    def test_a_chat_restored_during_the_poll_hears_nothing_of_it(self) -> None:
        self.poll_while(self.delete_and_restore)
        self.assertEqual(set(self.groups_told()), {GROUP_B})

    def test_deleted_after_the_reads_before_the_alerts(self) -> None:
        after_poll = requirement_check.after_poll

        def overtaken(*args, **kwargs):
            alerts = after_poll(*args, **kwargs)
            self.delete_and_say()
            return [*alerts, (A, "House 1 no longer meets"), (B, "House 1 no longer meets")]

        with mock.patch.object(requirement_check, "after_poll", overtaken):
            rental_app._run_poll()
        self.assertEqual(self.rows_of_a(), self.new_chat)
        self.assertEqual(set(self.groups_told()), {GROUP_B})

    def test_a_failed_poll_is_cleaned_up_too(self) -> None:
        def fail(*args):
            self.delete()
            self.storage.set_language(A, "de")
            raise ValueError

        with mock.patch.object(rental_app.poller, "poll_all", fail), self.assertRaises(ValueError):
            rental_app._run_poll()
        self.assertEqual(self.dump(), self.only_b)
        self.assertTrue(scope_guard.is_blocked(A), "background work never lifts the guard")


class BrowserTests(EndpointTestCase):
    """The browser loop, overtaken by a deletion of A while the page loads."""

    NOW = datetime(2027, 3, 3, 10, 0, tzinfo=page_tiers.BERLIN).astimezone(timezone.utc)
    CHECK_IN = date(2027, 7, 3)

    def setUp(self) -> None:
        super().setUp()
        self.watch(A)

    def watch(self, scope: str) -> None:
        self.storage.add_listing(scope, "Hütte", FEWO, "json_ld", self.CHECK_IN, self.CHECK_IN + timedelta(days=7), 4,
                                 ScrapeResult(), None, None, added_by=ANNA)

    def tick_while(self, meanwhile) -> None:
        """A round as browser_sites.tick does it: list, load, save the answer, poll again, report."""

        def tick(storage, poller, now, report, **kwargs):
            rows = storage.list_all_active_listings()
            meanwhile()
            storage.add_read(now, "fewo-direkt.de", "answered", rows[0]["id"], tier=2, loaded=True)
            storage.save_page_answer(FEWO, self.CHECK_IN.isoformat(), 7, 4, "free", 700.0, "EUR", {}, now)
            report([outcome for row in rows for outcome in poller.poll_targets(row)], [A], True)

        with mock.patch.object(browser_sites, "tick", tick):
            rental_app._browser_round()

    def answers(self) -> int:
        return len(self.dump().get("page_answers", []))

    def test_with_the_real_loader(self) -> None:
        def load(url, wait_for, *args, **kwargs):
            self.delete_and_say()
            return LoadResult("ok", "Deine Daten sind verfügbar\nDer aktuelle Preis beträgt 700 €", None)

        env = {"PAGE_READER_URL": "http://mini.test", "PAGE_READER_TOKEN": "t"}
        with mock.patch.dict(os.environ, env), mock.patch.object(browser_sites, "now", lambda: self.NOW), \
                mock.patch("page_reader_client.load", load):
            rental_app._browser_round()
        self.assertEqual((self.groups_told(), self.answers()), ([], 0))
        self.assertEqual(self.rows_of_a(), self.new_chat)

    def test_without_a_deletion_the_chat_gets_the_price(self) -> None:
        self.tick_while(lambda: None)
        self.assertEqual((self.groups_told(), self.answers()), ([GROUP_A], 1))

    def test_deleted_during_the_load(self) -> None:
        self.tick_while(self.delete)
        self.assertEqual((self.groups_told(), self.dump()), ([], {}))

    def test_deleted_and_in_use_again_during_the_load(self) -> None:
        self.tick_while(self.delete_and_say)
        self.assertEqual((self.groups_told(), self.answers()), ([], 0))
        self.assertEqual(self.rows_of_a(), self.new_chat)
        with closing(self.storage._connect()) as conn:
            self.assertEqual([tuple(row) for row in conn.execute("SELECT listing_id FROM reads")], [(None,)])

    def test_another_chat_with_the_same_house_still_gets_the_price(self) -> None:
        self.watch(B)
        self.tick_while(self.delete_and_say)
        self.assertEqual((self.groups_told(), self.answers()), ([GROUP_B], 1))

    def test_deleted_and_restored_during_the_load(self) -> None:
        self.tick_while(self.delete_and_restore)
        self.assertEqual(self.groups_told(), [])
        self.assertEqual(self.rows_of_a()["listings"], 1)

    def test_a_failed_round_is_cleaned_up_too(self) -> None:
        def fail() -> None:
            self.delete()
            self.storage.set_language(A, "de")
            raise ValueError

        with self.assertLogs(rental_app.app.logger, "ERROR"):
            self.tick_while(fail)
        self.assertEqual(self.dump(), {})


class ImportTests(EndpointTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.fill_a()
        self.part = self.export()
        self.delete(digest=self.part["digest"])

    def test_dry_run_gives_the_amounts_and_changes_nothing(self) -> None:
        status, preview = self.restore(self.part, dry_run=True)
        self.assertEqual((status, set(preview), preview["members"]), (200, {"counts", "members"}, []))
        self.assertEqual(preview["counts"]["listings"], 2)
        self.assertEqual(self.dump(), {})
        self.assertTrue(scope_guard.is_blocked(A))
        self.assertEqual(self.restore(self.part), (200, preview))

    def test_import_brings_the_data_back_and_lifts_the_guard(self) -> None:
        with mock.patch.object(self.storage, "backup_import", wraps=self.storage.backup_import) as imported:
            self.assertEqual(self.restore(self.part)[0], 200)
        self.assertEqual(imported.call_args.args[4].tzinfo, timezone.utc)
        self.assertEqual(self.export()["tables"]["listings"], self.part["tables"]["listings"])
        self.assertFalse(scope_guard.is_blocked(A))

    def test_undo_of_an_import(self) -> None:
        self.restore(self.part, NEW, GROUP_NEW)
        self.assertEqual(self.delete(NEW, GROUP_NEW), (200, {"status": "deleted"}))
        self.assertEqual(self.dump(), {})
        self.assertEqual(self.restore(self.part, NEW, GROUP_NEW)[0], 200)
        self.assertFalse(scope_guard.is_blocked(NEW))

    def test_a_target_in_use_is_refused(self) -> None:
        self.fill_b()
        before = self.dump(())
        for dry_run in (True, False):
            self.assertEqual(self.restore(self.part, B, GROUP_B, dry_run=dry_run), (409, {"error": "in_use"}))
        self.assertEqual(self.dump(()), before)

    def test_an_unreadable_part_is_refused_with_the_reason(self) -> None:
        cut_off = {**self.part, "tables": {**self.part["tables"], "listings": self.part["tables"]["listings"][:1]}}
        for part, reason in (
            (cut_off, "wrong number of rows for listings"),
            ({**self.part, "version": 99}, "unknown version 99"),
            (None, "damaged"),
        ):
            status, answer = self.restore(part)
            self.assertEqual((status, answer["error"], set(answer)), (422, "refused", {"error", "reason"}))
            self.assertIn(reason, answer["reason"])
        self.assertEqual(self.dump(), {})
        self.assertTrue(scope_guard.is_blocked(A))

    def test_scopes_are_required(self) -> None:
        answer = self.post("backup/import", part=self.part, from_scope=A)
        self.assertEqual(answer, (400, {"error": "from_scope and to_scope required"}))


class MigrateTests(EndpointTestCase):
    def test_moving_into_a_deleted_chat_lifts_the_guard(self) -> None:
        self.fill_b()
        self.delete()
        status, _ = self.post(
            "migrate", from_scope=B, to_scope=A, sender=BEN, from_group_id=GROUP_B, to_group_id=GROUP_A
        )
        self.assertEqual(status, 200)
        self.assertFalse(scope_guard.is_blocked(A))


if __name__ == "__main__":
    unittest.main()
