"""Tests for the page reader (spec 011, task 1). Chrome is replaced by a fake page."""

import http.client
import json
import threading
import unittest
from contextlib import contextmanager

import reader

TOKEN = "test-token-0123456789abcdef"
URL = "https://www.fewo-direkt.de/ferienwohnung-ferienhaus/p1?chkin=2027-10-02&chkout=2027-10-09&adults=10"
FREE = "Deine Daten sind verfügbar"


class FakePage:
    def __init__(self, texts=("",), status=200, title="Villa", refused_after=None, final_url=URL, on_open=None):
        self.texts, self.status, self._title = list(texts), status, title
        self.refused_after, self.url, self.on_open = refused_after, final_url, on_open
        self.refused = 0
        self.opened, self.declined, self.waited = [], 0, 0.0

    def open(self, url, timeout):
        self.opened.append(url)
        if self.on_open:
            self.on_open()
        return self.status

    def decline_cookies(self):
        self.declined += 1

    def text(self):
        if self.refused_after == 0:
            self.refused = 1
        elif self.refused_after is not None:
            self.refused_after -= 1
        return self.texts.pop(0) if len(self.texts) > 1 else self.texts[0]

    def title(self):
        return self._title

    def wait(self, seconds):
        self.waited += seconds


def opener(page):
    @contextmanager
    def open_chrome():
        yield page
    return open_chrome


class ReadPageTest(unittest.TestCase):
    def read(self, page, wait_for=(FREE,), timeout=10):
        return reader.read_page(opener(page), URL, list(wait_for), timeout)

    def test_returns_text_once_a_phrase_shows(self):
        page = FakePage(["lädt", "lädt", f"{FREE}\n9.984 €"])
        answer = self.read(page)
        self.assertEqual(answer["outcome"], "ok")
        self.assertIn("9.984 €", answer["text"])
        self.assertEqual(page.opened, [URL])
        self.assertLess(page.waited, 10)

    def test_unknown_wording_still_returns_the_text(self):
        page = FakePage(["Etwas ganz anderes"])
        answer = self.read(page)
        self.assertEqual((answer["outcome"], answer["text"]), ("ok", "Etwas ganz anderes"))
        self.assertGreaterEqual(page.waited, 9)

    def test_refused_page_is_not_clicked_or_retried(self):
        for status in (403, 429):
            page = FakePage([FREE], status=status)
            self.assertEqual(self.read(page)["outcome"], "refused")
            self.assertEqual((len(page.opened), page.declined), (1, 0))

    def test_refused_data_request(self):
        page = FakePage(["lädt"], refused_after=1)
        answer = self.read(page)
        self.assertEqual((answer["outcome"], answer["refused_requests"]), ("refused", 1))
        self.assertLess(page.waited, 9)  # gives up at once

    def test_bot_check_is_refused_and_left_alone(self):
        page = FakePage(["Zeig uns, dass du ein Mensch bist"], title="Bot or Not?")
        self.assertEqual(self.read(page)["outcome"], "refused")
        self.assertEqual(page.declined, 0)

    def test_long_page_mentioning_a_robot_is_no_bot_check(self):
        page = FakePage(["Staubsauger-Roboter, captcha " + "x " * 3000 + FREE])
        self.assertEqual(self.read(page)["outcome"], "ok")

    def test_other_http_error_or_redirect_elsewhere_is_an_error(self):
        self.assertEqual(self.read(FakePage([FREE], status=500))["outcome"], "error")
        self.assertEqual(self.read(FakePage([FREE], final_url="https://example.com/"))["outcome"], "error")

    def test_crash_is_an_error(self):
        def boom():
            raise RuntimeError("chrome is gone")
        self.assertEqual(self.read(FakePage(on_open=boom))["outcome"], "error")


class RefusalCountTest(unittest.TestCase):
    def test_only_the_site_s_own_data_requests_count(self):
        own = "https://www.fewo-direkt.de/graphql"
        self.assertTrue(reader.is_refusal(own, "fetch", 429))
        self.assertTrue(reader.is_refusal(own, "xhr", 403))
        self.assertFalse(reader.is_refusal(own, "fetch", 200))
        self.assertFalse(reader.is_refusal(own, "image", 403))
        self.assertFalse(reader.is_refusal("https://ads.example.com/x", "fetch", 403))

    def test_log_names_the_graphql_operation(self):
        self.assertEqual(reader.operation_name('{"operationName": "PropertyRatesDateSelector"}'), " (PropertyRatesDateSelector)")
        self.assertEqual(reader.operation_name('[{"operationName": "A"}, {"operationName": "B"}, 3]'), " (A, B)")
        for body in (None, "", "not json", "{}", '{"operationName": 5}'):
            self.assertEqual(reader.operation_name(body), "")


class AllowedUrlTest(unittest.TestCase):
    def test_allowed(self):
        for url in (URL, "https://fewo-direkt.de/x"):
            self.assertTrue(reader.allowed_url(url), url)

    def test_not_allowed(self):
        for url in ("http://www.fewo-direkt.de/x", "https://fewo-direkt.de.example.com/x", "https://notfewo-direkt.de/x",
                    "https://example.com/?u=fewo-direkt.de", "https://fewo-direkt.de@example.com/", "file:///etc/passwd",
                    "https://example.com\\@fewo-direkt.de/", "https://www.fewo-direkt.de:8443/", "https://a b.fewo-direkt.de/",
                    "https://[bad", "", None, 5):
            self.assertFalse(reader.allowed_url(url), url)


class FakeButton:
    def __init__(self, page, name):
        self.page, self.name, self.first = page, name, self

    def is_visible(self):
        return self.name in self.page.visible

    def click(self, timeout=None):
        self.page.clicked.append(self.name)


class FakeBannerPage:
    def __init__(self, *visible):
        self.visible, self.clicked = visible, []

    def locator(self, selector):
        return FakeButton(self, selector)

    def get_by_role(self, role, name):
        hit = next((v for v in self.visible if name.search(v)), "-")
        return FakeButton(self, hit)


class CookieTest(unittest.TestCase):
    def test_declines(self):
        for button in ("#onetrust-reject-all-handler", "Alle ablehnen"):
            page = FakeBannerPage(button, "Akzeptieren", "#onetrust-accept-btn-handler")
            reader.decline_cookies(page)
            self.assertEqual(page.clicked, [button])

    def test_never_accepts(self):
        page = FakeBannerPage("Akzeptieren", "Alle akzeptieren", "#onetrust-accept-btn-handler", "Zwecke anzeigen")
        reader.decline_cookies(page)
        self.assertEqual(page.clicked, [])


class ServerTest(unittest.TestCase):
    def setUp(self):
        self.started, self.go = threading.Event(), threading.Event()
        self.go.set()

        def slow():
            self.started.set()
            self.go.wait(5)
        self.page = FakePage([FREE], on_open=slow)
        self.server = reader.make_server("127.0.0.1", 0, TOKEN, opener(self.page))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.go.set()
        self.server.shutdown()
        self.server.server_close()

    def call(self, method="POST", path="/read", body=None, token=TOKEN):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=5)
        body = {"url": URL, "wait_for": [FREE], "timeout": 10} if body is None else body
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()
        headers = {"Authorization": f"Bearer {token}"} if token is not None else {}
        connection.request(method, path, raw if method == "POST" else None, headers)
        response = connection.getresponse()
        data = json.loads(response.read())
        connection.close()
        return response.status, data

    def test_health_needs_no_token(self):
        self.assertEqual(self.call("GET", "/health", token=None), (200, {"status": "ok"}))

    def test_read(self):
        status, data = self.call()
        self.assertEqual((status, data["outcome"], data["text"]), (200, "ok", FREE))

    def test_missing_or_wrong_token(self):
        for token in (None, "", "wrong", "wröng"):
            self.assertEqual(self.call(token=token.encode().decode("latin-1") if token else token)[0], 401)
        self.assertEqual(self.page.opened, [])

    def test_bad_requests(self):
        for body in ({"url": "https://fewo-direkt.de.example.com/"}, {}, [], b"not json",
                     {"url": URL, "wait_for": "text"}, {"url": URL, "timeout": "long"}, {"url": URL, "timeout": True}):
            self.assertEqual(self.call(body=body)[0], 400, body)
        self.assertEqual(self.page.opened, [])

    def test_unknown_path(self):
        self.assertEqual(self.call("GET", "/")[0], 404)
        self.assertEqual(self.call("POST", "/other")[0], 404)

    def test_second_request_during_a_load(self):
        self.go.clear()
        results = []
        first = threading.Thread(target=lambda: results.append(self.call()[0]))
        first.start()
        self.assertTrue(self.started.wait(5))
        self.assertEqual(self.call()[0], 409)
        self.go.set()
        first.join(5)
        self.assertEqual(results, [200])
        self.assertEqual(self.call()[0], 200)  # free again


class TokenTest(unittest.TestCase):
    def test_short_token_is_rejected(self):
        with self.assertRaises(SystemExit):
            reader.checked_token("short\n")
        self.assertEqual(reader.checked_token(TOKEN + "\n"), TOKEN)


if __name__ == "__main__":
    unittest.main()
