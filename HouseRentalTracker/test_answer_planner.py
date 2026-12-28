from __future__ import annotations

import json
import unittest

import llm_extract
from answer_planner import Compute, FromFile, Lookup, Unknown, plan_answer
from listing_facts import Fact


def fact(i, key, value, mark="page"):
    return Fact(i, "s", 1, mark, key, value, None, None, None)


FILE = [
    fact(1, "price_total", "1200"),
    fact(2, "price_nights", "4"),
    fact(3, "max_guests", "6"),
    fact(4, "amenity:dogs", "allowed", "note"),
    fact(5, "address", "Hauptstr. 1"),
]


class FakeLlm:
    def __init__(self, answer):
        self.answer = answer
        self.calls = 0

    def complete(self, messages):
        self.calls += 1
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


class PlanTests(unittest.TestCase):
    def tearDown(self):
        llm_extract.set_client(None)

    def plan(self, obj, question="q", file=FILE):
        raw = obj if isinstance(obj, str) or obj is None else json.dumps(obj)
        llm = FakeLlm(raw)
        llm_extract.set_client(llm)
        return plan_answer(question, file)

    def test_from_file_keeps_ids_text_not_trusted(self):
        p = self.plan({"plan": "from_file", "fact_ids": [4], "answer_text": "Dogs ok, 99 EUR"})
        self.assertEqual(p, FromFile((4,)))
        self.assertFalse(hasattr(p, "answer_text"))

    def test_from_file_bad_id(self):
        self.assertEqual(self.plan({"plan": "from_file", "fact_ids": [99]}), Unknown())
        self.assertEqual(self.plan({"plan": "from_file", "fact_ids": []}), Unknown())
        self.assertEqual(self.plan({"plan": "from_file", "fact_ids": ["x"]}), Unknown())

    def test_compute_valid(self):
        p = self.plan({"plan": "compute", "operation": "price_per_night", "input_fact_ids": [1, 2]})
        self.assertEqual(p, Compute("price_per_night", (1, 2), {"price_total": 1200.0, "price_nights": 4.0}))

    def test_compute_invalid(self):
        for obj in (
            {"plan": "compute", "operation": "magic", "input_fact_ids": [1, 2]},
            {"plan": "compute", "operation": "price_per_night", "input_fact_ids": [1, 99]},
            {"plan": "compute", "operation": "price_per_night", "input_fact_ids": [1]},
            {"plan": "compute", "operation": "price_per_night", "input_fact_ids": [1, 3]},
            {"plan": "compute", "operation": "price_per_night", "input_fact_ids": [1, 2, 3]},
        ):
            self.assertEqual(self.plan(obj), Unknown(), obj)

    def test_compute_non_numeric(self):
        f = FILE + [fact(6, "price_nights", "a few")]
        p = self.plan({"plan": "compute", "operation": "price_per_night", "input_fact_ids": [1, 6]}, file=f)
        self.assertEqual(p, Unknown())

    def test_lookup_drive_time_with_start(self):
        p = self.plan({"plan": "lookup", "kind": "drive_time", "params": {"start": "Stuttgart"}})
        self.assertEqual(p, Lookup("drive_time", start="Stuttgart"))

    def test_lookup_drive_without_start(self):
        self.assertEqual(self.plan({"plan": "lookup", "kind": "distance", "params": {}}), Lookup("distance"))

    def test_lookup_poi(self):
        p = self.plan({"plan": "lookup", "kind": "nearest_poi", "params": {"category": "ski_lift"}})
        self.assertEqual(p, Lookup("nearest_poi", category="ski_lift"))

    def test_lookup_invalid(self):
        for obj in (
            {"plan": "lookup", "kind": "teleport", "params": {}},
            {"plan": "lookup", "kind": "nearest_poi", "params": {"category": "casino"}},
            {"plan": "lookup", "kind": "nearest_poi", "params": {}},
        ):
            self.assertEqual(self.plan(obj), Unknown(), obj)

    def test_place_info(self):
        self.assertEqual(self.plan({"plan": "lookup", "kind": "place_info", "params": {}}), Lookup("place_info"))

    def test_unknown_and_garbage(self):
        self.assertEqual(self.plan({"plan": "unknown"}), Unknown())
        self.assertEqual(self.plan("not json"), Unknown())
        self.assertEqual(self.plan({"plan": "dance"}), Unknown())
        self.assertEqual(self.plan(None), Unknown())

    def test_llm_off_or_raises(self):
        llm_extract.set_client(None)
        self.assertEqual(plan_answer("q", FILE), Unknown())
        llm_extract.set_client(FakeLlm(RuntimeError("boom")))
        self.assertEqual(plan_answer("q", FILE), Unknown())

    def test_prompt_lists_facts_with_ids(self):
        llm = FakeLlm(json.dumps({"plan": "unknown"}))
        llm_extract.set_client(llm)
        seen = []
        llm.complete = lambda m: seen.append(m) or '{"plan":"unknown"}'
        plan_answer("Dogs?", FILE)
        text = json.dumps(seen[0])
        self.assertIn("amenity:dogs", text)
        self.assertIn("Dogs?", text)


if __name__ == "__main__":
    unittest.main()
