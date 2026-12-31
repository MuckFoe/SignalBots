"""Calendar probe (spec 011 notes, 2026-12-31): one page load of p5063037 in ordinary Chrome.

Opens the date picker, saves its HTML and a screenshot, picks 18-25 Oct 2027 and presses Senden
(price box saved), then pages forward through the months saving each. Every data request during
the session is logged with its status, so we see which clicks ask the site for data.
Results: ~/page-reader-probe/<start>/
"""
import json, re, sys, time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path.home() / "page-reader"))
import reader  # noqa: E402

URL = "https://www.fewo-direkt.de/ferienwohnung-ferienhaus/p5063037?chkin=2027-10-17&chkout=2027-10-31&adults=10"
OUT = Path.home() / "page-reader-probe" / datetime.now().strftime("%Y-%m-%d-%H%M%S")
OUT.mkdir(parents=True)
LOG = (OUT / "probe.log").open("a", buffering=1)
requests_seen = []
step = {"name": "load"}


def log(msg):
    LOG.write(f"{datetime.now().isoformat(timespec='seconds')}  {msg}\n")


def on_response(resp):
    rt = resp.request.resource_type
    if rt in ("xhr", "fetch", "document"):
        requests_seen.append({"step": step["name"], "type": rt, "method": resp.request.method, "status": resp.status,
                              "url": resp.url[:200], "op": reader.operation_name(resp.request.post_data)})


def save(page, name):
    try:
        page.screenshot(path=str(OUT / f"{name}.png"), full_page=False)
    except Exception as exc:
        log(f"screenshot {name} failed: {exc}")


def dialog(page):
    for sel in ('[role="dialog"]', 'section[data-stid*="date"]', '.uitk-date-picker', '[data-stid*="calendar"]'):
        loc = page.locator(sel)
        if loc.count():
            return loc.first, sel
    return None, None


def dump_dialog(page, name):
    d, sel = dialog(page)
    if d is None:
        log(f"{name}: no dialog found")
        (OUT / f"{name}-body.html").write_text(page.content())
        return None
    html = d.inner_html()
    (OUT / f"{name}.html").write_text(html)
    days = d.locator("button, td, [data-day], [aria-label]")
    rows = []
    for i in range(min(days.count(), 400)):
        el = days.nth(i)
        try:
            rows.append({"tag": el.evaluate("e => e.tagName"), "aria": el.get_attribute("aria-label"),
                         "class": el.get_attribute("class"), "disabled": el.get_attribute("disabled"),
                         "data": el.evaluate("e => Object.assign({}, e.dataset)"),
                         "text": el.inner_text(timeout=500)[:40]})
        except Exception:
            continue
    (OUT / f"{name}-elements.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1))
    log(f"{name}: dialog via {sel}, {len(html)} chars, {len(rows)} elements")
    return d


def click_first(page, selectors, what):
    for sel in selectors:
        try:
            loc = page.locator(sel)
            if loc.count():
                loc.first.click(timeout=3000)
                log(f"clicked {what} via {sel}")
                return True
        except Exception as exc:
            log(f"{what} via {sel}: {exc.__class__.__name__}")
    log(f"{what}: nothing to click")
    return False


def main():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=False)
        page = browser.new_context(locale="de-DE", viewport={"width": 1400, "height": 1000}).new_page()
        page.on("response", on_response)
        try:
            resp = page.goto(URL, wait_until="domcontentloaded", timeout=30000)
            log(f"load: HTTP {resp.status if resp else '?'}")
            for _ in range(50):
                body = page.inner_text("body", timeout=5000)
                if "Deine Daten sind verfügbar" in body or "kein Check-in" in body:
                    break
                page.wait_for_timeout(500)
            page.wait_for_timeout(1500)
            reader.decline_cookies(page)
            page.wait_for_timeout(1000)
            (OUT / "page.txt").write_text(page.inner_text("body"))
            save(page, "00-loaded")

            step["name"] = "open-picker"
            click_first(page, ['[data-stid*="date-selector-input1"]', 'button:has-text("Von")',
                               '[data-testid*="date"] button', 'text=Von'], "date field")
            page.wait_for_timeout(2000)
            save(page, "01-picker")
            d = dump_dialog(page, "01-picker")

            step["name"] = "pick-18-25-oct"
            if d is not None:
                for day in ("18", "25"):
                    ok = click_first(d, [f'[aria-label*="{day}. Okt"]', f'[aria-label*="{day}. Oktober"]',
                                         f'[aria-label*="{day} Okt"]', f'[aria-label*="Oct {day}"]',
                                         f'[aria-label^="{day}."]'], f"day {day} Oct")
                    page.wait_for_timeout(800)
                save(page, "02-picked")
                step["name"] = "senden"
                click_first(page, ['button:has-text("Senden")', 'button:has-text("Fertig")', 'button:has-text("Übernehmen")'], "Senden")
                page.wait_for_timeout(5000)
                save(page, "03-after-senden")
                body = page.inner_text("body")
                (OUT / "after-senden.txt").write_text(body)
                for pat in (r"Rabatt[^\n]*", r"\d[\d.]* € *\n*für[^\n]*Nächte", r"Der aktuelle Preis beträgt[^\n]*",
                            r"\d[\d.]* €[^\n]*pro Nacht", r"Deine Daten sind verfügbar", r"kein Check-in möglich[^\n]*"):
                    for m in re.findall(pat, body)[:3]:
                        log(f"after Senden: {m!r}")
                log(f"url after Senden: {page.url}")

            step["name"] = "reopen-picker"
            click_first(page, ['[data-stid*="date-selector-input1"]', 'button:has-text("Von")', 'text=Von'], "date field")
            page.wait_for_timeout(2000)
            for n in range(1, 13):
                step["name"] = f"next-month-{n}"
                d, _ = dialog(page)
                if d is None or not click_first(d, ['button[aria-label*="Nächste"]', 'button[aria-label*="nächste"]',
                                                     'button[aria-label*="Next"]', 'button[data-stid*="next"]'], f"next month {n}"):
                    break
                page.wait_for_timeout(1500)
                dump_dialog(page, f"10-month-{n:02d}")
                save(page, f"10-month-{n:02d}")
        except Exception as exc:
            log(f"stopped: {exc!r}")
            save(page, "99-error")
        finally:
            (OUT / "requests.json").write_text(json.dumps(requests_seen, ensure_ascii=False, indent=1))
            refused = [r for r in requests_seen if r["status"] in (403, 429)]
            log(f"requests: {len(requests_seen)}, refused: {len(refused)}")
            by_step = {}
            for r in requests_seen:
                by_step.setdefault(r["step"], []).append(f'{r["status"]} {r["op"] or r["url"][:60]}')
            for k, v in by_step.items():
                log(f"  {k}: {len(v)} requests: {v[:6]}")
            browser.close()
            log("done")


if __name__ == "__main__":
    main()
