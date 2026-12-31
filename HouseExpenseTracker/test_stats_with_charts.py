"""Every statistic comes with its charts; there are no separate chart commands (2026-12-31)."""

from __future__ import annotations

import os
import tempfile
import unittest

from commands import TEXT, handle_command
from storage import Storage

SCOPE, GROUP = "group:g-stats", "g-stats"
CHARTS = ["my-payments.png", "balances.png", "paid.png", "top-expenses.png"]


class StatsWithChartsTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.storage = Storage(os.path.join(tmp.name, "e.db"))
        for sender, text in [("a", "deutsch"), ("a", "beitreten"), ("a", "Anna"), ("b", "beitreten"), ("b", "Ben"),
                             ("a", "ausgegeben 20 Kaffee"), ("b", "ausgegeben 50 Pizza")]:
            handle_command(self.storage, text, sender, SCOPE, GROUP)

    def charts(self, text: str, sender: str = "a") -> list[str]:
        reply = handle_command(self.storage, text, sender, SCOPE, GROUP)
        self.assertIsInstance(reply, dict, reply)
        self.assertIn("Deine Statistik", reply["reply"])
        return [part.split("filename=")[1].split(";")[0] for part in reply["attachments"]]

    def test_stats_come_with_every_chart(self) -> None:
        self.assertEqual(self.charts("statistik"), CHARTS)

    def test_old_chart_commands_give_the_stats_with_every_chart(self) -> None:
        for old in ("bilanz diagramm", "bilanz diagramm top", "statistik diagramm", "balances chart paid"):
            self.assertEqual(self.charts(old), CHARTS, old)

    def test_without_own_payments_the_group_charts_still_come(self) -> None:
        handle_command(self.storage, "beitreten", "c", SCOPE, GROUP)
        handle_command(self.storage, "Cleo", "c", SCOPE, GROUP)
        reply = handle_command(self.storage, "statistik", "c", SCOPE, GROUP)
        names = [part.split("filename=")[1].split(";")[0] for part in reply["attachments"]]
        self.assertEqual(names, CHARTS[1:])

    def test_help_names_no_chart_commands(self) -> None:
        for language in ("en", "de"):
            self.assertNotIn("chart", TEXT[language]["help"].replace("charts", ""))
            self.assertNotIn("diagramm ", TEXT[language]["help"].lower())


if __name__ == "__main__":
    unittest.main()
