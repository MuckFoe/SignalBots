"""Spec 007 FR2: a new listing is named from its page, so the link is enough."""
from __future__ import annotations

import os
import tempfile
import unittest
from unittest import mock

import listing_name as ln
from commands import handle_command
from poller import Poller
from scrape_types import ScrapeResult
from scrapers import ScraperRegistry
from storage import Storage

FEWO = "https://www.fewo-direkt.de/ferienwohnung-ferienhaus/p1332801a"
CASA = "https://www.casamundo.de/rental/950127ede8c77b30"
FEWO_TITLE = ("Geräumiges 4 * Cocooning Chalet, umgeben von Natur, Garten in Südlage, "
              "in der Nähe von Colmar - Osenbach | FeWo-direkt")
CASA_TITLE = ("Familienorientiertes Chalet mit Garten, Grill und Sauna | Ideal für Homeoffice | "
              "Haustiere sind willkommen - Casamundo")


class NameFromTitleTest(unittest.TestCase):
    def test_first_clause_and_place(self):
        self.assertEqual(ln.name_from_title(FEWO_TITLE, FEWO), "Geräumiges 4* Cocooning Chalet (Osenbach)")

    def test_site_name_dropped_and_no_place_after_a_bar(self):
        self.assertEqual(ln.name_from_title(CASA_TITLE, CASA), "Familienorientiertes Chalet mit Garten")

    def test_short_title_kept(self):
        self.assertEqual(ln.name_from_title("Villa Sonne", "https://x.de/1"), "Villa Sonne")

    def test_long_title_cut_at_a_word(self):
        name = ln.name_from_title("Wunderschönes Ferienhaus direkt am See mit eigenem Steg und Ruderboot", "https://x.de")
        self.assertLessEqual(len(name), ln.MAX_NAME)
        self.assertEqual(name, "Wunderschönes Ferienhaus direkt am See")

    def test_bot_check_and_bare_site_name_are_no_name(self):
        for title in ("Just a moment...", "Access Denied", "Airbnb", "", None, "404"):
            self.assertIsNone(ln.name_from_title(title, "https://www.airbnb.com/rooms/1"), title)

    def test_html_entities(self):
        self.assertEqual(ln.name_from_title("Haus &amp; Hof - Titisee", "https://x.de"), "Haus & Hof (Titisee)")

    def test_unique_in_the_chat(self):
        self.assertEqual(ln.unique_name("Chalet", ["chalet", "Chalet 2"]), "Chalet 3")
        self.assertEqual(ln.unique_name("Chalet", ["Villa"]), "Chalet")


class TitleFromHtmlTest(unittest.TestCase):
    def test_json_ld_rental_name_first(self):
        page = ('<title>Ignored | Site</title><script type="application/ld+json">'
                '{"@type": "VacationRental", "name": "Haus Alma"}</script>')
        self.assertEqual(ln.title_from_html(page), "Haus Alma")

    def test_og_title_then_title(self):
        self.assertEqual(ln.title_from_html('<meta property="og:title" content="Villa Mar"/><title>x</title>'), "Villa Mar")
        self.assertEqual(ln.title_from_html("<html><title>Haus Berg</title>"), "Haus Berg")
        self.assertIsNone(ln.title_from_html(None))

    def test_hometogo_reads_app_data(self):
        with mock.patch("scrapers._request_json", return_value={"pageTitle": CASA_TITLE}) as api, \
                mock.patch("scrapers._request_text") as page:
            self.assertEqual(ln.fetch_title(CASA, "hometogo"), CASA_TITLE)
        self.assertIn("/rental-app-data/950127ede8c77b30", api.call_args[0][0])
        page.assert_not_called()

    def test_hometogo_without_id_reads_the_page(self):
        with mock.patch("scrapers._request_text", return_value=f"<title>{FEWO_TITLE}</title>"):
            self.assertEqual(ln.fetch_title(FEWO, "hometogo"), FEWO_TITLE)

    def test_network_trouble_is_no_name(self):
        with mock.patch("scrapers._request_text", side_effect=RuntimeError("down")):
            self.assertIsNone(ln.fetch_title("https://x.de/1", "json_ld"))


class AddWithLinkOnlyTest(unittest.TestCase):
    SENDER = "+491700000001"
    SCOPE = f"dm:{SENDER}"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.storage = Storage(os.path.join(tmp.name, "r.db"))
        self.registry = ScraperRegistry()
        self.poller = Poller(self.storage, self.registry)
        for p in (
            mock.patch.dict(os.environ, {"BOT_REGISTRY": "", "BOT_INSTANCE_ID": "default"}),
            mock.patch.object(Poller, "initial_scrape", return_value=(ScrapeResult(available=True), None, None)),
        ):
            p.start()
            self.addCleanup(p.stop)
        self.title = mock.patch("listing_name.fetch_title", return_value=CASA_TITLE)
        self.title.start()
        self.addCleanup(self.title.stop)

    def say(self, text):
        reply = handle_command(self.storage, self.registry, self.poller, text, self.SENDER, self.SCOPE, None)
        return "\n".join(reply) if isinstance(reply, list) else reply

    def test_link_only_skips_the_name_question(self):
        reply = self.say(f"add {CASA}")
        self.assertIn("Familienorientiertes Chalet mit Garten", reply)
        self.assertIn("Check-in", reply)
        self.say("2027-08-07")
        self.say("2027-08-21")
        self.say("8")
        self.assertEqual(self.say("yes"), "✅ Rental added: Familienorientiertes Chalet mit Garten.")

    def test_step_by_step_link_also_named(self):
        self.say("add")
        self.assertIn("Familienorientiertes Chalet mit Garten", self.say(CASA))
        self.assertEqual(self.storage.get_pending_listing_add(self.SCOPE, self.SENDER)["step"], "check_in")

    def test_quick_add_with_dates_uses_the_page_name(self):
        reply = self.say(f"add {CASA} 2027-08-07 2027-08-21 8")
        self.assertIn("'Familienorientiertes Chalet mit Garten'", reply)

    def test_name_can_be_changed_at_any_later_step(self):
        self.say(f"add {CASA}")
        reply = self.say("name Chalet Sauna")
        self.assertIn("Chalet Sauna", reply)
        self.assertIn("Check-in", reply)  # still at the same step
        self.say("2027-08-07")
        self.say("2027-08-21")
        self.say("8")
        self.assertIn("'Sauna Chalet'", self.say("Name: Sauna Chalet"))  # at confirm, too
        self.assertEqual(self.say("yes"), "✅ Rental added: Sauna Chalet.")

    def test_second_add_of_same_title_gets_a_number(self):
        self.say(f"add {CASA} 2027-08-07 2027-08-21 8")
        self.say("yes")
        reply = self.say(f"add {CASA}?x=1 2027-09-07 2027-09-21 8")
        self.assertIn("'Familienorientiertes Chalet mit Garten 2'", reply)

    def test_no_title_asks_for_a_name_as_before(self):
        self.title.stop()
        with mock.patch("listing_name.fetch_title", return_value="Just a moment..."):
            reply = self.say(f"add {CASA}")
        self.title.start()
        self.assertIn("Suggestion: casamundo.de", reply)

    def test_german(self):
        self.storage.set_language(self.SCOPE, "de")
        reply = self.say(f"hinzufügen {CASA}")
        self.assertIn("Name aus dem Inserat: Familienorientiertes Chalet mit Garten", reply)
        self.assertIn("name <neuer Name>", reply)


if __name__ == "__main__":
    unittest.main()
