import unittest

from listing_facts import Fact
import listing_render as r


def F(mark, key, value, rec="2026-12-01", **kw):
    return Fact(1, "s", 3, mark, key, value, kw.get("note_text"), kw.get("author"),
                kw.get("source"), kw.get("basis", []), rec)


NAMES = {"m1": "Anna"}


class RenderAnswerTests(unittest.TestCase):
    def test_note_beats_page_and_names_page_value(self):
        facts = [F("page", "bedrooms", "2"), F("note", "bedrooms", "3", rec="2026-12-05",
                                               note_text="3 bedrooms", author="m1")]
        out = r.render_answer("3", facts, "en", NAMES)
        self.assertIn("3", out.splitlines()[0])
        self.assertIn("group note", out)
        self.assertIn("Anna", out)
        self.assertIn("2026-12-05", out)
        self.assertIn("page says 2", out)

    def test_de_conflict(self):
        facts = [F("page", "bedrooms", "2"), F("note", "bedrooms", "3", author="m1")]
        out = r.render_answer("3", facts, "de", NAMES)
        self.assertIn("Gruppennotiz", out)
        self.assertIn("Seite sagt 2", out)

    def test_looked_up_and_computed_sources(self):
        facts = [F("looked_up", "drive_time|from=stuttgart", "95 min", source="OSRM"),
                 F("computed", "calc|per_person", "300", basis=[("price_total", "1200"), ("max_guests", "4")])]
        out = r.render_answer("x", facts, "en", NAMES)
        self.assertIn("looked up", out)
        self.assertIn("OSRM", out)
        self.assertIn("computed", out)
        self.assertIn("from total price 1200, max. guests 4", out)

    def test_page_only(self):
        out = r.render_answer("6", [F("page", "max_guests", "6")], "de", NAMES)
        self.assertIn("Inserat", out)
        self.assertNotIn("sagt", out)

    def test_unknown_author(self):
        out = r.render_answer("3", [F("note", "bedrooms", "3", author="zz")], "en", {})
        self.assertIn("a group member", out)


class RenderFileTests(unittest.TestCase):
    def test_all_marks_listed(self):
        facts = [F("page", "bedrooms", "2"), F("note", "beds", "5", author="m1"),
                 F("looked_up", "place_info", "nice", source="Wikipedia"),
                 F("computed", "calc|x", "7", basis=[("beds", "5")])]
        out = r.render_file(facts, "en", NAMES)
        for s in ("bedrooms", "beds", "about the place", "calc|x", "2026-12-01"):  # an unknown key stays as is
            self.assertIn(s, out)
        self.assertNotIn("place_info", out)
        for m in ("page", "group note", "looked up", "computed"):
            self.assertIn(m, out)

    def test_empty(self):
        self.assertTrue(r.render_file([], "de"))


class FixedTextTests(unittest.TestCase):
    def test_no_yes_no_in_unknown(self):
        for lang, bad in (("en", ("yes", "no")), ("de", ("ja", "nein"))):
            out = r.unknown_text(lang)
            words = out.lower().replace(",", " ").replace(".", " ").split()
            for b in bad:
                self.assertNotIn(b, words)
            self.assertIn("note", out.lower() if lang == "en" else out.lower().replace("notiz", "note"))

    def test_all_texts_both_languages(self):
        for lang in ("de", "en"):
            texts = [r.which_listing_text(lang), r.unknown_text(lang), r.cannot_lookup_text(lang),
                     r.ask_start_point_text(lang), r.note_saved_text("bedrooms", "3", lang),
                     r.note_changed_text("bedrooms", "2", "3", lang), r.note_removed_text("bedrooms", lang)]
            self.assertTrue(all(t for t in texts))
        self.assertNotEqual(r.unknown_text("de"), r.unknown_text("en"))
        self.assertIn("Gruppennotiz", r.unknown_text("de"))

    def test_german_uses_umlauts(self):
        self.assertIn("später", r.cannot_lookup_text("de"))
        self.assertIn("geändert", r.note_changed_text("a", "1", "2", "de"))
        self.assertIn("weiß", r.render_file([F("page", "max_guests", "6")], "de"))
        for t in (r.cannot_lookup_text("de"), r.note_changed_text("a", "1", "2", "de")):
            for ascii_form in ("spaeter", "geaendert", "weiss"):
                self.assertNotIn(ascii_form, t)



class NoInternalKeysTests(unittest.TestCase):
    def test_free_note_shows_only_its_text(self):
        self.assertEqual(r.note_saved_text("note:kamin_ist_kaputt", "Kamin ist kaputt", "de"),
                         "Notiz gespeichert: Kamin ist kaputt")
        self.assertEqual(r.note_removed_text("note:kamin_ist_kaputt", "de", "Kamin ist kaputt"),
                         "Notiz entfernt: Kamin ist kaputt")
        out = r.render_file([F("note", "note:kamin_ist_kaputt", "Kamin ist kaputt", author="m1")], "de", {})
        self.assertNotIn("note:", out)
        self.assertIn("von einem Gruppenmitglied", out)

    def test_keys_have_names_in_both_languages(self):
        self.assertEqual(r.note_saved_text("max_guests", "max. 8 Gäste", "de"),
                         "Notiz gespeichert (max. Gäste): max. 8 Gäste")
        self.assertEqual(r.fact_label("amenity:ski_room", "en"), "ski room")
        self.assertEqual(r.fact_label("drive_time|from=munich", "de"), "Fahrzeit ab munich")
        self.assertEqual(r.fact_label("rule:pets", "de"), "Haustiere")
        out = r.render_file([F("page", "price_nights", "7"), F("page", "bedrooms", "4")], "de")
        self.assertIn("Nächte im Preis: 7", out)
        self.assertIn("Schlafzimmer: 4", out)


class ValuesInTheChatsLanguageTests(unittest.TestCase):
    def test_german_yes_no_and_decimals(self):
        self.assertEqual(r.show_value("yes", "de"), "ja")
        self.assertEqual(r.show_value("363.28 €", "de"), "363,28 €")
        self.assertEqual(r.show_value("yes", "en"), "yes")
        out = r.render_answer("363.28 €", [F("computed", "calc|price_per_night", "363.28 €",
                                             basis=[("price_total", "5085.97"), ("price_nights", "14")])], "de")
        self.assertIn("363,28 €", out)
        self.assertIn("Preis pro Nacht: 363,28 €", out)
        self.assertIn("aus Gesamtpreis 5085,97, Nächte im Preis 14", out)
        self.assertNotIn("calc|", out)
        self.assertNotIn("price_total", out)


if __name__ == "__main__":
    unittest.main()
