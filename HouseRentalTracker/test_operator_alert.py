import os
import unittest
from datetime import date, datetime
from unittest import mock
from zoneinfo import ZoneInfo

import operator_alert

BERLIN = ZoneInfo("Europe/Berlin")
MON, WED, FRI = date(2026, 12, 21), date(2026, 12, 23), date(2026, 12, 25)
NOW = datetime(2026, 12, 25, 14, 5, tzinfo=BERLIN)
OPERATOR = "+491701234567"


class FakeSignal:
    def __init__(self, fail: bool = False) -> None:
        self.sent: list[tuple[str, str]] = []
        self.fail = fail

    def send_message(self, to_number: str, message: str) -> None:
        self.sent.append((to_number, message))
        if self.fail:
            raise RuntimeError("signal down")


class SitePausedTests(unittest.TestCase):
    def test_fr11_operator_gets_one_message_and_log_has_same_text(self) -> None:
        client = FakeSignal()
        with mock.patch.dict(os.environ, {"RENTAL_OPERATOR_NUMBER": OPERATOR}):
            with self.assertLogs("operator_alert", level="WARNING") as logs:
                operator_alert.site_paused("fewo-direkt.de", [MON, WED, FRI], client, NOW)

        self.assertEqual(len(client.sent), 1)
        to_number, text = client.sent[0]
        self.assertEqual(to_number, OPERATOR)
        self.assertIn("fewo-direkt.de", text)
        for day in ("21.12.2026", "23.12.2026", "25.12.2026"):
            self.assertIn(day, text)
        self.assertIn("docker compose exec rentals python reading_admin.py resume fewo-direkt.de", text)
        warnings = [r for r in logs.records if r.levelname == "WARNING"]
        self.assertEqual([r.getMessage() for r in warnings], [text])

    def test_without_operator_number_only_logs(self) -> None:
        client = FakeSignal()
        env = {k: v for k, v in os.environ.items() if k != "RENTAL_OPERATOR_NUMBER"}
        with mock.patch.dict(os.environ, env, clear=True):
            with self.assertLogs("operator_alert", level="WARNING") as logs:
                operator_alert.site_paused("fewo-direkt.de", [MON, WED, FRI], client, NOW)

        self.assertEqual(client.sent, [])
        messages = [r.getMessage() for r in logs.records if r.levelname == "WARNING"]
        self.assertEqual(len(messages), 1)
        self.assertIn("fewo-direkt.de", messages[0])
        self.assertIn("25.12.2026", messages[0])

    def test_blank_operator_number_counts_as_missing(self) -> None:
        client = FakeSignal()
        with mock.patch.dict(os.environ, {"RENTAL_OPERATOR_NUMBER": "  "}):
            with self.assertLogs("operator_alert", level="WARNING"):
                operator_alert.site_paused("fewo-direkt.de", [MON, WED, FRI], client, NOW)
        self.assertEqual(client.sent, [])

    def test_send_failure_does_not_raise_and_message_is_still_logged(self) -> None:
        client = FakeSignal(fail=True)
        with mock.patch.dict(os.environ, {"RENTAL_OPERATOR_NUMBER": OPERATOR}):
            with self.assertLogs("operator_alert", level="WARNING") as logs:
                operator_alert.site_paused("fewo-direkt.de", [MON, WED, FRI], client, NOW)
        self.assertEqual(len(client.sent), 1)
        self.assertIn(client.sent[0][1], [r.getMessage() for r in logs.records])

    def test_days_are_listed_in_order_without_duplicates(self) -> None:
        text = operator_alert.pause_text("fewo-direkt.de", [FRI, MON, WED, MON], NOW)
        self.assertIn("an 3 Tagen abgewiesen: Mo 21.12.2026, Mi 23.12.2026, Fr 25.12.2026.", text)
        self.assertEqual(text.count("21.12.2026"), 1)


class StartupWarningTests(unittest.TestCase):
    def test_warns_when_setting_missing(self) -> None:
        env = {k: v for k, v in os.environ.items() if k != "RENTAL_OPERATOR_NUMBER"}
        with mock.patch.dict(os.environ, env, clear=True):
            with self.assertLogs("operator_alert", level="WARNING") as logs:
                self.assertFalse(operator_alert.warn_if_unconfigured())
        self.assertEqual(len(logs.records), 1)
        self.assertIn("RENTAL_OPERATOR_NUMBER", logs.records[0].getMessage())

    def test_silent_when_setting_present(self) -> None:
        with mock.patch.dict(os.environ, {"RENTAL_OPERATOR_NUMBER": OPERATOR}):
            with self.assertNoLogs("operator_alert", level="WARNING"):
                self.assertTrue(operator_alert.warn_if_unconfigured())


if __name__ == "__main__":
    unittest.main()
