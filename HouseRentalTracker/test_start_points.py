import tempfile
import unittest
from pathlib import Path
from unittest import mock

import start_points
import trip_planner
from start_points import AskForStart, StartPoint, normalize_start, start_points as resolve


class FakeStorage:
    def __init__(self, origin=("Stuttgart", 48.7758, 9.1829)):
        self.origin = origin

    def get_drive_origin(self, scope_id):
        return self.origin


COORDS = {"München": (48.1, 11.5), "Köln": (50.9, 6.9), "Stuttgart": (48.7, 9.1)}


def fake_geocode(q):
    return COORDS.get(q)


class StartPointTests(unittest.TestCase):
    def setUp(self):
        # default: no trips; tests that need trips patch it again
        p = mock.patch.object(trip_planner, "trip_start_addresses", return_value=[])
        p.start()
        self.addCleanup(p.stop)

    def test_trip_start_used(self):
        with mock.patch.object(trip_planner, "trip_start_addresses", return_value=[("Skiing", "München")]):
            r = resolve(FakeStorage(), "g", 3, geocode_fn=fake_geocode)
        self.assertEqual(r, [StartPoint("Skiing", "München", (48.1, 11.5))])

    def test_two_trips_two_starts(self):
        trips = [("Skiing", "München"), ("Summer", "Köln")]
        with mock.patch.object(trip_planner, "trip_start_addresses", return_value=trips):
            r = resolve(FakeStorage(), "g", 3, geocode_fn=fake_geocode)
        self.assertEqual([p.label for p in r], ["Skiing", "Summer"])
        self.assertEqual([p.name for p in r], ["München", "Köln"])

    def test_explicit_only_and_trip_source_untouched(self):
        trips = [("Skiing", "München")]
        with mock.patch.object(trip_planner, "trip_start_addresses", return_value=trips) as m:
            r = resolve(FakeStorage(), "g", 3, explicit="Stuttgart", geocode_fn=fake_geocode)
        self.assertEqual(r, [StartPoint("Stuttgart", "Stuttgart", (48.7, 9.1))])
        m.assert_not_called()
        self.assertEqual(trips, [("Skiing", "München")])

    def test_trip_source_gets_storage_scope_listing(self):
        st = FakeStorage()
        with mock.patch.object(trip_planner, "trip_start_addresses", return_value=[]) as m:
            resolve(st, "g", 3, geocode_fn=fake_geocode)
        m.assert_called_once_with(st, "g", 3)

    def test_unresolvable_trip_address_skipped(self):
        trips = [("Skiing", "Nowhere"), ("Summer", "Köln")]
        with mock.patch.object(trip_planner, "trip_start_addresses", return_value=trips):
            r = resolve(FakeStorage(), "g", 3, geocode_fn=fake_geocode)
        self.assertEqual([p.label for p in r], ["Summer"])

    def test_no_trips_falls_back_to_chat_origin(self):
        with mock.patch.object(trip_planner, "trip_start_addresses", return_value=[]):
            r = resolve(FakeStorage(), "g", 3, geocode_fn=fake_geocode)
        self.assertEqual(r, [StartPoint("Stuttgart", "Stuttgart", (48.7758, 9.1829))])

    def test_no_start_asks(self):
        self.assertIsInstance(resolve(FakeStorage(origin=None), "g", 3, geocode_fn=fake_geocode), AskForStart)

    def test_unknown_explicit_asks(self):
        self.assertIsInstance(resolve(FakeStorage(), "g", 3, explicit="Nowhere", geocode_fn=fake_geocode), AskForStart)

    def test_normalize(self):
        self.assertEqual(normalize_start("  München  Hbf "), "münchen hbf")


if __name__ == "__main__":
    unittest.main()
