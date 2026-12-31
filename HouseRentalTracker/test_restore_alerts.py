"""Spec 016 FR21: a restored chat hears nothing of what happened while it was deleted."""

import os
import time
import unittest
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from unittest import mock

import browser_sites
import page_store
import requirement_check
import requirement_llm
import requirement_store
import scope_guard
import test_backup_endpoints as endpoints
import trip_store
from bot_registry import runtime_bot_id
from page_reader_client import LoadResult
from poller import Poller
from requirement_llm import PageAnswer
from requirement_parse import Condition
from scrape_types import ScrapeResult
from test_scope_backup import A, ANNA, GROUP_A, GROUP_NEW, LAKE, NEW

rental_app = endpoints.rental_app
STAY = (date(2027, 7, 3), date(2027, 7, 10))
OTHER_STAY = (date(2027, 8, 7), date(2027, 8, 14))
CHEAP = Condition(kind="number", subject="total_price", op="<=", number=800.0, unit="EUR")
SAUNA = Condition(kind="yes_no", subject="amenity:sauna", wanted=True)
WEEKS = timedelta(weeks=3)


def result(price: float | None, **fields) -> ScrapeResult:
    return ScrapeResult(available=True, total_price=price, **fields)


class RestoreTestCase(endpoints.EndpointTestCase):
    """One house of chat A, last read three weeks ago for 700 €."""

    url = LAKE

    def setUp(self) -> None:
        super().setUp()
        self.registry = mock.Mock()
        self.reads(result(700.0))
        self.replace(rental_app, "registry", self.registry)
        self.replace(rental_app, "poller", Poller(self.storage, self.registry, today=lambda: endpoints.TODAY))
        self.storage.set_language(A, "en")
        self.storage.set_bot_id(A, runtime_bot_id())
        self.storage.add_admin(A, ANNA)

    def reads(self, *results: ScrapeResult) -> None:
        """What the next checks find; the last one stays."""
        self.registry.scrape.side_effect = [*results[:-1], *[results[-1]] * 20]

    def sql(self, statement: str, params: tuple = ()) -> list:
        with closing(self.storage._connect()) as conn:
            rows = [tuple(row) for row in conn.execute(statement, params)]
            conn.commit()
        return rows

    def add_house(self, price: float | None = 700.0) -> int:
        self.storage.add_listing(A, "Haus", self.url, "json_ld", *STAY, 4,
                                 result(price) if price else ScrapeResult(), None, None, added_by=ANNA)
        return self.storage._find_listing(A, "Haus")["id"]

    def add_trip(self, listing_id: int, stay=OTHER_STAY, price: float = 700.0, needs: Condition | None = None) -> int:
        with closing(self.storage._connect()) as conn:
            trip = trip_store.create_trip(conn, A, "Sommer", *stay, 4)
            trip_store.add_to_trips(conn, A, listing_id, [trip.id])
            trip_store.save_check_state(conn, A, listing_id, trip.id, {"available": True, "total_price": price,
                                                                      "currency": "EUR"}, None, None, "")
            if needs:
                new, _ = requirement_store.put(conn, A, trip.id, "Wunsch", needs)
                requirement_store.save_results(conn, A, trip.id, listing_id, {f"req:{new.id}": ("met", "700 €")}, "")
        return trip.id

    def age(self, by: timedelta = WEEKS) -> None:
        """The reads were made that long ago: in UTC, requirement results in the server's own time."""
        read_at = (datetime.now(timezone.utc) - by).strftime("%Y-%m-%d %H:%M:%S")
        self.sql("UPDATE listings SET last_checked_at = ?", (read_at,))
        self.sql("UPDATE trip_check_state SET last_checked_at = ?", (read_at,))
        self.sql("UPDATE trip_requirement_result SET checked_at = ?",
                 ((datetime.now() - by).isoformat(timespec="seconds"),))

    def delete_and_restore(self, scope: str = A, group: str = GROUP_A) -> None:
        part = self.export()
        self.assertEqual(self.delete()[0], 200)
        self.assertEqual(self.restore(part, scope, group)[0], 200)

    def poll(self) -> list[str]:
        """One nightly check; returns the messages it sent."""
        self.signal.reset_mock()
        rental_app._run_poll()
        self.send_all()
        return [call.args[1] for call in self.signal.send_group_message.mock_calls]

    def value(self, statement: str):
        return self.sql(statement)[0][0]


class PriceTests(RestoreTestCase):
    def test_a_change_in_the_gap_is_saved_silently_and_the_next_one_announced(self) -> None:
        self.add_house()
        self.age()
        self.delete_and_restore()
        self.reads(result(800.0), result(900.0))
        self.assertEqual(self.poll(), [])
        self.assertEqual(self.value("SELECT total_price FROM listings"), 800.0)
        self.assertEqual(self.value("SELECT COUNT(*) FROM listing_changes"), 2)
        messages = self.poll()
        self.assertEqual(len(messages), 1)
        self.assertIn("900", messages[0])

    def test_without_a_restore_the_same_change_is_announced(self) -> None:
        self.add_house()
        self.age()
        self.reads(result(800.0))
        self.assertEqual(len(self.poll()), 1)

    def test_a_failed_check_does_not_use_up_the_silent_one(self) -> None:
        self.add_house()
        self.age()
        self.delete_and_restore()
        self.reads(ScrapeResult(read_failed=True, error="down"), ScrapeResult(fallback_failed=True), result(800.0),
                   result(900.0))
        self.assertEqual([len(self.poll()) for _ in range(4)], [0, 0, 0, 1])

    def test_the_dates_of_a_trip(self) -> None:
        self.add_trip(self.add_house())
        self.age()
        self.delete_and_restore()
        self.reads(ScrapeResult(fallback_failed=True), result(800.0), result(900.0))
        self.assertEqual([len(self.poll()) for _ in range(3)], [0, 0, 1])

    def test_a_trip_for_the_same_stay_compares_with_the_house(self) -> None:
        self.add_trip(self.add_house(), STAY)
        self.sql("DELETE FROM trip_check_state")
        self.age()
        self.delete_and_restore()
        self.reads(result(800.0), result(900.0))
        self.assertEqual([len(self.poll()) for _ in range(2)], [0, 1])

    def test_a_check_by_hand_still_shows_the_change(self) -> None:
        self.add_house()
        self.age()
        self.delete_and_restore()
        self.reads(result(800.0))
        self.assertIn("800", str(self.say("check")[1]["reply"]))


class RequirementTests(RestoreTestCase):
    def in_timezone(self, name: str) -> None:
        patcher = mock.patch.dict(os.environ, {"TZ": name})
        patcher.start()
        time.tzset()
        self.addCleanup(time.tzset)
        self.addCleanup(patcher.stop)

    def changed_in_the_gap(self, zone: str) -> None:
        self.in_timezone(zone)
        self.add_trip(self.add_house(), needs=CHEAP)
        self.age(timedelta(minutes=30))
        self.delete_and_restore()
        self.reads(result(900.0), result(750.0))
        self.assertEqual(self.poll(), [])
        self.assertEqual(self.value("SELECT result FROM trip_requirement_result WHERE req_key != 'guests'"), "not_met")
        self.assertEqual(len(self.poll()), 2, "the price and the requirement")

    # Results carry the server's own time: neither zone may shift them past the restore.
    def test_a_result_that_changed_in_the_gap_is_saved_silently(self) -> None:
        self.changed_in_the_gap("Europe/Berlin")

    def test_the_same_west_of_greenwich(self) -> None:
        self.changed_in_the_gap("America/New_York")

    def test_an_old_result_is_held_back_even_if_the_price_was_read_since(self) -> None:
        self.add_trip(self.add_house(), needs=CHEAP)
        self.in_timezone("Europe/Berlin")
        self.age(timedelta(minutes=30))
        self.delete_and_restore()
        self.reads(result(900.0))
        self.assertIn("900", str(self.say("check")[1]["reply"]))  # decides no requirement
        self.assertEqual(self.poll(), [])
        self.assertEqual(self.value("SELECT result FROM trip_requirement_result WHERE req_key != 'guests'"), "not_met")

    def test_a_result_decided_again_from_an_old_price_is_held_back(self) -> None:
        trip_id = self.add_trip(self.add_house(), needs=CHEAP)
        self.age()
        self.delete_and_restore()
        with closing(self.storage._connect()) as conn:
            trip = trip_store._get(conn, A, trip_id)
        requirement_check.check_trip(self.storage, A, trip, lookups_ok=False)
        self.reads(result(900.0))
        self.assertEqual(self.poll(), [])


class AfterImportTests(RestoreTestCase):
    def test_only_ended_trips_are_marked_as_announced(self) -> None:
        self.add_house()
        yesterday = date.today() - timedelta(days=1)
        for name, end in (("over", yesterday), ("last day", date.today())):
            with closing(self.storage._connect()) as conn:
                trip_store.create_trip(conn, A, name, yesterday, end, 4)
        self.age()
        self.delete_and_restore()
        self.assertEqual(self.sql("SELECT name, ended_notified IS NOT NULL FROM trips ORDER BY name"),
                         [("last day", 0), ("over", 1)])
        self.assertEqual(self.poll(), [])

    def test_untold_stay_changes_count_as_told(self) -> None:
        house = self.add_house()
        self.storage.add_stay_change(house, "2027-07-03", 7, "free", 650.0, False, datetime(2026, 12, 1))
        self.delete_and_restore()
        self.assertEqual(self.value("SELECT COUNT(*) FROM stay_changes"), 1)
        self.assertEqual(self.storage.unsent_stay_changes(house), [])

    def test_the_newest_restore_counts_and_goes_with_the_chat(self) -> None:
        self.add_house()
        key = "SELECT key, value FROM bot_state WHERE key LIKE 'restored_at:%'"
        part = self.export()
        self.delete()
        self.storage.backup_import(part, A, A, GROUP_A, datetime(2027, 1, 5, 12), dry_run=True)
        self.assertEqual(self.sql(key), [])
        for scope, group, now in ((A, GROUP_A, datetime(2027, 1, 5, 12)), (NEW, GROUP_NEW, datetime(2027, 2, 5, 12))):
            self.delete()
            self.storage.backup_import(part, A, scope, group, now)
            self.assertEqual(self.sql(key), [(f"restored_at:{scope}", now.isoformat() + "+00:00")])
            part = self.storage.backup_export(scope, group)
            self.assertEqual(len(part["tables"]["bot_state"]), 1)
        self.storage.move_scope(NEW, A, GROUP_NEW, GROUP_A)
        self.assertEqual([row[0] for row in self.sql(key)], [f"restored_at:{A}"])
        self.delete()
        self.assertEqual(self.sql(key), [])


class BrowserTests(RestoreTestCase):
    """A site only the browser reads. Its stored answers are not in the backup."""

    url = endpoints.FEWO

    def setUp(self) -> None:
        super().setUp()
        env = mock.patch.dict(os.environ, {"PAGE_READER_URL": "http://mini.test", "PAGE_READER_TOKEN": "t"})
        env.start()
        self.addCleanup(env.stop)
        self.registry.scrape.side_effect = lambda *args, **kwargs: ScrapeResult()
        self.day = endpoints.BrowserTests.NOW

    def browse(self, price: int) -> list[str]:
        """The next day's browser round finds this price."""
        self.day += timedelta(days=1)
        text = f"Deine Daten sind verfügbar\nDer aktuelle Preis beträgt {price} €"
        self.signal.reset_mock()
        with mock.patch.object(browser_sites, "now", lambda: self.day), \
                mock.patch("page_reader_client.load", lambda *args, **kwargs: LoadResult("ok", text, None)):
            rental_app._browser_round()
        self.send_all()
        return [call.args[1] for call in self.signal.send_group_message.mock_calls]

    def poll(self) -> list[str]:
        with mock.patch.object(browser_sites, "now", lambda: self.day):
            return super().poll()

    def test_the_first_browser_read_after_a_restore_is_silent(self) -> None:
        self.add_house()
        self.age()
        self.delete_and_restore()
        self.assertEqual(self.poll(), [])  # no answer yet: keeps the old price, so nothing is used up
        self.assertEqual(self.browse(800), [])
        self.assertEqual(self.value("SELECT total_price FROM listings"), 800.0)
        self.assertEqual(self.poll(), [])
        self.assertEqual(len(self.browse(900)), 1)

    def test_a_house_never_read_gets_its_first_price(self) -> None:
        self.add_house(None)
        self.age()
        self.delete_and_restore()
        self.assertEqual(self.poll(), [])
        messages = self.browse(800)
        self.assertEqual(len(messages), 1)
        self.assertIn("First check", messages[0])

    def test_a_chat_that_asks_gets_the_answer(self) -> None:
        self.add_house()
        self.age()
        self.delete_and_restore()
        self.storage.ask_page_answer(self.url, STAY[0].isoformat(), 7, 4, A, self.day)
        self.assertEqual(len(self.browse(800)), 1)


class LateAnswerTests(RestoreTestCase):
    """The chat is deleted and used again while the LLM reads the page for a requirement."""

    def test_nothing_is_written_after_the_deletion(self) -> None:
        house = self.add_house()
        self.add_trip(house, needs=SAUNA)
        with closing(self.storage._connect()) as conn:
            page_store.keep(conn, A, house, "Haus mit Sauna", "2027-03-01 08:00:00")
        self.age()

        def ask(*args) -> PageAnswer:
            self.delete_and_say()
            return PageAnswer("has", "mit Sauna")

        self.replace(requirement_llm, "_ask", mock.Mock(side_effect=ask))
        self.assertEqual(self.poll(), [])
        requirement_llm._ask.assert_called_once()
        self.assertEqual(self.sql("SELECT * FROM requirement_page_answer"), [])
        self.assertEqual(self.sql("SELECT * FROM trip_requirement_result"), [])
        self.assertEqual(self.rows_of_a(), self.new_chat)


if __name__ == "__main__":
    unittest.main()
