"""User tests for the rental bot: whole chats, sent the way the router sends them.

Each scenario in scenarios/*.chat is a chat: messages from people, what the bot
must answer, changes on the rental sites, and the scheduled check that syncs
every listing and tells the chats what changed. Messages go through the real
HTTP endpoint (`POST /internal/handle`) and the real scheduled poll of app.py,
on a fresh database per scenario. The web is fake (see fakeweb.py).

    ../.venv/bin/python user_tests/run.py              # all offline scenarios
    ../.venv/bin/python user_tests/run.py 03 trips     # scenarios whose file name contains 03 or trips
    ../.venv/bin/python user_tests/run.py -v           # print every chat, not only failing ones
    ../.venv/bin/python user_tests/run.py --llm        # also free-text scenarios, against the Mac mini LLM

Scenario lines (see README.md for the full list):

    anna: add https://www.casamundo.de/rental/950127ede8c77b30
      ~ Familienorientiertes Chalet       the reply contains this
      !~ Suggestion                       the reply does not contain this
      = ✅ Rental added: X.               the reply is exactly this
      silent                              no reply
    @site casamundo price 399             the site changes
    @scheduled-check                      the 08:00 / 20:00 check runs
      push ~ 📢                           a message was pushed to the chat
    @clock 2027-01-04 10:00               Berlin time for the next steps (default 2027-01-04 10:00)
    @background-read                      the fewo-direkt page reader takes its next stay (spec 015)
      push ~ Erste Prüfung                what that read pushed
"""
from __future__ import annotations

import argparse
import glob
import os
import re
from datetime import datetime, timezone
import sys
import tempfile
import time
from dataclasses import dataclass, field

HERE = os.path.dirname(os.path.abspath(__file__))
BOT_DIR = os.path.dirname(HERE)
sys.path.insert(0, BOT_DIR)
sys.path.insert(0, HERE)

GROUP_PREFIX = "group:"
DEFAULT_LLM_URL = "http://192.168.178.109:11434/v1"
DEFAULT_LLM_MODEL = "qwen3.8-35b-a3b-distill-abliterated:apex"


@dataclass
class Step:
    line_no: int
    kind: str  # say | expect | site | check | chat | setup | db
    who: str = ""
    text: str = ""
    op: str = ""
    target: str = "bot"  # bot | push
    known: str = ""  # set by @known: a failure here is a known issue, not a test failure


@dataclass
class Scenario:
    path: str
    title: str
    steps: list[Step]
    needs_llm: bool = False

    @property
    def name(self) -> str:
        return os.path.splitext(os.path.basename(self.path))[0]


@dataclass
class Result:
    scenario: Scenario
    transcript: list[str] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)
    known: list[str] = field(default_factory=list)
    now_passing: list[str] = field(default_factory=list)
    skipped: str = ""
    seconds: float = 0.0


_SAY = re.compile(r"^(?P<who>[a-zäöü][\w-]*):\s?(?P<text>.*)$")
_EXPECT = re.compile(r"^(?:(?P<target>push)\s+)?(?P<op>!~|~|=)\s?(?P<text>.*)$")


def parse(path: str) -> Scenario:
    title, steps, needs_llm, known = os.path.basename(path), [], False, ""
    with open(path, encoding="utf-8") as fh:
        for no, raw in enumerate(fh, start=1):
            line = raw.rstrip("\n")
            stripped = line.strip()
            if not stripped:
                continue
            if stripped.startswith("#"):
                if stripped.lower().startswith("# title:"):
                    title = stripped.split(":", 1)[1].strip()
                continue
            if stripped == "@needs llm":
                needs_llm = True
                continue
            if stripped.startswith("@known"):
                known = stripped[len("@known"):].strip() or "known issue"
                continue
            if stripped.startswith("@"):
                known = ""
                word, _, rest = stripped[1:].partition(" ")
                kinds = {"site": "site", "scheduled-check": "check", "chat": "chat", "setup": "setup", "db": "db",
                         "clock": "clock", "background-read": "background"}
                if word not in kinds:
                    raise SyntaxError(f"{path}:{no}: unknown directive @{word}")
                steps.append(Step(no, kinds[word], text=rest.strip()))
                continue
            if line[:1] in (" ", "\t"):
                if stripped in ("silent", "push none"):
                    steps.append(Step(no, "expect", op="silent", target="push" if stripped.startswith("push") else "bot",
                                      known=known))
                    continue
                m = _EXPECT.match(stripped)
                if not m:
                    raise SyntaxError(f"{path}:{no}: expected ~, !~, =, silent or push …: {stripped}")
                steps.append(Step(no, "expect", op=m["op"], text=m["text"].strip(), target=m["target"] or "bot",
                                  known=known))
                continue
            m = _SAY.match(line)
            if not m:
                raise SyntaxError(f"{path}:{no}: expected 'name: message', an @directive or an indented expectation")
            known = ""
            steps.append(Step(no, "say", who=m["who"], text=m["text"]))
    return Scenario(path, title, steps, needs_llm)


class Harness:
    """The bot process: app.py imported once, given a fresh database per scenario."""

    def __init__(self, use_llm: bool):
        os.environ.update(
            SIGNAL_BOT_NUMBER="+49000000000",
            BOT_REGISTRY="",
            BOT_INSTANCE_ID="default",
            RENTAL_BROWSER_ENABLED="false",
            RENTAL_LLM_ENABLED="true" if use_llm else "false",
            PAGE_READER_URL="http://page-reader.test:8765",  # served by fakeweb.page_reader
            PAGE_READER_TOKEN="user-test",
            DATABASE_PATH=os.path.join(tempfile.mkdtemp(prefix="rental-user-test-"), "boot.db"),
        )
        passthrough: tuple[str, ...] = ()
        if use_llm:
            os.environ.setdefault("LLM_BASE_URL", DEFAULT_LLM_URL)
            os.environ.setdefault("LLM_MODEL", DEFAULT_LLM_MODEL)
            os.environ.setdefault("RENTAL_LLM_TIMEOUT_SECONDS", "120")
            from urllib.parse import urlparse
            passthrough = (urlparse(os.environ["LLM_BASE_URL"]).hostname or "",)
        import dotenv  # the real .env belongs to the live stack, never to a test

        dotenv.load_dotenv = lambda *a, **k: False
        import fakeweb

        self.web = fakeweb.FakeWeb(passthrough_hosts=passthrough)
        fakeweb.install(self.web)
        import app as bot_app

        self.app = bot_app
        self.client = bot_app.app.test_client()
        self.pushes: list[tuple[str, str]] = []
        bot_app._notify_scope = lambda scope_id, message: self.pushes.append((scope_id, message))

    def fresh(self) -> None:
        from poller import Poller, load_custom_hosts
        from scrapers import ScraperRegistry
        from storage import Storage

        db = os.path.join(tempfile.mkdtemp(prefix="rental-user-test-"), "rentals.db")
        self.app.storage = Storage(db)
        self.app.registry = ScraperRegistry()
        load_custom_hosts(self.app.storage, self.app.registry)
        self.app.poller = Poller(self.app.storage, self.app.registry)
        self.pushes.clear()
        self.web.reset()
        self.set_clock("2027-01-04 10:00")

    def set_clock(self, text: str) -> None:
        import browser_sites
        from page_tiers import BERLIN

        moment = datetime.strptime(text.strip(), "%Y-%m-%d %H:%M").replace(tzinfo=BERLIN).astimezone(timezone.utc)
        browser_sites.now = lambda: moment

    def background_read(self) -> list[tuple[str, str]]:
        import browser_sites

        before = len(self.pushes)
        browser_sites.tick(self.app.storage, self.app.poller, browser_sites.now(), self.app._report)
        return self.pushes[before:]

    def say(self, scope_id: str, sender: str, text: str) -> str:
        group_id = scope_id[len(GROUP_PREFIX):] if scope_id.startswith(GROUP_PREFIX) else None
        body = {"scope_id": scope_id, "sender": sender, "message": text, "group_id": group_id}
        response = self.client.post("/internal/handle", json=body)
        data = response.get_json() or {}
        reply = data.get("reply", "")
        if isinstance(reply, list):
            reply = "\n\n".join(r for r in reply if r)
        if data.get("attachments"):
            reply += f"\n[{len(data['attachments'])} chart attachment(s)]"
        return reply or ""

    def scheduled_check(self) -> list[tuple[str, str]]:
        before = len(self.pushes)
        self.app._run_poll(pass_scheduled=False)
        return self.pushes[before:]


def _phone(name: str, people: dict[str, str]) -> str:
    if name not in people:
        people[name] = f"+4917000000{len(people) + 1:02d}"
    return people[name]


def _indent(text: str, prefix: str) -> str:
    lines = text.splitlines() or [""]
    return "\n".join(prefix + line for line in lines)


def run(h: Harness, sc: Scenario) -> Result:
    res = Result(sc)
    h.fresh()
    people: dict[str, str] = {}
    scope_id = ""
    last_reply: str | None = None
    last_push: list[tuple[str, str]] | None = None
    started = time.time()

    def fail(step: Step, why: str) -> None:
        if step.known:
            res.known.append(f"line {step.line_no}: {step.known} ({why})")
            res.transcript.append(f"    ⚠️  known issue: {step.known} ({why})")
            return
        res.failures.append(f"line {step.line_no}: {why}")
        res.transcript.append(f"    ❌ {why}")

    def check(step: Step, ok: bool, why: str) -> None:
        if not ok:
            fail(step, why)
        elif step.known:
            res.now_passing.append(f"line {step.line_no}: {step.known}")

    for step in sc.steps:
        if step.kind == "chat":
            parts = step.text.split()
            if not parts or parts[0] not in ("dm", "group"):
                raise SyntaxError(f"{sc.path}:{step.line_no}: @chat dm <person> | @chat group <id>")
            if parts[0] == "group":
                scope_id = GROUP_PREFIX + (parts[1] if len(parts) > 1 else "family")
            else:
                scope_id = "dm:" + _phone(parts[1] if len(parts) > 1 else "anna", people)
            res.transcript.append(f"--- chat {scope_id}")
            continue
        if step.kind == "setup":
            # A group that already chose its language: send the setup answer and drop the replies.
            who, _, lang = step.text.partition(" ")
            scope_id = scope_id or GROUP_PREFIX + "family"
            word = {"de": "deutsch", "en": "english"}[lang.strip() or "en"]
            h.say(scope_id, _phone(who, people), word)
            res.transcript.append(f"--- {who} set the chat up ({word})")
            continue
        if step.kind == "say":
            if not scope_id:
                scope_id = "dm:" + _phone(step.who, people)
            last_reply = h.say(scope_id, _phone(step.who, people), step.text)
            res.transcript.append(f"{step.who}: {step.text}")
            res.transcript.append(_indent(last_reply, "    bot│ ") if last_reply else "    bot│ (silent)")
            continue
        if step.kind == "site":
            site, _, rest = step.text.partition(" ")
            what, _, value = rest.partition(" ")
            h.web.change(site, what, value.strip() or None)
            res.transcript.append(f"--- 🌐 {site}: {what} {value}".rstrip())
            continue
        if step.kind == "clock":
            h.set_clock(step.text)
            res.transcript.append(f"--- 🕰️ {step.text} (Berlin)")
            continue
        if step.kind in ("check", "background"):
            last_push = h.scheduled_check() if step.kind == "check" else h.background_read()
            res.transcript.append("--- ⏰ scheduled check" if step.kind == "check" else "--- 🖥️ background read")
            for target, msg in last_push:
                res.transcript.append(_indent(msg, f"    push→{target}│ "))
            if not last_push:
                res.transcript.append("    (nothing pushed)")
            continue
        if step.kind == "db":
            what, _, value = step.text.partition(" ")
            if what != "listings":
                raise SyntaxError(f"{sc.path}:{step.line_no}: @db listings <n>")
            n = len(h.app.storage.list_listings(scope_id))
            if str(n) != value.strip():
                fail(step, f"expected {value.strip()} listing(s) in the chat, found {n}")
            continue
        # expectations
        if step.target == "push":
            if last_push is None:
                fail(step, "push expectation before any @scheduled-check or @background-read")
                continue
            mine = [m for t, m in last_push if t == scope_id] if scope_id else [m for _, m in last_push]
            actual = "\n\n".join(mine)
        else:
            if last_reply is None:
                fail(step, "expectation before any message")
                continue
            actual = last_reply
        label = "push" if step.target == "push" else "reply"
        if step.op == "silent":
            check(step, not actual.strip(), f"expected no {label}, got: {actual[:120]!r}")
        elif step.op == "~":
            check(step, step.text in actual, f"{label} should contain {step.text!r}")
        elif step.op == "!~":
            check(step, step.text not in actual, f"{label} should not contain {step.text!r}")
        elif step.op == "=":
            check(step, actual.strip() == step.text, f"{label} should be exactly {step.text!r}")
    if h.web.blocked:
        res.transcript.append("--- requests the fake web refused: " + ", ".join(sorted(set(h.web.blocked))))
    res.seconds = time.time() - started
    return res


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("filters", nargs="*", help="run only scenarios whose file name contains one of these")
    ap.add_argument("-v", "--verbose", action="store_true", help="print every chat, not only failing ones")
    ap.add_argument("--llm", action="store_true", help="also run free-text scenarios against the local LLM")
    ap.add_argument("--out", help="write every chat transcript to this file")
    args = ap.parse_args()

    paths = sorted(glob.glob(os.path.join(HERE, "scenarios", "*.chat")))
    if args.filters:
        paths = [p for p in paths if any(f in os.path.basename(p) for f in args.filters)]
    scenarios = [parse(p) for p in paths]
    h = Harness(use_llm=args.llm)
    results = []
    for sc in scenarios:
        if sc.needs_llm and not args.llm:
            results.append(Result(sc, skipped="needs --llm"))
            continue
        results.append(run(h, sc))

    out_lines = []
    for r in results:
        if r.skipped:
            print(f"SKIP  {r.scenario.name}  ({r.skipped})")
            continue
        status = "FAIL" if r.failures else "ok  "
        if not r.failures and r.known:
            status = "ok* "
        print(f"{status}  {r.scenario.name}  – {r.scenario.title}  ({r.seconds:.1f}s)")
        block = [f"===== {r.scenario.name}: {r.scenario.title}", *r.transcript, ""]
        out_lines += block
        if r.failures or args.verbose:
            print("\n".join(block))
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write("\n".join(out_lines))
    ran = [r for r in results if not r.skipped]
    failed = [r for r in ran if r.failures]
    print(f"\n{len(ran) - len(failed)}/{len(ran)} scenarios passed, {len(results) - len(ran)} skipped")
    for r in failed:
        for f in r.failures:
            print(f"  {r.scenario.name} {f}")
    known = [(r.scenario.name, k) for r in ran for k in r.known]
    if known:
        print(f"\nKnown issues (ok*, not counted as failures): {len(known)}")
        for name, k in known:
            print(f"  {name} {k}")
    passing = [(r.scenario.name, k) for r in ran for k in r.now_passing]
    if passing:
        print("\nMarked @known but passing now — remove the @known line:")
        for name, k in passing:
            print(f"  {name} {k}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
