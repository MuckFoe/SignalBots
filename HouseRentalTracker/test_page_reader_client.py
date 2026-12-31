from __future__ import annotations

import json
import os
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

import page_reader_client
from page_reader_client import LoadResult, load

URL = "https://www.fewo-direkt.de/ferienwohnung-ferienhaus/p123?chkin=2027-10-02&chkout=2027-10-09"
WAIT_FOR = ["Deine Daten sind verfügbar"]
TOKEN = "t" * 32


class FakeReader:
    """A local stand-in for the Mac mini: answers every POST with the given status and body."""

    def __init__(self, status: int = 200, body: dict | None = None, delay: float = 0.0) -> None:
        self.status, self.body, self.delay = status, body or {}, delay
        self.requests: list[dict] = []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                raw = self.rfile.read(int(self.headers.get("Content-Length", "0")))
                fake.requests.append({"path": self.path, "auth": self.headers.get("Authorization"),
                                      "body": json.loads(raw)})
                if fake.delay:
                    time.sleep(fake.delay)
                data = json.dumps(fake.body).encode()
                try:
                    self.send_response(fake.status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                except OSError:
                    pass

            def log_message(self, *args) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def reply(outcome: str, text: str = "") -> dict:
    return {"outcome": outcome, "refused_requests": 0, "text": text, "seconds": 3.2}


class LoadTest(unittest.TestCase):
    def serve(self, **kwargs) -> FakeReader:
        fake = FakeReader(**kwargs)
        self.addCleanup(fake.close)
        patcher = mock.patch.dict(os.environ, {"PAGE_READER_URL": fake.url + "/", "PAGE_READER_TOKEN": TOKEN})
        patcher.start()
        self.addCleanup(patcher.stop)
        return fake

    def test_ok_returns_text_and_sends_one_read_with_browser(self):
        fake = self.serve(body=reply("ok", "Deine Daten sind verfügbar 1.234 €"))
        result = load(URL, WAIT_FOR, "last_resort", timeout=20)
        self.assertEqual(result, LoadResult("ok", "Deine Daten sind verfügbar 1.234 €", None))
        self.assertEqual(len(fake.requests), 1)
        request = fake.requests[0]
        self.assertEqual(request["path"], "/read")
        self.assertEqual(request["auth"], f"Bearer {TOKEN}")
        self.assertEqual(request["body"], {"url": URL, "wait_for": WAIT_FOR, "timeout": 20, "browser": "last_resort"})

    def test_calendar_is_asked_for_and_passed_on(self):
        days = [{"date": "2027-07-03", "state": "available", "selectable": True, "price": 600},
                {"date": "2027-07-04"}, "junk"]
        fake = self.serve(body={**reply("ok", "Deine Daten sind verfügbar"), "calendar": days})
        result = load(URL, WAIT_FOR, "ordinary", calendar_months=6, calendar_from="2027-07")
        self.assertEqual(result.calendar, days[:1])  # days without a state or not a dict are dropped
        self.assertEqual((fake.requests[0]["body"]["calendar_months"], fake.requests[0]["body"]["calendar_from"]),
                         (6, "2027-07"))

    def test_no_calendar_unless_asked_and_null_stays_none(self):
        fake = self.serve(body={**reply("ok", "x"), "calendar": None})
        self.assertIsNone(load(URL, WAIT_FOR, "ordinary", calendar_months=3).calendar)
        self.assertNotIn("calendar_from", fake.requests[0]["body"])
        load(URL, WAIT_FOR, "ordinary")
        self.assertNotIn("calendar_months", fake.requests[1]["body"])

    def test_refused_after_exactly_one_request(self):
        fake = self.serve(body=reply("refused", "Bot or not?"))
        result = load(URL, WAIT_FOR, "ordinary")
        self.assertEqual(result.outcome, "refused")
        self.assertIsNone(result.next_at)
        self.assertEqual(len(fake.requests), 1)

    def test_reader_cap_is_capped_with_next_at_never_refused(self):
        when = datetime(2027, 1, 4, 9, 30, tzinfo=timezone(timedelta(hours=1)))
        fake = self.serve(status=429, body={"error": "cap", "next_at": when.isoformat()})
        result = load(URL, WAIT_FOR, "ordinary")
        self.assertEqual(result.outcome, "capped")
        self.assertEqual(result.next_at, when)
        self.assertEqual(len(fake.requests), 1)

    def test_cap_with_unreadable_next_at_is_still_capped(self):
        self.serve(status=429, body={"error": "cap", "next_at": "soon"})
        result = load(URL, WAIT_FOR, "ordinary")
        self.assertEqual(result.outcome, "capped")
        self.assertIsNone(result.next_at)

    def test_reader_error_outcome_is_error(self):
        self.serve(body=reply("error"))
        self.assertEqual(load(URL, WAIT_FOR, "ordinary").outcome, "error")

    def test_other_http_errors_are_error_after_one_request(self):
        for status, body in [(409, {"error": "busy"}), (401, {"error": "token missing or wrong"}),
                             (400, {"error": "bad request"}), (500, {}), (429, {"error": "other"})]:
            with self.subTest(status=status):
                fake = self.serve(status=status, body=body)
                result = load(URL, WAIT_FOR, "ordinary")
                self.assertEqual(result.outcome, "error")
                self.assertEqual(len(fake.requests), 1)

    def test_timeout_is_error_after_one_request(self):
        fake = self.serve(body=reply("ok", "late"), delay=1.0)
        with mock.patch.object(page_reader_client, "HTTP_EXTRA_SECONDS", 0):
            result = load(URL, WAIT_FOR, "ordinary", timeout=0.1)
        self.assertEqual(result.outcome, "error")
        self.assertEqual(len(fake.requests), 1)

    def test_connection_error_is_error(self):
        fake = FakeReader()
        address = fake.url
        fake.close()
        with mock.patch.dict(os.environ, {"PAGE_READER_URL": address, "PAGE_READER_TOKEN": TOKEN}):
            self.assertEqual(load(URL, WAIT_FOR, "ordinary").outcome, "error")

    def test_unreadable_reply_is_error(self):
        self.serve(body={"something": "else"})
        self.assertEqual(load(URL, WAIT_FOR, "ordinary").outcome, "error")

    def test_without_settings_nothing_is_sent(self):
        with mock.patch.dict(os.environ, {"PAGE_READER_URL": "", "PAGE_READER_TOKEN": ""}):
            with mock.patch("urllib.request.urlopen") as urlopen:
                result = load(URL, WAIT_FOR, "ordinary")
        self.assertEqual(result.outcome, "error")
        urlopen.assert_not_called()


if __name__ == "__main__":
    unittest.main()
