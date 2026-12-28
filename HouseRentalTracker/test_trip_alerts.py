import os
import shutil
import tempfile
import unittest
from datetime import date

import trip_planner
import trip_store as ts
from commands import format_change_message, format_trip_over_message
from scrape_types import ScrapeResult
from storage import Storage
from trip_planner import CheckTarget

S = "chatA"
RESULT = ScrapeResult(available=True, price_per_night=100.0, total_price=700.0)


class TripAlertTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.storage = Storage(os.path.join(self.dir, "t.db"))
        self.storage.set_language(S, "en")

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def _trip(self, name="Skiing", start=date(2027, 2, 14), end=date(2027, 2, 21), guests=6):
        with self.storage._connect() as conn:
            ts.ensure_schema(conn)
            t = ts.create_trip(conn, S, name, start, end, guests)
            return t

    def test_without_target_unchanged(self):
        plain = format_change_message(self.storage, S, "House", RESULT)
        self.assertTrue(plain.startswith("📢 Change for 'House':"))
        own = CheckTarget(None, date(2027, 3, 1), date(2027, 3, 8), 2, (0, 0))
        self.assertEqual(format_change_message(self.storage, S, "House", RESULT, own), plain)

    def test_trip_line_en(self):
        t = self._trip()
        target = CheckTarget(t.id, t.start_date, t.end_date, 6, (0, 0))
        msg = format_change_message(self.storage, S, "House", RESULT, target)
        first = msg.splitlines()[0]
        self.assertIn("Skiing", first)
        self.assertIn("14–21 February", first)
        self.assertIn("6 guests", first)
        self.assertIn("Change for 'House'", msg)

    def test_trip_line_de(self):
        self.storage.set_language(S, "de")
        t = self._trip()
        target = CheckTarget(t.id, t.start_date, t.end_date, 6, (0, 0))
        first = format_change_message(self.storage, S, "House", RESULT, target).splitlines()[0]
        self.assertIn("Skiing", first)
        self.assertIn("14.–21. Februar", first)
        self.assertIn("6 Gäste", first)

    def test_trip_over_notice(self):
        t = self._trip()
        msg = format_trip_over_message(self.storage, S, t)
        self.assertIn("Skiing", msg)
        self.assertIn("over", msg)
        self.storage.set_language(S, "de")
        self.assertIn("vorbei", format_trip_over_message(self.storage, S, t))

    def test_ended_announced_once(self):
        t = self._trip()
        today = date(2027, 2, 22)
        self.assertEqual([x.id for x in trip_planner.ended_trips_to_announce(self.storage, today)], [t.id])
        trip_planner.mark_ended_notified(self.storage, S, t.id, today)
        self.assertEqual(trip_planner.ended_trips_to_announce(self.storage, today), [])


if __name__ == "__main__":
    unittest.main()
