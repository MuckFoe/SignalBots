"""Spec 010 FR5, FR6, FR7 and Out of scope (group chats): router side of the festival bot."""

from __future__ import annotations

import os
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("SIGNAL_BOT_NUMBER", "+491500000000")
os.environ.setdefault("DATABASE_PATH", os.path.join(tempfile.mkdtemp(), "router.db"))

import app  # noqa: E402
import group_router  # noqa: E402
import job_switch  # noqa: E402
from group_router import (  # noqa: E402
    JOB_SELECTED,
    GroupRouter,
    contains_keyword,
    job_picker_text,
    job_set_ack,
    new_chat_route,
    pickable_jobs,
)

KEYWORD = "marstallwache"


class KeywordTests(unittest.TestCase):
    def test_keyword_ignores_case_spaces_and_hyphens(self) -> None:
        # FR7: " marstall-wache" is the keyword; "Hallo" is not.
        self.assertTrue(contains_keyword(" marstall-wache"))
        self.assertTrue(contains_keyword("Hallo Marstall Wache!"))
        self.assertTrue(contains_keyword("MARSTALLWACHE"))
        self.assertFalse(contains_keyword("Hallo"))
        self.assertFalse(contains_keyword("marstall"))
        self.assertFalse(contains_keyword(""))


class NewChatRouteTests(unittest.TestCase):
    def test_first_message_with_keyword_in_direct_chat_takes_keyword_route(self) -> None:
        # FR5: "Hallo Marstallwache" as a new direct chat's first message.
        route = new_chat_route("Hallo Marstallwache", False)
        self.assertEqual(route.kind, "keyword")
        self.assertEqual(route.job, "marstallwache")

    def test_bare_keyword_is_keyword_route_not_picked(self) -> None:
        route = new_chat_route("marstallwache", False)
        self.assertEqual(route.kind, "keyword")
        self.assertNotEqual(route.kind, "picked")

    def test_festival_picked_in_direct_chat(self) -> None:
        # FR6: a new direct chat chooses the festival bot.
        route = new_chat_route("festival", False)
        self.assertEqual(route.kind, "picked")
        self.assertEqual(route.job, "marstallwache")

    def test_festival_not_pickable_in_group(self) -> None:
        # Out of scope: group chats.
        route = new_chat_route("festival", True)
        self.assertNotEqual(route.kind, "picked")
        self.assertEqual(route.kind, "picker")
        self.assertNotEqual(new_chat_route("Hallo Marstallwache", True).kind, "keyword")
        self.assertNotEqual(new_chat_route("Hallo Marstallwache", True).job, "marstallwache")

    def test_other_jobs_still_picked_and_unknown_text_gets_picker(self) -> None:
        route = new_chat_route("haushalt deutsch", True)
        self.assertEqual((route.kind, route.job, route.language), ("picked", "chores", "de"))
        self.assertEqual(new_chat_route("rentals", False).job, "rentals")
        self.assertEqual(new_chat_route("Hallo", False).kind, "picker")
        self.assertIsNone(new_chat_route("Hallo", False).job)


class PickableJobsTests(unittest.TestCase):
    def test_groups_cannot_pick_festival(self) -> None:
        self.assertNotIn("marstallwache", pickable_jobs(True))
        self.assertEqual(pickable_jobs(True), group_router.PICKABLE_JOBS)
        self.assertIn("marstallwache", pickable_jobs(False))
        self.assertNotIn("expenses", pickable_jobs(False))


class RouterTextTests(unittest.TestCase):
    def test_no_picker_or_selected_text_contains_the_keyword(self) -> None:
        texts = [
            job_picker_text(hint, is_group)
            for hint in ("", "hallo", "hello")
            for is_group in (True, False)
        ]
        texts += [text for by_language in JOB_SELECTED.values() for text in by_language.values()]
        for text in texts:
            self.assertNotIn(KEYWORD, text)

    def test_direct_chat_picker_offers_festival_group_picker_does_not(self) -> None:
        for hint in ("hallo", "hello", ""):
            self.assertIn("festival", job_picker_text(hint, False))
            self.assertIn("MarstallwacheBot", job_picker_text(hint, False))
            self.assertNotIn("festival", job_picker_text(hint, True))
            self.assertNotIn("MarstallwacheBot", job_picker_text(hint, True))

    def test_selected_text_names_the_bot(self) -> None:
        for language in ("de", "en"):
            self.assertIn("MarstallwacheBot", JOB_SELECTED["marstallwache"][language])


class ConstructorTests(unittest.TestCase):
    def test_router_knows_the_festival_bot_url(self) -> None:
        db = os.path.join(tempfile.mkdtemp(), "router.db")
        router = GroupRouter(db, "http://c", "http://r", "http://e", "http://m:5003/")
        self.assertEqual(router.bot_urls["marstallwache"], "http://m:5003")
        default = GroupRouter(db, "http://c", "http://r", "http://e")
        self.assertIn("marstallwache", default.bot_urls)


class AppRouteTests(unittest.TestCase):
    """app._process_incoming for a chat with no job (FR5, FR6, FR30) and the switch menu."""

    def setUp(self) -> None:
        self.sent: list = []
        self.forwarded: list[tuple[str, str, str]] = []
        self.probed: list[str] = []
        self.festival_accepted = False

        def call_bot(job, path, body):
            if path == "/internal/scope":
                if job == "marstallwache":
                    return {"has_admins": self.festival_accepted, "is_admin": False, "language": None}
                return {"has_admins": True, "is_admin": True, "language": "en"}
            return {}

        def forward(job, scope_id, sender, message, group_id, attachments=None):
            self.forwarded.append((job, scope_id, message))
            return {"reply": f"{job} got {message}"}

        def has_admins(base_url, scope_id):
            self.probed.append(base_url)
            return False

        for patcher in (
            patch.object(app, "_call_bot", side_effect=call_bot),
            patch.object(app.router, "forward", side_effect=forward),
            patch.object(app.router, "_scope_has_admins", side_effect=has_admins),
            patch.object(app, "_queue_signal_replies", side_effect=lambda group, to, reply: self.sent.append(reply)),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def say(self, sender: str, message: str, group_id: str | None = None) -> str:
        self.sent.clear()
        with app.app.app_context():
            app._process_incoming({"source": sender, "message": message, "group_id": group_id, "timestamp": ""})
        reply = self.sent[-1] if self.sent else ""
        return "\n".join(reply) if isinstance(reply, list) else str(reply)

    def test_keyword_first_message_goes_to_festival_bot_unchanged(self) -> None:
        # FR5: "Hallo Marstallwache" as a new direct chat's first message.
        sender = "+491700000101"
        reply = self.say(sender, "Hallo Marstallwache")
        self.assertEqual(app.router.get_job(f"dm:{sender}"), "marstallwache")
        self.assertEqual(self.forwarded, [("marstallwache", f"dm:{sender}", "Hallo Marstallwache")])
        self.assertEqual(reply, "marstallwache got Hallo Marstallwache")

    def test_picking_festival_sends_language_and_returns_bot_reply(self) -> None:
        # FR6: the bot greets and asks for the keyword; no job_set_ack.
        sender = "+491700000102"
        reply = self.say(sender, "festival")
        self.assertEqual(app.router.get_job(f"dm:{sender}"), "marstallwache")
        self.assertEqual(self.forwarded, [("marstallwache", f"dm:{sender}", "sprache deutsch")])
        self.assertEqual(reply, "marstallwache got sprache deutsch")
        self.assertNotIn(job_set_ack("marstallwache"), reply)

    def test_picking_festival_in_english(self) -> None:
        # FR30: an explicit language is passed on.
        sender = "+491700000103"
        self.say(sender, "festival english")
        self.assertEqual(self.forwarded, [("marstallwache", f"dm:{sender}", "language en")])

    def test_other_picks_unchanged(self) -> None:
        sender = "+491700000104"
        reply = self.say(sender, "chores")
        self.assertEqual(app.router.get_job(f"dm:{sender}"), "chores")
        self.assertEqual(self.forwarded, [])
        self.assertEqual(reply, job_set_ack("chores", group_router.guess_language("chores")))

    def test_group_cannot_pick_or_keyword_the_festival_bot(self) -> None:
        for text in ("festival", "Hallo Marstallwache"):
            group = f"fest-group-{text}"
            reply = self.say("+491700000105", text, group)
            self.assertIsNone(app.router.get_job(f"group:{group}"))
            self.assertEqual(self.forwarded, [])
            self.assertNotIn("MarstallwacheBot", reply)

    def test_resolve_job_does_not_probe_festival_bot(self) -> None:
        self.say("+491700000106", "Hallo")
        self.assertTrue(self.probed)
        self.assertNotIn(app.router.bot_urls["marstallwache"], self.probed)

    def test_group_switch_menu_does_not_offer_festival(self) -> None:
        group = "fest-switch-group"
        app.router.set_job(f"group:{group}", "chores")
        menu = self.say("+491700000107", "admin switch bot", group)
        self.assertIn("rentals", menu)
        self.assertNotIn("festival", menu)
        self.assertNotIn("MarstallwacheBot", menu)
        self.say("+491700000107", "festival", group)
        self.assertEqual(self.forwarded[-1], ("chores", f"group:{group}", "festival"))
        self.assertEqual(app.router.get_job(f"group:{group}"), "chores")

    def test_direct_chat_can_switch_to_festival_and_is_greeted(self) -> None:
        sender = "+491700000108"
        scope = f"dm:{sender}"
        app.router.set_job(scope, "chores")
        menu = self.say(sender, "admin switch bot")
        self.assertIn("festival", menu)
        confirm = self.say(sender, "festival")
        self.assertIn("MarstallwacheBot", confirm)
        done = self.say(sender, "yes")
        self.assertIn("MarstallwacheBot", done)
        self.assertEqual(app.router.get_job(scope), "marstallwache")
        self.assertEqual(self.forwarded[-1], ("marstallwache", scope, "language en"))

    def test_no_switch_text_contains_the_keyword(self) -> None:
        texts = []
        for language in ("de", "en"):
            for old in ("chores", "rentals", "expenses", "marstallwache"):
                options = [job for job in group_router.DIRECT_PICKABLE_JOBS if job != old]
                texts.append(job_switch.pick_text(language, old, options))
                for new in group_router.DIRECT_PICKABLE_JOBS:
                    old_name, new_name = job_switch.job_name(language, old), job_switch.job_name(language, new)
                    for key in ("confirm", "cancelled", "done"):
                        texts.append(job_switch.text(language, key, old=old_name, new=new_name))
        for text in texts:
            self.assertNotIn(KEYWORD, text)
            self.assertNotIn(KEYWORD, text.replace("MarstallwacheBot", ""))


if __name__ == "__main__":
    unittest.main()
