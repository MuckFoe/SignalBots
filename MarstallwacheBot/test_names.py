import unittest

from names import fold, match

PLAN = ["Anna Müller", "Anna Schmidt", "Ben Weiß", "Clara Öztürk"]


class FoldTest(unittest.TestCase):
    def test_casefold_umlauts_and_spaces(self):
        self.assertEqual(fold("  Anna   MÜLLER "), "anna mueller")
        self.assertEqual(fold("Ben Weiß"), "ben weiss")
        self.assertEqual(fold("Clara Öztürk"), "clara oeztuerk")
        self.assertEqual(fold("Jäger"), "jaeger")


class MatchTest(unittest.TestCase):
    # FR8 acceptance
    def test_first_name_offers_both_candidates(self):
        self.assertEqual(match("anna", PLAN), ["Anna Müller", "Anna Schmidt"])

    def test_typo_and_transliteration_gives_one_clear_hit(self):
        self.assertEqual(match("Ana Mueller", PLAN), ["Anna Müller"])

    def test_exact_match_any_capitalisation(self):
        self.assertEqual(match("anna MÜLLER", PLAN), ["Anna Müller"])
        self.assertEqual(match("BEN WEISS", PLAN), ["Ben Weiß"])

    def test_first_name_only_single(self):
        self.assertEqual(match("ben", PLAN), ["Ben Weiß"])  # FR11: "Ben"
        self.assertEqual(match("Clara", PLAN), ["Clara Öztürk"])  # FR25

    def test_typo_in_first_name(self):
        self.assertEqual(match("Klara", PLAN), ["Clara Öztürk"])
        self.assertEqual(match("Ana", PLAN), ["Anna Müller", "Anna Schmidt"])

    def test_exact_beats_fuzzy(self):
        self.assertEqual(match("Anna Müller", PLAN + ["Anna Müllers"]), ["Anna Müller"])

    def test_unrelated_word_returns_empty(self):
        self.assertEqual(match("Kartoffel", PLAN), [])
        self.assertEqual(match("", PLAN), [])
        self.assertEqual(match("anna", []), [])

    def test_fuzzy_candidates_best_first(self):
        names = ["Jonas Berg", "Jonah Berg"]
        self.assertEqual(match("Jonas Berk", names), ["Jonas Berg", "Jonah Berg"])


if __name__ == "__main__":
    unittest.main()
