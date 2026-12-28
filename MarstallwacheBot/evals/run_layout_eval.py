"""Live layout eval: does the local AI read each plan layout right? (FR1, go-live check)

    python evals/run_layout_eval.py --base-url http://<macmini-ip>:11434/v1 --model qwen3.6:35b --reasoning low
    python evals/run_layout_eval.py --sheet-id <id> --token-file <token.json>   # the real sheet

For each fixture in fixtures/ the script sends the sheet to the model
(layout.detect), checks the answer (layout.validate), parses the plan with it
(plan_parse.parse) and compares shifts and unreadable rows with the expected
ones. A fixture passes when the map is valid and both are equal; differences in
the layout map itself (e.g. year null when every date carries a year) are only
printed as "note:" lines. One PASS/FAIL line per fixture; exit code 1 if any fails.
With --sheet-id the real sheet is read instead; it has no expected answer, so
it passes when the map is valid and gives at least one shift (the shifts are
printed with --verbose to check by eye). The model runs with thinking on
(--reasoning, as the bot's layout client) and one correction round (layout.detect);
each line shows the time and how many LLM calls it took. Not run in CI (no test_ prefix).
Needs `requests` (and the Google libraries for --sheet-id).
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import sys
import time
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
BOT_DIR = os.path.dirname(HERE)
sys.path.insert(0, BOT_DIR)

import layout  # noqa: E402
import plan_parse  # noqa: E402
from llm import LlmClient  # noqa: E402


def _strip_nulls(value: object) -> object:
    """Unused fields may be absent or null: compare them as the same."""
    if isinstance(value, dict):
        return {k: _strip_nulls(v) for k, v in value.items() if v is not None}
    if isinstance(value, list):
        return [_strip_nulls(v) for v in value]
    return value


def _as_expected(shift: plan_parse.Shift) -> dict:
    return {
        "chore": shift.chore,
        "start": shift.start.isoformat(),
        "end": shift.end.isoformat(),
        "tab": shift.tab,
        "names": [list(pair) for pair in shift.names],
    }


def _layout_diff(got: dict, want: dict) -> list[str]:
    got, want = _strip_nulls(got), _strip_nulls(want)
    diffs = [f"{key}: want {want.get(key)!r} got {got.get(key)!r}"
             for key in ("year", "weekday_dates") if got.get(key) != want.get(key)]
    got_tabs = {t.get("tab"): t for t in got.get("tabs", [])}
    want_tabs = {t.get("tab"): t for t in want.get("tabs", [])}
    for tab in sorted(set(got_tabs) | set(want_tabs), key=str):
        if got_tabs.get(tab) != want_tabs.get(tab):
            diffs.append(f"tab {tab!r}: want {want_tabs.get(tab)!r} got {got_tabs.get(tab)!r}")
    return diffs


def check(name: str, values: dict, llm, tz: ZoneInfo, expected: dict | None,
          verbose: bool = False) -> tuple[bool, list[str]]:
    """Run one sheet through detect/validate/parse; (passed, report lines)."""
    started = time.monotonic()
    calls_before = getattr(llm, "calls", 0)
    found = layout.detect(values, llm)
    calls = getattr(llm, "calls", 0) - calls_before
    took = f"{time.monotonic() - started:.0f} s, {calls} call{'s' if calls != 1 else ''}"
    lines: list[str] = []
    if found is None:
        return False, [f"FAIL {name} ({took}): the model gave no usable layout map"]
    if verbose:
        lines.append("  layout: " + json.dumps(found, ensure_ascii=False))
    problems = layout.validate(found, values)
    if problems:
        return False, [f"FAIL {name} ({took}): layout map invalid"] + lines + [
            "  invalid: " + p for p in problems]
    result = plan_parse.parse(values, found, tz)
    shifts = [_as_expected(s) for s in result.shifts]
    unreadable = [(u.tab, u.row) for u in result.unreadable]
    if verbose:
        lines += ["  shift: " + json.dumps(s, ensure_ascii=False) for s in shifts]
        lines += [f"  unreadable: {u.tab} row {u.row}: {u.reason}" for u in result.unreadable]
    misses: list[str] = []
    notes: list[str] = []
    if expected is None:
        if not shifts:
            misses.append("no shifts read")
    else:
        notes += ["note: layout " + d for d in _layout_diff(found, expected["layout"])]
        want_shifts = expected["shifts"]
        if shifts != want_shifts:
            missing = [s for s in want_shifts if s not in shifts]
            extra = [s for s in shifts if s not in want_shifts]
            misses.append(f"shifts differ: {len(shifts)} read, {len(want_shifts)} expected, "
                          f"{len(missing)} missing, {len(extra)} extra")
            misses += ["  missing: " + json.dumps(s, ensure_ascii=False) for s in missing[:5]]
            misses += ["  extra:   " + json.dumps(s, ensure_ascii=False) for s in extra[:5]]
        want_unreadable = [(u["tab"], u["row"]) for u in expected.get("unreadable", [])]
        if unreadable != want_unreadable:
            misses.append(f"unreadable rows: want {want_unreadable} got {unreadable}")
    status = "FAIL" if misses else "PASS"
    head = f"{status} {name} ({took}): {len(shifts)} shifts, {len(unreadable)} unreadable"
    return not misses, [head] + ["  " + m for m in misses + notes] + lines


class CountingLlm(LlmClient):
    """LlmClient that counts its calls (to show correction rounds)."""

    calls = 0

    def complete_json(self, messages, schema, name):
        self.calls += 1
        return super().complete_json(messages, schema, name)


def load_fixtures(folder: str, only: str | None = None) -> list[tuple[str, dict]]:
    cases = []
    for path in sorted(glob.glob(os.path.join(folder, "*.json"))):
        name = os.path.splitext(os.path.basename(path))[0]
        if only and only.lower() not in name.lower():
            continue
        with open(path, encoding="utf-8") as handle:
            cases.append((name, json.load(handle)))
    return cases


def run(cases: list[tuple[str, dict]], llm, tz: ZoneInfo, verbose: bool = False) -> int:
    """Print one line per case; return the number of failures."""
    failures = 0
    for name, case in cases:
        expected = case if "layout" in case else None
        passed, lines = check(name, case["values"], llm, tz, expected, verbose)
        failures += not passed
        for line in lines:
            print(line, flush=True)
    print(f"\n{len(cases) - failures}/{len(cases)} passed", flush=True)
    return failures


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--base-url", default=os.getenv("LLM_BASE_URL", "http://localhost:11434/v1"))
    parser.add_argument("--model", default=os.getenv("LLM_MODEL", ""))
    parser.add_argument("--timeout", type=float,
                        default=float(os.getenv("FESTIVAL_LAYOUT_TIMEOUT_SECONDS", "900")),
                        help="seconds per LLM call (default FESTIVAL_LAYOUT_TIMEOUT_SECONDS or 900)")
    parser.add_argument("--reasoning", default=os.getenv("FESTIVAL_LAYOUT_REASONING", "low"),
                        help='thinking level: none, low, medium, high '
                             '(default FESTIVAL_LAYOUT_REASONING or "low")')
    parser.add_argument("--tz", default=os.getenv("FESTIVAL_TZ", "Europe/Berlin"))
    parser.add_argument("--fixtures", default=os.path.join(BOT_DIR, "fixtures"))
    parser.add_argument("--only", help="run only fixtures whose name contains this")
    parser.add_argument("--sheet-id", help="read this Google Sheet instead of the fixtures")
    parser.add_argument("--token-file", default=os.getenv("GOOGLE_TOKEN_FILE", ""),
                        help="Google token file from google_login.py (with --sheet-id)")
    parser.add_argument("--verbose", action="store_true", help="print layout maps and shifts")
    args = parser.parse_args(argv)
    if not args.model:
        parser.error("give --model (or set LLM_MODEL)")
    if args.sheet_id and not args.token_file:
        parser.error("--sheet-id needs --token-file (or GOOGLE_TOKEN_FILE)")

    if args.sheet_id:
        from sheets import GoogleSheetClient
        cases = [(f"sheet {args.sheet_id}",
                  {"values": GoogleSheetClient(args.sheet_id, args.token_file).read_all()})]
    else:
        cases = load_fixtures(args.fixtures, args.only)
        if not cases:
            parser.error(f"no fixtures found in {args.fixtures}")

    print(f"=== {args.model} at {args.base_url} ({len(cases)} sheets, reasoning "
          f"{args.reasoning}, timeout {args.timeout:.0f} s) ===", flush=True)
    llm = CountingLlm(args.base_url, args.model, args.timeout, reasoning_effort=args.reasoning)
    return 1 if run(cases, llm, ZoneInfo(args.tz), args.verbose) else 0


if __name__ == "__main__":
    sys.exit(main())
