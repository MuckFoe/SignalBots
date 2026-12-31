"""Every statistic comes with its charts; there are no separate chart commands (2026-12-31)."""

from __future__ import annotations

import os
import tempfile
import unittest

from commands import TEXT, handle_command
from storage import Storage

GROUP = "g-stats"
SCOPE = f"group:{GROUP}"
ANNA, MAX = "sender-anna", "sender-max"


class StatsWithChartsTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.storage = Storage(os.path.join(tmp.name, "chores.db"))
        self.say("sprache deutsch", ANNA)
        self.say("name Anna", ANNA)
        self.say("name Max", MAX)
        for name in ("Bad", "Müll"):
            self.assertTrue(self.storage.add_chore(SCOPE, name, {"type": "none"}))
        self.say("erledigt Bad", ANNA)
        self.say("erledigt Müll", MAX)
        self.say("erledigt Bad", MAX)

    def say(self, text: str, sender: str = ANNA) -> object:
        return handle_command(self.storage, text, sender, SCOPE, GROUP)

    def assert_with_chart(self, reply: object) -> None:
        self.assertIsInstance(reply, dict, reply)
        self.assertTrue(reply.get("attachments"), reply)
        self.assertNotIn("diagramm", reply["reply"].lower())

    def test_group_stats_come_with_all_group_charts(self) -> None:
        self.assert_with_chart(self.say("gruppen statistik"))

    def test_my_stats_come_with_a_chart(self) -> None:
        self.assert_with_chart(self.say("meine statistik"))

    def test_one_chore_comes_with_a_chart(self) -> None:
        self.assert_with_chart(self.say("gruppen statistik aufgabe Bad"))

    def test_old_chart_words_still_give_the_same_reply(self) -> None:
        plain = self.say("gruppen statistik")["reply"].split("\n\n💡")[0]  # a usage tip may follow
        for old in ("gruppen statistik diagramm", "gruppen statistik alle", "gruppen statistik leute"):
            reply = self.say(old)
            self.assert_with_chart(reply)
            self.assertEqual(reply["reply"].split("\n\n💡")[0], plain)

    def test_no_data_gives_the_text_without_a_chart_note(self) -> None:
        reply = self.say("meine statistik", "sender-new")
        self.assertIsInstance(reply, str)
        self.assertNotIn("Diagramm", reply)

    def test_help_names_no_chart_commands(self) -> None:
        for language in ("en", "de"):
            usage = TEXT[language]["stats_usage"].lower()
            self.assertNotIn("chart\n", usage + "\n")
            self.assertNotIn("diagramm\n", usage + "\n")
            self.assertNotIn(" alle", usage)
            self.assertNotIn(" all ", usage)


if __name__ == "__main__":
    unittest.main()
