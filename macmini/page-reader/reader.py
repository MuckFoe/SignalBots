"""Page reader: opens one fewo-direkt page in a visible Chrome and returns its text (spec 011).

Runs on the Mac mini in the logged-in desktop session. The rental bot asks for a page and works
out what the text means; nothing is interpreted here. Chrome is used as it is: its own user agent,
no disguise. If the site refuses, the answer is "refused" and nothing is tried again.

    POST /read     {"url": ..., "wait_for": [texts], "timeout": seconds}   Authorization: Bearer <token>
                   -> {"outcome": "ok" | "refused" | "error", "refused_requests", "text", "seconds"}
    GET  /health   -> {"status": "ok"}

Settings: PAGE_READER_TOKEN_FILE (default: "token" beside this file), PAGE_READER_HOST (default
127.0.0.1), PAGE_READER_PORT (default 8765).
"""

from __future__ import annotations

import hmac
import json
import logging
import os
import re
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

logger = logging.getLogger("page-reader")

SITE = "fewo-direkt.de"
REFUSED_STATUS = {403, 429}
MAX_BODY = 10_000
STEP_SECONDS = 0.5
SETTLE_SECONDS = 1.0  # the price is drawn just after the availability line

# A bot check is a short page of its own, so long pages that mention these words don't count.
BOT_CHECK = re.compile(r"bot or not|captcha|dass du (ein mensch|kein roboter)|are you (a )?human|not a robot", re.I)
BOT_CHECK_MAX_CHARS = 2000

# Declining only. If none of these is there, the banner stays open.
DECLINE_SELECTOR = "#onetrust-reject-all-handler"
DECLINE_TEXT = re.compile(r"^\s*(alle(s)? ablehnen|ablehnen|nur (notwendige|erforderliche).*|reject all|decline all)\s*$", re.I)


def _on_site(host: str | None) -> bool:
    host = (host or "").lower()
    return host == SITE or host.endswith("." + SITE)


def allowed_url(url: object) -> bool:
    # Characters that Chrome and urlsplit may read differently are refused outright.
    if not isinstance(url, str) or re.search(r"[\s\\@]", url):
        return False
    try:
        parts = urlsplit(url)
        return parts.scheme == "https" and parts.port in (None, 443) and _on_site(parts.hostname)
    except ValueError:
        return False


def is_refusal(url: str, resource_type: str, status: int) -> bool:
    """Only the site's own data requests count; blocked trackers say nothing about the page."""
    return status in REFUSED_STATUS and resource_type in ("xhr", "fetch") and _on_site(urlsplit(url).hostname)


def operation_name(post_data: str | None) -> str:
    """The GraphQL operation a refused request asked for, so the log says which one it was."""
    try:
        body = json.loads(post_data or "")
    except ValueError:
        return ""
    names = [item.get("operationName") for item in (body if isinstance(body, list) else [body]) if isinstance(item, dict)]
    names = [name for name in names if isinstance(name, str) and name]
    return f" ({', '.join(names)})" if names else ""


def decline_cookies(page) -> None:
    for button in (page.locator(DECLINE_SELECTOR).first, page.get_by_role("button", name=DECLINE_TEXT).first):
        try:
            if button.is_visible():
                button.click(timeout=2000)
                return
        except Exception:  # the banner went away or is covered: leave it alone
            continue


class ChromePage:
    """The few things read_page needs from a Playwright page."""

    def __init__(self, page) -> None:
        self._page = page
        self.refused = 0
        page.on("response", self._on_response)

    def _on_response(self, response) -> None:
        if is_refusal(response.url, response.request.resource_type, response.status):
            self.refused += 1
            logger.warning("Refused request: HTTP %s %s %s%s", response.status, response.request.method,
                           response.url, operation_name(response.request.post_data))

    @property
    def url(self) -> str:
        return self._page.url

    def open(self, url: str, timeout: float) -> int:
        response = self._page.goto(url, wait_until="domcontentloaded", timeout=timeout * 1000)
        return response.status if response else 0

    def decline_cookies(self) -> None:
        decline_cookies(self._page)

    def text(self) -> str:
        return self._page.inner_text("body", timeout=5000)

    def title(self) -> str:
        return self._page.title()

    def wait(self, seconds: float) -> None:
        self._page.wait_for_timeout(seconds * 1000)


@contextmanager
def open_chrome():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="chrome", headless=False)
        try:
            yield ChromePage(browser.new_context(locale="de-DE").new_page())  # a new context is a fresh profile
        finally:
            browser.close()


def _load(page, url: str, wait_for: list[str], timeout: float) -> tuple[str, str]:
    """(outcome, text)"""
    status = page.open(url, timeout)
    if status in REFUSED_STATUS:
        return "refused", ""
    if status != 200 or not allowed_url(page.url):
        logger.warning("Unexpected answer: HTTP %s", status)
        return "error", ""

    waited = 0.0
    declined = False
    while True:
        text = page.text()
        if page.refused:
            return "refused", text
        if len(text) < BOT_CHECK_MAX_CHARS and BOT_CHECK.search(f"{page.title()}\n{text}"):
            return "refused", text
        if any(phrase in text for phrase in wait_for):
            page.wait(SETTLE_SECONDS)
            return ("refused" if page.refused else "ok"), page.text()
        if waited >= timeout:
            return "ok", text
        if not declined and waited >= 2:  # the banner needs a moment to appear
            page.decline_cookies()
            declined = True
        page.wait(STEP_SECONDS)
        waited += STEP_SECONDS


def read_page(opener, url: str, wait_for: list[str], timeout: float) -> dict:
    started = time.monotonic()
    refused = 0
    try:
        with opener() as page:
            try:
                outcome, text = _load(page, url, wait_for, timeout)
            finally:
                refused = page.refused
    except Exception as exc:
        logger.warning("Load failed: %s", exc)
        outcome, text = "error", ""
    seconds = round(time.monotonic() - started, 1)
    logger.info("%s: %s, %d refused requests, %d chars, %s s", url, outcome, refused, len(text), seconds)
    return {"outcome": outcome, "refused_requests": refused, "text": text, "seconds": seconds}


def _parse(raw: bytes) -> tuple[str, list[str], float] | None:
    try:
        body = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(body, dict) or not allowed_url(body.get("url")):
        return None
    wait_for, timeout = body.get("wait_for", []), body.get("timeout", 25)
    if not isinstance(wait_for, list) or not all(isinstance(item, str) and item for item in wait_for):
        return None
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not 1 <= timeout <= 60:
        return None
    return body["url"], wait_for, float(timeout)


def make_server(host: str, port: int, token: str, opener=open_chrome) -> ThreadingHTTPServer:
    busy = threading.Lock()
    expected = f"Bearer {token}".encode()

    class Handler(BaseHTTPRequestHandler):
        timeout = 10  # a silent client must not hold a thread

        def _reply(self, status: int, data: dict) -> None:
            raw = json.dumps(data, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            if self.path == "/health":
                self._reply(200, {"status": "ok"})
            else:
                self._reply(404, {"error": "not found"})

        def do_POST(self) -> None:
            try:
                length = int(self.headers.get("Content-Length", ""))
            except ValueError:
                length = -1
            if not 0 <= length <= MAX_BODY:
                self.close_connection = True
                return self._reply(400, {"error": "bad request"})
            raw = self.rfile.read(length)
            if not hmac.compare_digest(self.headers.get("Authorization", "").encode("latin-1", "replace"), expected):
                return self._reply(401, {"error": "token missing or wrong"})
            if self.path != "/read":
                return self._reply(404, {"error": "not found"})
            wanted = _parse(raw)
            if wanted is None:
                return self._reply(400, {"error": "bad request"})
            if not busy.acquire(blocking=False):
                return self._reply(409, {"error": "busy"})
            try:
                answer = read_page(opener, *wanted)
            finally:
                busy.release()
            self._reply(200, answer)

        def log_message(self, *args) -> None:  # read_page logs what matters
            pass

    return ThreadingHTTPServer((host, port), Handler)


def checked_token(raw: str) -> str:
    token = raw.strip()
    if len(token) < 20:
        raise SystemExit("The token must have at least 20 characters. See README.md.")
    return token


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    path = Path(os.getenv("PAGE_READER_TOKEN_FILE", "") or Path(__file__).with_name("token"))
    if not path.is_file():
        raise SystemExit(f"No token file at {path}. See README.md.")
    host = os.getenv("PAGE_READER_HOST", "") or "127.0.0.1"
    port = int(os.getenv("PAGE_READER_PORT", "") or 8765)
    server = make_server(host, port, checked_token(path.read_text()))
    logger.info("Listening on %s:%s", host, port)
    server.serve_forever()


if __name__ == "__main__":
    main()
