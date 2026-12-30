import os
import shutil
import tempfile
import unittest
from datetime import date
from unittest import mock

import poller as poller_mod
import trip_store as ts
from poller import Poller
from scrape_types import ScrapeResult
from storage import Storage

TODAY = date(2027, 1, 10)
S = "chatA"


class StubRegistry:
    def __init__(self, price=100.0):
        self.calls = []
        self.price = price

    def scrape(self, url, check_in, check_out, guests, adapter_id=None, scope_id=None):
        self.calls.append((check_in, check_out, guests))
        return ScrapeResult(available=True, price_per_night=self.price, total_price=self.price * 7,
                            lat=47.0, lon=10.0, page_html="<html>x</html>", page_text="x")


class TripPollerTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.storage = Storage(os.path.join(self.dir, "t.db"))
        self.reg = StubRegistry()
        self.drive = mock.patch.object(poller_mod, "driving_time_minutes",
                                       side_effect=lambda a, b, c, d: (int(a), float(b)))
        self.drive.start()
        self.geo = mock.patch("trip_planner._default_geocode", side_effect=lambda a: {"Munich": (48.1, 11.5)}.get(a))
        self.geo.start()
        self.poller = Poller(self.storage, self.reg, today=lambda: TODAY)

    def tearDown(self):
        mock.patch.stopall()
        shutil.rmtree(self.dir, ignore_errors=True)

    def listing(self, label="1"):
        with self.storage._connect() as c:
            c.execute("INSERT INTO listings (scope_id,label,url,adapter_id,check_in,check_out,guests) "
                      "VALUES (?,?,'http://x','a','2027-03-01','2027-03-08',4)", (S, label))
            c.commit()
            return c.execute("SELECT * FROM listings WHERE label=?", (label,)).fetchone()

    def trip(self, name, start, end, listing, guests=None, address=None):
        with self.storage._connect() as c:
            ts.ensure_schema(c)
            t = ts.create_trip(c, S, name, start, end, guests, address)
            ts.add_to_trips(c, S, listing["id"], [t.id])
            return t

    def row(self, lid):
        with self.storage._connect() as c:
            return c.execute("SELECT * FROM listings WHERE id=?", (lid,)).fetchone()

    def test_fr15_two_trips_two_scrapes(self):
        l = self.listing()
        self.trip("Skiing", date(2027, 2, 14), date(2027, 2, 21), l, guests=6)
        self.trip("Summer", date(2027, 7, 1), date(2027, 7, 8), l)
        outs = self.poller.poll_targets(self.row(l["id"]))
        self.assertEqual(len(outs), 2)
        self.assertEqual(self.reg.calls, [
            (date(2027, 2, 14), date(2027, 2, 21), 6),
            (date(2027, 7, 1), date(2027, 7, 8), 4)])
        self.assertEqual({o.trip_id is not None for o in outs}, {True})

    def test_no_trip_scraped_once_with_own_dates(self):
        l = self.listing()
        outs = self.poller.poll_targets(self.row(l["id"]))
        self.assertEqual(self.reg.calls, [(date(2027, 3, 1), date(2027, 3, 8), 4)])
        self.assertIsNone(outs[0].trip_id)

    def test_fr19_drive_from_trip_origin_and_state_not_on_listing(self):
        l = self.listing()
        t = self.trip("Skiing", date(2027, 2, 14), date(2027, 2, 21), l, address="Munich")
        out = self.poller.poll_targets(self.row(l["id"]))[0]
        self.assertEqual(out.drive, (48, 11.5))
        with self.storage._connect() as c:
            st = ts.get_check_state(c, l["id"], t.id)
        self.assertEqual((st["drive_minutes"], st["drive_km"]), (48, 11.5))
        self.assertIsNone(self.row(l["id"])["last_checked_at"])

    def test_first_trip_check_tells_the_prices_then_only_changes(self):
        l = self.listing()
        self.trip("Skiing", date(2027, 2, 14), date(2027, 2, 21), l)
        first = self.poller.poll_targets(self.row(l["id"]))[0]
        self.assertTrue(first.changed)
        self.assertTrue(first.first_read)  # nothing was read for the trip's dates before
        again = self.poller.poll_targets(self.row(l["id"]))[0]
        self.assertFalse(again.changed)
        self.assertFalse(again.first_read)
        self.reg.price = 120.0
        self.assertTrue(self.poller.poll_targets(self.row(l["id"]))[0].changed)

    def test_first_trip_check_of_the_same_stay_compares_with_the_listing(self):
        l = self.listing()  # 2027-03-01 to 2027-03-08, 4 guests, nothing read yet
        self.trip("Same", date(2027, 3, 1), date(2027, 3, 8), l, guests=4)
        out = self.poller.poll_targets(self.row(l["id"]))[0]
        self.assertFalse(out.first_read)
        self.assertTrue(out.changed)  # the listing row had no price; now there is one
        self.assertFalse(self.poller.poll_targets(self.row(l["id"]))[0].changed)

    def test_fr12_no_trips_same_as_before(self):
        l = self.listing()
        with mock.patch.object(self.storage, "apply_poll_result", wraps=self.storage.apply_poll_result) as ap:
            changed, result = self.poller.poll_listing_row(self.row(l["id"]))
        self.assertEqual(self.reg.calls, [(date(2027, 3, 1), date(2027, 3, 8), 4)])
        ap.assert_called_once()
        self.assertEqual(ap.call_args[0][0], l["id"])
        self.assertTrue(changed)
        self.assertEqual(self.row(l["id"])["price_per_night"], 100.0)

    def test_page_facts_once_per_poll(self):
        l = self.listing()
        self.trip("Skiing", date(2027, 2, 14), date(2027, 2, 21), l)
        self.trip("Summer", date(2027, 7, 1), date(2027, 7, 8), l)
        with mock.patch.object(self.poller, "record_page_facts") as rec:
            self.poller.poll_targets(self.row(l["id"]))
        self.assertEqual(rec.call_count, 1)

    def test_poll_all_outcomes_per_target(self):
        l = self.listing()
        self.trip("Skiing", date(2027, 2, 14), date(2027, 2, 21), l)
        self.trip("Summer", date(2027, 7, 1), date(2027, 7, 8), l)
        self.listing("2")
        outs = self.poller.poll_all(S)
        self.assertEqual(len(outs), 3)
        row, changed, result = outs[0]
        self.assertIn(outs[0].trip_id, (1, 2))

    def test_ended_trip_falls_back_to_own(self):
        l = self.listing()
        self.trip("Old", date(2026, 12, 1), date(2026, 12, 8), l)
        outs = self.poller.poll_targets(self.row(l["id"]))
        self.assertEqual(len(outs), 1)
        self.assertIsNone(outs[0].trip_id)


if __name__ == "__main__":
    unittest.main()
