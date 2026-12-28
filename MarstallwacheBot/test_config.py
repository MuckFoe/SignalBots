"""Task 1: Config from env and the festival clock (Time zone NFR)."""

import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

import clock
from config import Config, ConfigError, load_config

REQUIRED = {"FESTIVAL_SHEET_ID": "sheet-123", "OPERATOR_CHAT": "+49111"}


class ConfigTest(unittest.TestCase):
    def test_defaults_when_only_required_keys_set(self):
        cfg = load_config(dict(REQUIRED))
        self.assertEqual(cfg.festival_sheet_id, "sheet-123")
        self.assertEqual(cfg.operator_chat, "+49111")
        self.assertEqual(cfg.festival_keyword, "Marstallwache")
        self.assertEqual(cfg.google_token_file, "/secrets/marstallwache-google-token.json")
        self.assertEqual(cfg.festival_tz, "Europe/Berlin")
        self.assertEqual(cfg.plan_poll_minutes, 10)
        self.assertEqual(cfg.llm_base_url, "")
        self.assertEqual(cfg.llm_model, "")
        self.assertEqual(cfg.llm_timeout_seconds, 60)
        self.assertEqual(cfg.layout_reasoning, "low")
        self.assertEqual(cfg.layout_timeout_seconds, 900)
        self.assertEqual(cfg.database_path, "marstallwache.db")

    def test_env_overrides(self):
        env = dict(REQUIRED, FESTIVAL_KEYWORD="Wache", FESTIVAL_TZ="UTC",
                   PLAN_POLL_MINUTES="5", FESTIVAL_LLM_TIMEOUT_SECONDS="30",
                   LLM_BASE_URL="http://mini:11434/v1", LLM_MODEL="qwen",
                   GOOGLE_TOKEN_FILE="/t.json", DATABASE_PATH="/data/m.db",
                   FESTIVAL_LAYOUT_REASONING="medium", FESTIVAL_LAYOUT_TIMEOUT_SECONDS="1200")
        cfg = load_config(env)
        self.assertEqual(cfg.festival_keyword, "Wache")
        self.assertEqual(cfg.festival_tz, "UTC")
        self.assertEqual(cfg.plan_poll_minutes, 5)
        self.assertEqual(cfg.llm_timeout_seconds, 30)
        self.assertEqual(cfg.llm_base_url, "http://mini:11434/v1")
        self.assertEqual(cfg.llm_model, "qwen")
        self.assertEqual(cfg.google_token_file, "/t.json")
        self.assertEqual(cfg.database_path, "/data/m.db")
        self.assertEqual(cfg.layout_reasoning, "medium")
        self.assertEqual(cfg.layout_timeout_seconds, 1200)

    def test_bad_layout_timeout_raises_clear_error(self):
        with self.assertRaises(ConfigError) as ctx:
            load_config(dict(REQUIRED, FESTIVAL_LAYOUT_TIMEOUT_SECONDS="long"))
        self.assertIn("FESTIVAL_LAYOUT_TIMEOUT_SECONDS", str(ctx.exception))

    def test_frozen(self):
        cfg = load_config(dict(REQUIRED))
        with self.assertRaises(Exception):
            cfg.festival_keyword = "x"  # type: ignore[misc]
        self.assertIsInstance(cfg, Config)

    def test_missing_sheet_id_raises_clear_error(self):
        with self.assertRaises(ConfigError) as ctx:
            load_config({"OPERATOR_CHAT": "+49111"})
        self.assertIn("FESTIVAL_SHEET_ID", str(ctx.exception))

    def test_missing_operator_chat_raises_clear_error(self):
        with self.assertRaises(ConfigError) as ctx:
            load_config({"FESTIVAL_SHEET_ID": "s", "OPERATOR_CHAT": "  "})
        self.assertIn("OPERATOR_CHAT", str(ctx.exception))


class ClockTest(unittest.TestCase):
    def tearDown(self):
        clock.reset()

    def test_now_is_aware_and_berlin_by_default(self):
        clock.configure(load_config(dict(REQUIRED)).festival_tz)
        now = clock.now()
        self.assertIsNotNone(now.tzinfo)
        self.assertEqual(str(now.tzinfo), "Europe/Berlin")

    def test_default_without_configure_is_berlin(self):
        self.assertEqual(str(clock.now().tzinfo), "Europe/Berlin")

    def test_festival_tz_overrides(self):
        clock.configure(load_config(dict(REQUIRED, FESTIVAL_TZ="UTC")).festival_tz)
        self.assertEqual(str(clock.now().tzinfo), "UTC")

    def test_tests_can_replace_now(self):
        fixed = datetime(2026, 7, 4, 13, 0, tzinfo=ZoneInfo("Europe/Berlin"))
        clock.set_now(lambda: fixed)
        self.assertEqual(clock.now(), fixed)
        clock.reset()
        self.assertNotEqual(clock.now(), fixed)


if __name__ == "__main__":
    unittest.main()
