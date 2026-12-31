"""Every statistic comes with its charts; there are no separate chart commands (2026-12-31)."""

from __future__ import annotations

import os
import tempfile
import unittest
from datetime import date
from unittest import mock

import bot_registry
from commands import TEXT, handle_command
from scrapers import ScrapeResult
from storage import Storage

SCOPE, GROUP, ANNA = "group:g-stats", "g-stats", "+491700000001"


def names(reply: dict) -> list[str]:
    return [part.split("filename=")[1].split(";")[0] for part in reply["attachments"]]


class StatsWithChartsTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.storage = Storage(os.path.join(tmp.name, "r.db"))
        self.storage.set_language(SCOPE, "de")
        self.storage.set_bot_id(SCOPE, bot_registry.runtime_bot_id())
        for label, price in (("Almhütte", 4200.0), ("Seehaus", 2100.0)):
            result = ScrapeResult(title=label, total_price=price, price_per_night=price / 7, currency="EUR",
                                  available=True)
            self.storage.add_listing(SCOPE, label, f"https://example.com/{label}", "json_ld", date(2027, 7, 3),
                                     date(2027, 7, 10), 4, result, None, None, added_by=ANNA)
        self.say("hilfe")  # the first message after setup gets the welcome

    def say(self, text: str) -> object:
        return handle_command(self.storage, mock.Mock(), mock.Mock(), text, ANNA, SCOPE, GROUP)

    def test_stats_come_with_both_price_charts(self) -> None:
        reply = self.say("statistik")
        self.assertIsInstance(reply, dict, reply)
        self.assertIn("Deine Statistik", reply["reply"])
        self.assertEqual(len(reply["attachments"]), 2)

    def test_old_chart_commands_give_the_stats(self) -> None:
        for old in ("übersicht diagramm", "übersicht diagramm nacht", "statistik diagramm"):
            reply = self.say(old)
            self.assertIn("Deine Statistik", reply["reply"], old)
            self.assertEqual(len(reply["attachments"]), 2, old)

    def test_history_comes_with_its_chart(self) -> None:
        self.assertIsInstance(self.say("verlauf Almhütte"), str)  # one entry: nothing to draw yet
        listing = next(row for row in self.storage.list_listings(SCOPE) if row["label"] == "Almhütte")
        self.storage.apply_poll_result(listing["id"], ScrapeResult(title="Almhütte", total_price=3900.0,
                                                                   price_per_night=3900.0 / 7, currency="EUR",
                                                                   available=True), None, None)
        reply = self.say("verlauf Almhütte")
        self.assertIsInstance(reply, dict, reply)
        self.assertEqual(len(reply["attachments"]), 1)
        self.assertEqual(self.say("verlauf Almhütte diagramm")["reply"], reply["reply"])

    def test_help_names_no_chart_commands(self) -> None:
        for language in ("en", "de"):
            help_text = TEXT[language]["help"].lower()
            self.assertNotIn("chart ·", help_text)
            self.assertNotIn("diagramm ·", help_text)
            self.assertNotIn("<name> chart", help_text)


if __name__ == "__main__":
    unittest.main()
