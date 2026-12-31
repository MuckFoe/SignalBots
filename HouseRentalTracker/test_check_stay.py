"""Spec 011 task 9: the HomeToGo family answers one stay; the registry says how a link is read."""
from __future__ import annotations

import unittest
from datetime import date
from unittest import mock

import scrapers

CASAMUNDO = "https://www.casamundo.de/rental/950127ede8c77b30"
FEWO = "https://www.fewo-direkt.de/ferienwohnung-ferienhaus/p11203372"


def availability(is_available, ppn=None, errors=False):
    content = {"isAvailable": is_available}
    if ppn is not None:
        content["pandaTracking"] = {"ppnEur": ppn}
    return {"hasErrors": errors, "content": content}


class CheckStayTest(unittest.TestCase):
    adapter = scrapers.HomeToGoAdapter()

    def check(self, reply, nights=14):
        with mock.patch.object(scrapers, "_request_json", return_value=reply) as call:
            answer = self.adapter.check_stay(CASAMUNDO, date(2027, 8, 7), nights, 8)
        return answer, call

    def test_free_with_price_from_the_nightly_rate(self):
        answer, call = self.check(availability(True, "364"))  # the 2026-12-28 check: 364 € a night
        self.assertEqual((answer.state, answer.outcome, answer.total_price), ("free", "answered", 5096.0))
        url, params = call.call_args.args
        self.assertEqual(url, "https://www.casamundo.de/booking/checkout/availabilityCheck/950127ede8c77b30")
        self.assertEqual(params, {"arrival": "2027-08-07", "duration": "14", "persons": "8", "_format": "json"})

    def test_only_the_availability_call_never_price_details(self):
        _, call = self.check(availability(True, 364))
        self.assertEqual(call.call_count, 1)
        self.assertNotIn("priceDetails", call.call_args.args[0])

    def test_not_free(self):
        answer, _ = self.check(availability(False))
        self.assertEqual((answer.state, answer.outcome), ("not_free", "answered"))

    def test_free_without_a_rate_has_no_price(self):
        answer, _ = self.check(availability(True))
        self.assertEqual((answer.state, answer.total_price), ("free", None))

    def test_errors_are_unknown_never_not_free(self):
        for reply in (None, availability(False, errors=True), {"content": {}}, availability(None), "junk"):
            answer, _ = self.check(reply)
            self.assertEqual(answer.state, "unknown", reply)

    def test_link_without_a_rental_id_asks_nothing(self):
        with mock.patch.object(scrapers, "_request_json") as call:
            answer = self.adapter.check_stay("https://www.casamundo.de/search", date(2027, 8, 7), 7, 8)
        self.assertEqual(answer.state, "unknown")
        call.assert_not_called()


class RegistryTest(unittest.TestCase):
    registry = scrapers.ScraperRegistry()

    def test_fewo_direkt_is_no_longer_hometogo(self):
        self.assertNotIn("fewo-direkt.de", scrapers.HomeToGoAdapter.HOSTS)
        detected = self.registry.detect(FEWO)
        self.assertNotEqual(detected and detected.adapter_id, "hometogo")
        self.assertEqual(self.registry.detect(CASAMUNDO).adapter_id, "hometogo")

    def test_fr18_how_each_link_is_read(self):
        self.assertEqual(self.registry.stay_reading(FEWO), "calendar")
        self.assertEqual(self.registry.stay_reading(CASAMUNDO), "per_stay")
        self.assertIsNone(self.registry.stay_reading("https://www.ferienhaus-am-see.de/"))

    def test_fr18_an_added_website_cannot_answer_for_dates(self):
        registry = scrapers.ScraperRegistry()
        registry.register_host("ferienhaus-am-see.de", scope_id="group:g")
        self.assertIsNone(registry.stay_reading("https://ferienhaus-am-see.de/haus", "group:g"))


if __name__ == "__main__":
    unittest.main()
