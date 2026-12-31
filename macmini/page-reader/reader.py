"""Page reader: opens one fewo-direkt page in a visible Chrome and returns its text (specs 011, 015).

Runs on the Mac mini in the logged-in desktop session. The rental bot asks for a page and works
out what the text means; nothing is interpreted here. Chrome is used as it is: its own user agent,
no disguise. If the site refuses, the answer is "refused" and nothing is tried again.

The bot names the browser (spec 015): "ordinary" (default) drives Chrome through Playwright,
"last_resort" through Patchright. Both open the installed Chrome the same way and run the same page
logic; only the opener differs. No proxy, no account, no CAPTCHA solving.

    POST /read     {"url": ..., "wait_for": [texts], "timeout": seconds, "browser": "ordinary" | "last_resort",
                    "calendar_months": 0-24, "calendar_from": "YYYY-MM" (optional)}
                   Authorization: Bearer <token>
                   -> {"outcome": "ok" | "refused" | "error", "refused_requests", "text", "seconds"}
                      plus "calendar": [{"date", "state", "selectable", "price"}] or null when
                      calendar_months > 0. Then, after the load, the reader opens the date picker and
                      pages back to calendar_from if needed, then forward through the months
                      (spec 011 calendar mode); it presses nothing
                      else. Paging sends the site no data request; the calendar came with the load.
                   -> 429 {"error": "cap", "next_at": "<ISO>"} when the load would break a cap; nothing opens
    GET  /health   -> {"status": "ok"}

Caps (spec 015 FR7, FR8), a second guard behind the bot's own: per site (host of the URL), one
ordinary load per hour; at most 6 last-resort loads per Berlin day, 2 hours apart. Every load is
written to the ledger ~/page-reader/loads.json before it starts, so the caps hold across restarts.

Settings: PAGE_READER_TOKEN_FILE (default: "token" beside this file), PAGE_READER_HOST (default
127.0.0.1), PAGE_READER_PORT (default 8765).
"""

from __future__ import annotations

import hmac
import json
import logging
import os
import re
import tempfile
import threading
import time
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from html.parser import HTMLParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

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


# The date picker (spec 011 calendar mode). Opening it and paging its months sends the site no data
# request (probe 2026-12-31): the whole calendar comes with the page load. "Senden" is never pressed:
# it sends ~10 data requests and was refused.
PICKER_OPEN = '[data-stid*="date-selector-input1"]'
PICKER = '[role="dialog"]'
PICKER_NEXT = 'button[data-stid="uitk-calendar-navigation-controls-next-button"]'
PICKER_PREVIOUS = 'button[data-stid="uitk-calendar-navigation-controls-previous-button"]'
CALENDAR_MAX_MONTHS = 24
PICKER_WAIT_SECONDS = 20
PICKER_TRIES = 4
DEBUG_DIR = Path.home() / "page-reader" / "debug"
DEBUG_KEEP = 10
CALENDAR_STEP_SECONDS = 1.5  # a pause like a person's between month clicks

MONTHS_DE = {name: number for number, name in enumerate(
    ("Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober",
     "November", "Dezember"), start=1)}
DAY_LABEL = re.compile(r"(\d{1,2})\. (\w+) (\d{4})")
PRICE = re.compile(r"(\d{1,3}(?:\.\d{3})*) ?€")  # a text of its own: "1.065 €"
STATES = ("available", "unavailable", "am-unavailable", "pm-unavailable")


class _DayParser(HTMLParser):
    """Collects one dict per calendar day: the day's label, state, whether it can be picked, its text."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.days: list[dict] = []
        self._day: dict | None = None
        self._depth = 0  # open tags inside the current <td class="uitk-day">

    def handle_starttag(self, tag, attrs) -> None:
        attrs = dict(attrs)
        classes = (attrs.get("class") or "").split()
        if self._day is None:
            if tag == "td" and "uitk-day" in classes and attrs.get("aria-hidden") != "true":
                self._day, self._depth = {"label": "", "state": "", "selectable": False, "texts": []}, 1
            return
        self._depth += 1
        if "uitk-day-button" in classes:
            self._day["selectable"] = attrs.get("aria-disabled") == "false" and "uitk-day-selectable" in classes
        if "uitk-day-aria-label" in classes:
            self._day["label"] = attrs.get("aria-label") or ""
        for name in classes:
            if name.startswith("uitk-background-"):
                self._day["state"] = name.removeprefix("uitk-background-")

    def handle_endtag(self, tag) -> None:
        if self._day is None:
            return
        self._depth -= 1
        if self._depth == 0:
            self.days.append(self._day)
            self._day = None

    def handle_data(self, data) -> None:
        if self._day is not None:
            self._day["texts"].append(data)


def calendar_days(html: str) -> list[dict]:
    """The days in one view of the date picker: [{"date", "state", "selectable", "price"}].

    state is the site's own word: available, unavailable, am-unavailable or pm-unavailable. price is
    the average a night in whole euros, shown only on days an arrival is possible, else None. Days
    whose label or state can't be read are left out, so a changed page gives fewer days, never wrong ones.
    """
    parser = _DayParser()
    parser.feed(html)
    days = []
    for day in parser.days:
        match = DAY_LABEL.search(day["label"])
        if not match or match.group(2) not in MONTHS_DE or day["state"] not in STATES:
            continue
        try:
            when = date(int(match.group(3)), MONTHS_DE[match.group(2)], int(match.group(1)))
        except ValueError:
            continue
        prices = [PRICE.fullmatch(text.replace("\xa0", " ").strip()) for text in day["texts"]]
        price = next((match for match in prices if match), None)
        days.append({"date": when.isoformat(), "state": day["state"], "selectable": day["selectable"],
                     "price": int(price.group(1).replace(".", "")) if price else None})
    return days


def merge_calendar(views: list[list[dict]]) -> list[dict]:
    """One entry per date, in date order. A day seen in two views keeps its first reading."""
    merged: dict[str, dict] = {}
    for view in views:
        for day in view:
            merged.setdefault(day["date"], day)
    return [merged[key] for key in sorted(merged)]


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

    def open_picker(self) -> bool:
        """Clicks the date field. A slow machine (the bots VM: 2 CPUs, a virtual screen) draws the
        page later than the Mac mini did, so the field gets PICKER_WAIT_SECONDS to appear."""
        field = self._page.locator(PICKER_OPEN).first
        try:
            field.wait_for(state="visible", timeout=PICKER_WAIT_SECONDS * 1000)
            field.scroll_into_view_if_needed(timeout=5000)
            # On the VM the cookie banner comes late and covers the field (live load 2026-12-31 17:24):
            # decline it before each try, then click again.
            for attempt in range(PICKER_TRIES):
                decline_cookies(self._page)
                try:
                    field.click(timeout=5000)
                    break
                except Exception:
                    if attempt == PICKER_TRIES - 1:
                        raise
                    self._page.wait_for_timeout(2000)
            self._page.locator(PICKER).first.wait_for(state="visible", timeout=10000)
            return True
        except Exception as exc:
            logger.warning("Date picker did not open: %s %s", exc.__class__.__name__, str(exc).splitlines()[0][:200])
            self._keep_for_debugging("picker")
            return False

    def _keep_for_debugging(self, what: str) -> None:
        """A screenshot and the page's HTML, so a page that changed can be looked at without a new load."""
        try:
            folder = DEBUG_DIR / datetime.now(BERLIN).strftime("%Y-%m-%d-%H%M%S")
            folder.mkdir(parents=True, exist_ok=True)
            self._page.screenshot(path=str(folder / f"{what}.png"))
            (folder / f"{what}.html").write_text(self._page.content())
            for old in sorted(DEBUG_DIR.iterdir())[:-DEBUG_KEEP]:
                for file in old.iterdir():
                    file.unlink()
                old.rmdir()
            logger.info("Kept %s for debugging in %s", what, folder)
        except Exception as exc:
            logger.info("Could not keep %s for debugging: %s", what, exc.__class__.__name__)

    def picker_html(self) -> str:
        return self._page.locator(PICKER).first.inner_html(timeout=5000)

    def next_month(self) -> bool:
        return self._page_month(PICKER_NEXT)

    def previous_month(self) -> bool:
        return self._page_month(PICKER_PREVIOUS)

    def _page_month(self, selector: str) -> bool:
        button = self._page.locator(PICKER).first.locator(selector).first
        try:
            if not button.is_enabled(timeout=2000):
                return False
            button.click(timeout=3000)
            return True
        except Exception as exc:
            logger.info("No more months that way: %s", exc.__class__.__name__)
            return False


@contextmanager
def _open(sync_playwright):
    with sync_playwright() as playwright:
        # The installed Chrome, visible, with its own user agent.
        browser = playwright.chromium.launch(channel="chrome", headless=False)
        try:
            yield ChromePage(browser.new_context(locale="de-DE").new_page())  # a new context is a fresh profile
        finally:
            browser.close()


@contextmanager
def open_chrome():
    """Tier 2, the ordinary browser."""
    from playwright.sync_api import sync_playwright

    with _open(sync_playwright) as page:
        yield page


@contextmanager
def open_patchright():
    """Tier 3, the last-resort browser (spec 015). Imported only when used."""
    from patchright.sync_api import sync_playwright

    with _open(sync_playwright) as page:
        yield page


BROWSERS = ("ordinary", "last_resort")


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
            if not declined:  # a fast page still gets its optional cookies declined (spec 011 Privacy)
                page.decline_cookies()
            page.wait(SETTLE_SECONDS)
            return ("refused" if page.refused else "ok"), page.text()
        if waited >= timeout:
            return "ok", text
        if not declined and waited >= 2:  # the banner needs a moment to appear
            page.decline_cookies()
            declined = True
        page.wait(STEP_SECONDS)
        waited += STEP_SECONDS


def _first_month(view: list[dict]) -> str | None:
    return min((day["date"][:7] for day in view), default=None)


def read_calendar(page, months: int, start: str | None = None) -> list[dict] | None:
    """Opens the date picker, pages back to month `start` ("YYYY-MM") if the picker opened later,
    then forward until `months` months from there are seen or there is no next month. Returns the
    days from `start` on. None if the picker can't be opened or shows no days. Nothing else is
    clicked; paging sends the site no data request (the calendar came with the load)."""
    page.decline_cookies()  # the banner covers the date field (live load 2026-12-31 11:20)
    page.wait(SETTLE_SECONDS)
    if not page.open_picker():
        return None
    views = [calendar_days(page.picker_html())]
    back = 0
    while start and (_first_month(views[-1]) or "") > start and back < CALENDAR_MAX_MONTHS and not page.refused:
        if not page.previous_month():
            break
        back += 1
        page.wait(CALENDAR_STEP_SECONDS)
        views.append(calendar_days(page.picker_html()))

    def seen() -> int:
        return len({day["date"][:7] for view in views for day in view if not start or day["date"][:7] >= start})

    while seen() < months and not page.refused:
        if not page.next_month():
            break
        page.wait(CALENDAR_STEP_SECONDS)
        views.append(calendar_days(page.picker_html()))
    days = [day for day in merge_calendar(views) if not start or day["date"][:7] >= start]
    wanted = sorted({day["date"][:7] for day in days})[:months]  # a view shows two months: no more than asked
    days = [day for day in days if day["date"][:7] in wanted]
    return days or None


def read_page(opener, url: str, wait_for: list[str], timeout: float, calendar_months: int = 0,
              calendar_from: str | None = None) -> dict:
    """calendar_months > 0 also reads the date picker after a clear load (spec 011 calendar mode)."""
    started = time.monotonic()
    refused = 0
    calendar = None
    try:
        with opener() as page:
            try:
                outcome, text = _load(page, url, wait_for, timeout)
                if outcome == "ok" and calendar_months:
                    calendar = read_calendar(page, calendar_months, calendar_from)
                    if page.refused:
                        outcome, calendar = "refused", None
            finally:
                refused = page.refused
    except Exception as exc:
        logger.warning("Load failed: %s", exc)
        outcome, text, calendar = "error", "", None
    seconds = round(time.monotonic() - started, 1)
    logger.info("%s: %s, %d refused requests, %d chars, %s days, %s s", url, outcome, refused, len(text),
                len(calendar) if calendar else 0, seconds)
    answer = {"outcome": outcome, "refused_requests": refused, "text": text, "seconds": seconds}
    if calendar_months:
        answer["calendar"] = calendar
    return answer


BERLIN = ZoneInfo("Europe/Berlin")
LEDGER_PATH = Path.home() / "page-reader" / "loads.json"
KEEP = timedelta(days=2)
ORDINARY_GAP = timedelta(hours=1)        # FR7
LAST_RESORT_GAP = timedelta(hours=2)     # FR8
LAST_RESORT_PER_DAY = 6                  # FR8


class LedgerError(Exception):
    """The ledger can't be read or written. Then nothing is opened: the caps are hard limits."""


def read_ledger(path: Path) -> dict:
    """site -> list of {"at": ISO, "browser"}. A missing file is an empty ledger."""
    try:
        data = json.loads(path.read_text())
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        raise LedgerError(f"ledger {path} unreadable: {exc}") from exc
    try:
        return {site: [{"at": datetime.fromisoformat(e["at"]), "browser": e["browser"]} for e in entries]
                for site, entries in data.items()}
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise LedgerError(f"ledger {path} malformed: {exc}") from exc


def write_ledger(path: Path, ledger: dict) -> None:
    """Temp file beside it, then rename: a crash leaves the old ledger or the new one, never half."""
    data = {site: [{"at": e["at"].isoformat(), "browser": e["browser"]} for e in entries]
            for site, entries in ledger.items() if entries}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temp = tempfile.mkstemp(dir=path.parent, prefix=".loads-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w") as file:
                json.dump(data, file, indent=1)
                file.flush()
                os.fsync(file.fileno())
            os.replace(temp, path)
        except BaseException:
            os.unlink(temp)
            raise
    except OSError as exc:
        raise LedgerError(f"ledger {path} not written: {exc}") from exc


def cap_next_at(entries: list[dict], browser: str, now: datetime) -> datetime | None:
    """None if a load with this browser may start now, else the earliest time it may (FR7, FR8)."""
    times = [e["at"] for e in entries if e["browser"] == browser]
    if not times:
        return None
    last = max(times)
    if browser == "ordinary":
        allowed = last + ORDINARY_GAP
        return allowed if now < allowed else None
    allowed = last + LAST_RESORT_GAP
    today = now.astimezone(BERLIN).date()
    if sum(t.astimezone(BERLIN).date() == today for t in times) >= LAST_RESORT_PER_DAY:
        tomorrow = datetime.combine(today + timedelta(days=1), datetime.min.time(), BERLIN)
        allowed = max(allowed, tomorrow)
    return allowed if now < allowed else None


def claim_load(path: Path, site: str, browser: str, now: datetime) -> datetime | None:
    """Writes the load to the ledger and returns None, or returns next_at and writes nothing."""
    ledger = read_ledger(path)
    ledger = {s: [e for e in entries if e["at"] > now - KEEP] for s, entries in ledger.items()}
    next_at = cap_next_at(ledger.get(site, []), browser, now)
    if next_at is None:
        ledger.setdefault(site, []).append({"at": now, "browser": browser})
        write_ledger(path, ledger)
    return next_at


MONTH = re.compile(r"20\d\d-(0[1-9]|1[0-2])")


def _parse(raw: bytes) -> tuple[str, str, list[str], float, int, str | None] | None:
    """(browser, url, wait_for, timeout, calendar_months, calendar_from), or None for a bad request."""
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
    browser = body.get("browser", "ordinary")
    if not isinstance(browser, str) or browser not in BROWSERS:
        return None
    months = body.get("calendar_months", 0)
    if isinstance(months, bool) or not isinstance(months, int) or not 0 <= months <= CALENDAR_MAX_MONTHS:
        return None
    start = body.get("calendar_from")
    if start is not None and not (isinstance(start, str) and MONTH.fullmatch(start)):
        return None
    return browser, body["url"], wait_for, float(timeout), months, start


def make_server(host: str, port: int, token: str, opener=open_chrome,
                last_resort_opener=open_patchright, ledger_path: Path = LEDGER_PATH,
                clock=lambda: datetime.now(BERLIN)) -> ThreadingHTTPServer:
    openers = {"ordinary": opener, "last_resort": last_resort_opener}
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
            browser, *wanted = wanted
            if not busy.acquire(blocking=False):
                return self._reply(409, {"error": "busy"})
            try:
                url = wanted[0]
                site = urlsplit(url).hostname
                now = clock().astimezone(BERLIN)
                try:
                    next_at = claim_load(Path(ledger_path), site, browser, now)
                except LedgerError as exc:
                    logger.error("%s; nothing opened", exc)
                    return self._reply(503, {"error": "ledger"})
                if next_at is not None:
                    # The bot keeps the same caps, so this should not happen: if it does, it is a bug.
                    logger.warning("Cap: %s load on %s refused, next at %s", browser, site, next_at.isoformat())
                    return self._reply(429, {"error": "cap", "next_at": next_at.isoformat()})
                answer = read_page(openers[browser], *wanted)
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
