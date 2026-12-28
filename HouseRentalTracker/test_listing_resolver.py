import unittest

from listing_resolver import Ambiguous, resolve_listing


class FakeStorage:
    def __init__(self, rows):
        self.rows = rows

    def list_listings(self, scope_id):
        return list(self.rows)


def row(id_, label, title="", place=""):
    return {"id": id_, "label": label, "title": title, "location_name": place}


TWO = [row(1, "chalet", "Alpine Chalet", "Garmisch"), row(2, "villa", "Sea Villa", "Rimini")]


class ResolverTests(unittest.TestCase):
    def test_no_ref_two_listings_is_ambiguous(self) -> None:
        r = resolve_listing(FakeStorage(TWO), "s", None)
        self.assertIsInstance(r, Ambiguous)
        self.assertEqual([c["id"] for c in r.candidates], [1, 2])

    def test_single_listing_without_ref(self) -> None:
        self.assertEqual(resolve_listing(FakeStorage(TWO[:1]), "s", "")["id"], 1)

    def test_number_forms(self) -> None:
        for ref in ("Haus 2", "house 2", "#2", "2"):
            self.assertEqual(resolve_listing(FakeStorage(TWO), "s", ref)["id"], 2, ref)

    def test_numeric_label_equal_to_number(self) -> None:
        rows = [row(5, "1"), row(6, "2")]
        self.assertEqual(resolve_listing(FakeStorage(rows), "s", "2")["id"], 6)

    def test_label_title_and_place(self) -> None:
        self.assertEqual(resolve_listing(FakeStorage(TWO), "s", "Villa")["id"], 2)
        self.assertEqual(resolve_listing(FakeStorage(TWO), "s", "the alpine chalet")["id"], 1)
        self.assertEqual(resolve_listing(FakeStorage(TWO), "s", "Rimini")["id"], 2)

    def test_unknown_is_ambiguous_with_all(self) -> None:
        r = resolve_listing(FakeStorage(TWO), "s", "castle")
        self.assertIsInstance(r, Ambiguous)
        self.assertEqual(len(r.candidates), 2)

    def test_several_matches_is_ambiguous(self) -> None:
        rows = [row(1, "a", place="Bern"), row(2, "b", place="Bern"), row(3, "c", place="Rome")]
        r = resolve_listing(FakeStorage(rows), "s", "Bern")
        self.assertIsInstance(r, Ambiguous)
        self.assertEqual([c["id"] for c in r.candidates], [1, 2])

    def test_no_listings(self) -> None:
        r = resolve_listing(FakeStorage([]), "s", "house 1")
        self.assertIsInstance(r, Ambiguous)
        self.assertEqual(r.candidates, [])


if __name__ == "__main__":
    unittest.main()
