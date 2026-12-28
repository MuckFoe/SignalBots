import json
import unittest
from pathlib import Path

import llm_extract
from listing_facts import PageFact
from page_facts import extract_page_facts
from scrape_types import ScrapeResult

FIXTURE = Path(__file__).parent / "testdata" / "listing_page.html"


class FakeLlm:
    def __init__(self, reply):
        self.reply = reply
        self.calls = []

    def complete(self, messages):
        self.calls.append(messages)
        return self.reply


def as_dict(facts):
    return {f.key: f.value for f in facts}


class PageFactTests(unittest.TestCase):
    def setUp(self):
        self.html = FIXTURE.read_text(encoding="utf-8")
        self.text = llm_extract.page_text(self.html)
        self.addCleanup(llm_extract.set_client, None)

    def test_fixture_gives_bedrooms_guests_sauna(self):
        llm_extract.set_client(FakeLlm(json.dumps(
            {"bedrooms": 3, "max_guests": 6, "amenity:sauna": True})))
        facts = extract_page_facts(self.html, self.text)
        self.assertTrue(all(isinstance(f, PageFact) for f in facts))
        d = as_dict(facts)
        self.assertEqual(d["bedrooms"], "3")
        self.assertEqual(d["max_guests"], "6")
        self.assertIn("amenity:sauna", d)

    def test_value_not_on_page_is_dropped(self):
        llm_extract.set_client(FakeLlm(json.dumps(
            {"bedrooms": 3, "bathrooms": 4, "foo": "x", "amenity:pool": True})))
        d = as_dict(extract_page_facts(self.html, self.text))
        self.assertEqual(d, {"bedrooms": "3"})

    def test_invalid_json_keeps_structured_facts_only(self):
        llm_extract.set_client(FakeLlm("not json at all"))
        result = ScrapeResult(bedrooms=2, guests_max=5, location_name="Allgäu",
                              pets_allowed=True, total_price=1200.0)
        d = as_dict(extract_page_facts(self.html, self.text, result))
        self.assertEqual(d, {"bedrooms": "2", "max_guests": "5", "location": "Allgäu",
                             "rule:pets": "yes", "price_total": "1200"})

    def test_llm_off_or_failing_and_nothing_found(self):
        llm_extract.set_client(FakeLlm(None))
        self.assertEqual(extract_page_facts("<p>hi</p>", "hi"), [])

    def test_json_ld_is_read_without_llm(self):
        html = ('<script type="application/ld+json">{"@type":"VacationRental",'
                '"numberOfBedrooms":4,"numberOfBathroomsTotal":2,'
                '"occupancy":{"value":8}}</script>')
        llm_extract.set_client(FakeLlm(None))
        d = as_dict(extract_page_facts(html, "x"))
        self.assertEqual(d, {"bedrooms": "4", "bathrooms": "2", "max_guests": "8"})

    def test_structured_wins_over_llm(self):
        llm_extract.set_client(FakeLlm(json.dumps({"bedrooms": 3})))
        d = as_dict(extract_page_facts(self.html, self.text, ScrapeResult(bedrooms=3)))
        self.assertEqual(d["bedrooms"], "3")


if __name__ == "__main__":
    unittest.main()
