import sqlite3
import unittest
from datetime import date

import listing_facts as lf
from listing_facts import PageFact

S = "scope-a"
D1, D2 = date(2027, 1, 3), date(2027, 1, 10)


class ListingFactsTest(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        lf.ensure_schema(self.conn)
        lf.ensure_schema(self.conn)  # idempotent

    def page(self, listing=1):
        return {f.fact_key: f.value for f in lf.get_file(self.conn, S, listing) if f.mark == "page"}

    def test_fr2_replace_page_facts(self):
        lf.replace_page_facts(self.conn, S, 1, [PageFact("bedrooms", "3"), PageFact("amenity:sauna", "yes")], D1)
        lf.replace_page_facts(self.conn, S, 1, [PageFact("bedrooms", "4")], D2)
        self.assertEqual(self.page(), {"bedrooms": "4"})
        self.assertEqual(lf.get_file(self.conn, S, 1)[0].recorded_at, "2027-01-10")

    def test_fr3_note_replaces_same_key(self):
        lf.upsert_note(self.conn, S, 1, "amenity:fireplace", "broken", "Kamin ist kaputt", "m1", D1)
        f = lf.upsert_note(self.conn, S, 1, "amenity:fireplace", "fixed", "Kamin repariert", "m2", D2)
        notes = [x for x in lf.get_file(self.conn, S, 1) if x.mark == "note"]
        self.assertEqual(len(notes), 1)
        self.assertEqual((f.value, f.note_text, f.author_member_id, f.recorded_at),
                         ("fixed", "Kamin repariert", "m2", "2027-01-10"))

    def test_fr5_remove_note(self):
        lf.upsert_note(self.conn, S, 1, "amenity:fireplace", "broken", "x", "m1", D1)
        self.assertTrue(lf.remove_note(self.conn, S, 1, "amenity:fireplace"))
        self.assertEqual(lf.get_file(self.conn, S, 1), [])
        self.assertFalse(lf.remove_note(self.conn, S, 1, "amenity:fireplace"))

    def test_fr13_derived_roundtrip(self):
        key = lf.drive_time_key("  Stuttgart ")
        self.assertEqual(key, "drive_time|from=stuttgart")
        lf.put_derived(self.conn, S, 1, key, "95 min", "looked_up", "OSRM", [("address", "A")], D1)
        got = lf.get_derived(self.conn, S, 1, key)
        self.assertEqual((got.value, got.recorded_at, got.mark, got.source, got.basis),
                         ("95 min", "2027-01-03", "looked_up", "OSRM", [("address", "A")]))
        self.assertIsNone(lf.get_derived(self.conn, S, 1, "drive_time|from=munich"))

    def test_spec014_fr18_crow_distance_key_apart_from_road(self):
        crow, road = lf.crow_distance_key("  Stuttgart "), lf.distance_key("Stuttgart")
        self.assertNotEqual(crow, road)
        self.assertEqual(crow, lf.crow_distance_key("stuttgart"))
        lf.put_derived(self.conn, S, 1, road, "620 km", "looked_up", "OSRM", [("address", "A")], D1)
        lf.put_derived(self.conn, S, 1, crow, "1900", "computed", None,
                       [("coords", "38.7,-9.1")], D1)
        self.assertEqual(lf.get_derived(self.conn, S, 1, road).value, "620 km")
        got = lf.get_derived(self.conn, S, 1, crow)
        self.assertEqual((got.value, got.mark), ("1900", "computed"))

    def test_fr14_address_change_invalidates(self):
        lf.replace_page_facts(self.conn, S, 1, [PageFact("address", "A"), PageFact("bedrooms", "3")], D1)
        lf.put_derived(self.conn, S, 1, "coords", "1,2", "looked_up", "N", [("address", "A")], D1)
        lf.put_derived(self.conn, S, 1, "drive_time|from=stuttgart", "5", "looked_up", "O",
                       [("address", "A")], D1)
        lf.put_derived(self.conn, S, 1, "calc|beds_per_guest", "1", "computed", None,
                       [("bedrooms", "3")], D1)
        # same address: nothing deleted
        lf.replace_page_facts(self.conn, S, 1, [PageFact("address", "A"), PageFact("bedrooms", "3")], D2)
        self.assertIsNotNone(lf.get_derived(self.conn, S, 1, "coords"))
        # changed address: coords and drive time go, calc on bedrooms stays
        lf.replace_page_facts(self.conn, S, 1, [PageFact("address", "B"), PageFact("bedrooms", "3")], D2)
        self.assertIsNone(lf.get_derived(self.conn, S, 1, "coords"))
        self.assertIsNone(lf.get_derived(self.conn, S, 1, "drive_time|from=stuttgart"))
        self.assertIsNotNone(lf.get_derived(self.conn, S, 1, "calc|beds_per_guest"))

    def test_note_change_invalidates(self):
        lf.put_derived(self.conn, S, 1, "calc|x", "1", "computed", None, [("price_total", "100")], D1)
        lf.upsert_note(self.conn, S, 1, "price_total", "120", "120", "m", D2)
        self.assertIsNone(lf.get_derived(self.conn, S, 1, "calc|x"))
        lf.put_derived(self.conn, S, 1, "calc|x", "1", "computed", None, [("price_total", "120")], D2)
        lf.remove_note(self.conn, S, 1, "price_total")
        self.assertIsNone(lf.get_derived(self.conn, S, 1, "calc|x"))

    def test_fr7_delete_file_scoped(self):
        lf.replace_page_facts(self.conn, S, 1, [PageFact("bedrooms", "3")], D1)
        lf.upsert_note(self.conn, S, 1, "beds", "5", "5", "m", D1)
        lf.replace_page_facts(self.conn, S, 2, [PageFact("bedrooms", "2")], D1)
        lf.delete_file(self.conn, S, 1)
        self.assertEqual(lf.get_file(self.conn, S, 1), [])
        self.assertEqual(len(lf.get_file(self.conn, S, 2)), 1)

    def test_honesty_mark_required(self):
        for mark in (None, "guess"):
            with self.assertRaises(sqlite3.IntegrityError):
                self.conn.execute(
                    "INSERT INTO listing_fact (scope_id, listing_id, mark, fact_key, value, recorded_at) "
                    "VALUES ('s', 1, ?, 'k', 'v', '2027-01-01')", (mark,))
        with self.assertRaises(ValueError):
            lf.put_derived(self.conn, S, 1, "k", "v", "page", None, [], D1)

    def test_vocabulary(self):
        self.assertTrue(lf.is_vocabulary_key("bedrooms"))
        self.assertTrue(lf.is_vocabulary_key("amenity:sauna"))
        self.assertFalse(lf.is_vocabulary_key("foo"))


if __name__ == "__main__":
    unittest.main()
