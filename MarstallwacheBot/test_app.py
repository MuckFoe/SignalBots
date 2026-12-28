"""Tests for app.py (task 33): router contract, send loop, plan and reminder loops.

FR1, FR4, FR18, FR33, Timeliness NFR, Reliability NFR, Out of scope (group chats).
Loops are tested one step at a time; nothing sleeps and no thread starts.
"""
from __future__ import annotations

import unittest
from datetime import datetime, timedelta
from unittest import mock
from zoneinfo import ZoneInfo

import app as app_module
from config import load_config
from plan_parse import Shift
from storage import Storage
from testing_fakes import FakeLlm, FakeSheet

TZ = ZoneInfo("Europe/Berlin")
NOW = datetime(2027, 7, 1, 12, 0, tzinfo=TZ)
A = "dm:+491111"
ENV = {"FESTIVAL_SHEET_ID": "sheet-1", "OPERATOR_CHAT": "+490000"}


def shift(sid, day, start_h, names):
    start = datetime(2027, 7, day, start_h, 0, tzinfo=TZ)
    return Shift(sid, "Tor", start, start + timedelta(hours=2), "Plan", 0,
                 tuple((n, "'Plan'!E2") for n in names))


class FakeSender:
    def __init__(self, fail_times=0):
        self.fail_times = fail_times
        self.sent = []

    def send_message(self, target, message):
        if self.fail_times > 0:
            self.fail_times -= 1
            raise RuntimeError("send failed")
        self.sent.append((target, message))


class AppTestBase(unittest.TestCase):
    def setUp(self):
        self.cfg = load_config(ENV)
        self.db = Storage(":memory:")
        self.sheet = FakeSheet()
        self.intent_llm = FakeLlm()
        self.layout_llm = FakeLlm()
        self.signal = FakeSender()
        self.whatsapp = FakeSender()
        self.bot = app_module.configure(
            self.cfg, storage=self.db, sheet=self.sheet, intent_llm=self.intent_llm,
            layout_llm=self.layout_llm, signal=self.signal, whatsapp=self.whatsapp)
        self.client = app_module.app.test_client()

    def tearDown(self):
        self.db.close()


class ContractTest(AppTestBase):
    def test_health(self):
        response = self.client.get("/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {"status": "ok", "service": "marstallwache-bot"})

    def test_scope_unknown_chat(self):
        body = self.client.post("/internal/scope", json={"scope_id": A}).get_json()
        self.assertEqual(body, {"scope_id": A, "has_admins": False, "is_ready": False,
                                "is_admin": False, "language": None})

    def test_scope_reports_accepted_plan_name_and_language(self):
        self.db.create_chat(A, "+491111", NOW)
        self.db.accept_chat(A)
        self.db.set_language(A, "en")
        body = self.client.post("/internal/scope", json={"scope_id": A, "sender": "+491111"}).get_json()
        self.assertTrue(body["has_admins"])
        self.assertFalse(body["is_ready"])
        self.assertFalse(body["is_admin"])
        self.assertEqual(body["language"], "en")
        self.db.replace_shifts([shift("s1", 10, 14, ["Anna"])])
        self.db.claim_name(A, "Anna")
        body = self.client.post("/internal/scope", json={"scope_id": A}).get_json()
        self.assertTrue(body["is_ready"])

    def test_scope_needs_scope_id(self):
        self.assertEqual(self.client.post("/internal/scope", json={}).status_code, 400)

    def test_handle_group_message_gets_empty_reply_and_stores_nothing(self):
        body = self.client.post("/internal/handle", json={
            "scope_id": "group:abc", "sender": "+491111", "message": "Marstallwache",
            "group_id": "abc"}).get_json()
        self.assertEqual(body, {"status": "processed", "reply": ""})
        self.assertIsNone(self.db.get_chat("group:abc"))

    def test_handle_direct_chat_runs_dialogue_with_scope_id_and_keyword(self):
        with mock.patch.object(app_module.dialogue, "handle_message",
                               return_value=["hallo", "welcher Name?"]) as handle:
            body = self.client.post("/internal/handle", json={
                "scope_id": A, "sender": "+491111", "message": "Marstallwache",
                "group_id": None}).get_json()
        self.assertEqual(body, {"status": "processed", "reply": ["hallo", "welcher Name?"]})
        args, kwargs = handle.call_args
        self.assertIs(args[0], self.db)
        self.assertIs(args[1], self.sheet)
        self.assertIs(args[2], self.intent_llm)
        self.assertEqual(args[3], A)
        self.assertEqual(args[4], "Marstallwache")
        self.assertEqual(kwargs.get("keyword"), "Marstallwache")

    def test_handle_real_dialogue_accepts_keyword_chat(self):
        body = self.client.post("/internal/handle", json={
            "scope_id": A, "sender": "+491111", "message": "Marstallwache"}).get_json()
        self.assertEqual(body["status"], "processed")
        self.assertTrue(body["reply"])
        chat = self.db.get_chat(A)
        self.assertTrue(chat["accepted"])
        self.assertEqual(chat["target"], "+491111")

    def test_handle_language_command_from_router_sets_language(self):
        self.client.post("/internal/handle", json={
            "scope_id": A, "sender": "+491111", "message": "language en", "group_id": None})
        self.assertEqual(self.db.get_chat(A)["language"], "en")

    def test_handle_needs_scope_and_sender(self):
        self.assertEqual(self.client.post("/internal/handle", json={"message": "x"}).status_code, 400)

    def test_handle_error_gives_empty_reply(self):
        with mock.patch.object(app_module.dialogue, "handle_message", side_effect=RuntimeError("boom")):
            with self.assertLogs(app_module.app.logger, "ERROR"):
                body = self.client.post("/internal/handle", json={
                    "scope_id": A, "sender": "+491111", "message": "hi"}).get_json()
        self.assertEqual(body, {"status": "processed", "reply": ""})


class SendLoopTest(AppTestBase):
    def test_no_pending_row(self):
        self.assertFalse(app_module.send_step(self.bot))

    def test_signal_and_whatsapp_targets(self):
        self.db.enqueue("+491111", "one", NOW)
        self.db.enqueue("4917@c.us", "two", NOW)
        self.assertTrue(app_module.send_step(self.bot))
        self.assertTrue(app_module.send_step(self.bot))
        self.assertEqual(self.signal.sent, [("+491111", "one")])
        self.assertEqual(self.whatsapp.sent, [("4917@c.us", "two")])
        self.assertIsNone(self.db.next_outbox())

    def test_sent_row_is_marked_sent(self):
        oid = self.db.enqueue("+491111", "one", NOW)
        app_module.send_step(self.bot)
        self.assertEqual(self.db.outbox_row(oid)["status"], "sent")

    def test_fails_three_times_then_failed(self):
        self.signal.fail_times = 99
        oid = self.db.enqueue("+491111", "one", NOW)
        with self.assertLogs(app_module.app.logger, "WARNING"):
            app_module.send_step(self.bot)
            self.assertEqual(self.db.outbox_row(oid)["status"], "pending")
            app_module.send_step(self.bot)
            self.assertEqual(self.db.outbox_row(oid)["status"], "pending")
            app_module.send_step(self.bot)
        row = self.db.outbox_row(oid)
        self.assertEqual(row["status"], "failed")
        self.assertEqual(row["attempts"], 3)
        self.assertIsNone(self.db.next_outbox())

    def test_second_attempt_succeeds(self):
        self.signal.fail_times = 1
        oid = self.db.enqueue("+491111", "one", NOW)
        with self.assertLogs(app_module.app.logger, "WARNING"):
            app_module.send_step(self.bot)
        app_module.send_step(self.bot)
        self.assertEqual(self.db.outbox_row(oid)["status"], "sent")
        self.assertEqual(self.signal.sent, [("+491111", "one")])


class PlanAndReminderLoopTest(AppTestBase):
    def test_plan_step_reads_with_layout_llm_and_operator_then_purges(self):
        with mock.patch.object(app_module.plan_sync, "run_once") as run_once, \
                mock.patch.object(app_module.plan_sync, "purge_if_over") as purge:
            app_module.plan_step(self.bot, NOW)
        run_once.assert_called_once_with(self.db, self.sheet, self.layout_llm, NOW,
                                         operator="+490000")
        purge.assert_called_once_with(self.db, NOW, operator="+490000")

    def test_plan_step_survives_errors(self):
        with mock.patch.object(app_module.plan_sync, "run_once", side_effect=RuntimeError("x")), \
                mock.patch.object(app_module.plan_sync, "purge_if_over") as purge:
            with self.assertLogs(app_module.app.logger, "ERROR"):
                app_module.plan_step(self.bot, NOW)
        purge.assert_called_once()

    def test_reminder_step_runs_reminders(self):
        with mock.patch.object(app_module.reminders, "run_once", return_value=2) as run_once:
            self.assertEqual(app_module.reminder_step(self.bot, NOW), 2)
        run_once.assert_called_once_with(self.db, NOW)

    def test_timeliness_intervals(self):
        self.assertEqual(app_module.REMINDER_INTERVAL_SECONDS, 30)
        self.assertLessEqual(app_module.REMINDER_INTERVAL_SECONDS, 120)
        self.assertEqual(app_module.plan_interval_seconds(self.cfg), 600)
        self.assertLessEqual(app_module.plan_interval_seconds(self.cfg), 15 * 60)
        cfg = load_config({**ENV, "PLAN_POLL_MINUTES": "5"})
        self.assertEqual(app_module.plan_interval_seconds(cfg), 300)


class BuildTest(unittest.TestCase):
    def test_build_bot_from_config(self):
        cfg = load_config({**ENV, "LLM_BASE_URL": "http://llm:11434/v1", "LLM_MODEL": "m",
                           "FESTIVAL_LAYOUT_REASONING": "medium",
                           "FESTIVAL_LAYOUT_TIMEOUT_SECONDS": "700",
                           "DATABASE_PATH": ":memory:"})
        env = {"SIGNAL_API_URL": "http://signal:8080", "SIGNAL_BOT_NUMBER": "+4999",
               "WHATSAPP_API_URL": "http://wa:3000", "WHATSAPP_API_KEY": "k"}
        bot = app_module.build_bot(cfg, env)
        try:
            self.assertEqual(bot.intent_llm.reasoning_effort, "none")
            self.assertEqual(bot.intent_llm.timeout, 60)
            self.assertEqual(bot.layout_llm.reasoning_effort, "medium")
            self.assertEqual(bot.layout_llm.timeout, 700)
            self.assertEqual(bot.signal.api_url, "http://signal:8080")
            self.assertEqual(bot.signal.from_number, "+4999")
            self.assertEqual(bot.whatsapp.api_url, "http://wa:3000")
            self.assertEqual(bot.sheet.sheet_id, "sheet-1")
            self.assertEqual(bot.sheet.token_file, cfg.google_token_file)
        finally:
            bot.storage.close()


if __name__ == "__main__":
    unittest.main()
