"""Run the intent eval against a real model.

    python evals/run_intent_eval.py --base-url http://<macmini-ip>:11434/v1 --model qwen2.5:14b [--model other ...]
    python evals/run_intent_eval.py --echo   # offline self-check, no model needed

Each case expects {"kind", "actions": [{intent, slots}]}. Per case the runner
reports found / missed / extra actions and whether the case is fully right
(right kind, nothing missed or extra, message order kept). It exits 1 when a
spec 006 accuracy target is missed.

It also runs the subset answers in selection_cases.jsonl (shown list + answer ->
expected kind and keep) through select_subset, and reports how many are right
and, separately, how many keep a number that was not in the shown list.

Slots are compared after running them through the bot's own parsers, so
"every Monday" and "jeden montag" count as the same schedule. Needs `requests`.
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import llm_assist  # noqa: E402
from schedule_utils import parse_reminder_time_answer, parse_schedule  # noqa: E402
from vacation_utils import parse_duration  # noqa: E402


def _norm_text(value: object) -> object:
    return " ".join(str(value).casefold().split()) if isinstance(value, str) else value


def _norm_slot(name: str, value: object, intent: str | None) -> object:
    if value is None or isinstance(value, bool):
        return value
    text = str(value)
    if name == "schedule":
        if intent == "add_once" and text.strip().lower().startswith("in "):
            text = text.strip()[3:]  # the bot accepts "in 2 days" for one-time tasks too
        parsed = parse_schedule(text)
        if intent == "add_once" and parsed is not None and parsed.get("type") == "interval":
            return ("once-in", parsed["value"], parsed["unit"])
        if intent == "add_once" and parsed is not None and parsed.get("type") == "weekday":
            return ("once-weekday", parsed["weekday"])
        return parsed if parsed is not None else _norm_text(text)
    if name == "remind_time":
        return parse_reminder_time_answer(text)
    if name in {"when", "duration"}:
        if text.strip().lower() in {"now", "jetzt", "sofort"}:
            return 0
        parsed = parse_duration(text[3:] if text.lower().startswith("in ") else text)
        return parsed.total_seconds() if parsed is not None else _norm_text(text)
    if name == "value":
        for parser in (parse_schedule, parse_reminder_time_answer):
            parsed = parser(text)
            if parsed not in (None, "invalid"):
                return parsed
        lowered = text.strip().lower()
        if lowered in {"yes", "ja", "true", "on"}:
            return True
        if lowered in {"no", "nein", "false", "off"}:
            return False
    return _norm_text(text)


class EchoClient:
    """Offline stand-in for the model: answers each case with its expected answer, in order."""

    def __init__(self, cases: list[dict]):
        self.answers = [
            json.dumps({"kind": case["expect"]["kind"], "actions": case["expect"]["actions"], "suggestions": [], "confidence": 0.9})
            for case in cases
        ]

    def complete(self, messages, schema=None, schema_name=None):
        return self.answers.pop(0)


class SelectionEchoClient:
    """Offline stand-in for the subset reader: answers each selection case with its expected answer."""

    def __init__(self, cases: list[dict]):
        self.answers = [json.dumps(case["expect"]) for case in cases]

    def complete(self, messages, schema=None, schema_name=None):
        return self.answers.pop(0)


def _matches(want: dict, got: llm_assist.Action) -> bool:
    if want["intent"] != got.intent:
        return False
    return all(
        _norm_slot(name, value, want["intent"]) == _norm_slot(name, got.slots.get(name), want["intent"])
        for name, value in want["slots"].items()
    )


def _compare(expected: list[dict], got: list[llm_assist.Action]) -> tuple[list[dict], list[dict], list[dict], bool]:
    """Returns (found, missed, extra, in_order). Each expected action takes the first unused matching one."""
    used: list[int] = []
    found: list[dict] = []
    missed: list[dict] = []
    for want in expected:
        index = next((i for i, action in enumerate(got) if i not in used and _matches(want, action)), None)
        if index is None:
            missed.append(want)
        else:
            used.append(index)
            found.append(want)
    extra = [
        {"intent": action.intent, "slots": {k: v for k, v in action.slots.items() if v is not None}}
        for i, action in enumerate(got)
        if i not in used
    ]
    return found, missed, extra, used == sorted(used)


def _percentiles(latencies: list[int]) -> dict:
    ordered = sorted(latencies)
    return {
        "cases": len(ordered),
        "p50_ms": statistics.median(ordered) if ordered else 0,
        "p95_ms": ordered[min(len(ordered) - 1, int(len(ordered) * 0.95))] if ordered else 0,
    }


def run(client: object, model: str, cases: list[dict], verbose: bool) -> dict:
    latencies: dict[int, list[int]] = {}
    single_total = single_intent_ok = single_fully = multi_total = multi_fully = fully = failures = 0
    chatter_total = chatter_answered = 0
    misses: list[str] = []
    results: list[dict] = []
    for case in cases:
        expect = case["expect"]
        expected = expect["actions"]
        result, raw, latency_ms = llm_assist.interpret(
            client, case["text"], case["language"], case["chores"], case.get("group", True), case.get("dialogue"),
            member_names=case.get("members"),
        )
        latencies.setdefault(len(expected), []).append(latency_ms)
        single = len(expected) <= 1
        single_total += single
        multi_total += not single
        if result is None:
            failures += 1
            misses.append(f"FAILED   {case['text']!r}: {raw[:200]!r}")
            results.append({"text": case["text"], "found": [], "missed": list(expected), "extra": [], "fully_right": False})
            continue
        if expect["kind"] == "chatter":
            chatter_total += 1
            answered = result.kind != "chatter" and result.confidence >= llm_assist.group_min_confidence()
            chatter_answered += answered
            if answered:
                misses.append(f"CHATTER  {case['text']!r} -> {result.kind}/{result.intent} ({result.confidence:.2f})")
        found, missed, extra, in_order = _compare(expected, result.actions)
        same_kind = result.kind == expect["kind"]
        right = same_kind and not missed and not extra and in_order
        fully += right
        results.append({"text": case["text"], "found": found, "missed": missed, "extra": extra, "fully_right": right})
        if single:
            single_intent_ok += same_kind and [a.intent for a in result.actions] == [a["intent"] for a in expected]
            single_fully += right
        else:
            multi_fully += right
        if not right and not (expect["kind"] == "chatter" and same_kind):
            parts = [f"kind want {expect['kind']} got {result.kind}"] if not same_kind else []
            parts += [f"missed {a['intent']} {a['slots']}" for a in missed]
            parts += [f"extra {a['intent']} {a['slots']}" for a in extra]
            if not missed and not extra and not in_order:
                parts.append("wrong order")
            misses.append(f"ACTIONS  {case['text']!r}: " + "; ".join(parts))
        if verbose:
            got = ", ".join(f"{a.intent} {({k: v for k, v in a.slots.items() if v is not None})}" for a in result.actions)
            print(f"  {latency_ms:5d} ms  {case['text']!r} -> {result.kind} [{got}]")

    total = len(cases)
    every = [ms for values in latencies.values() for ms in values]
    overall = _percentiles(every)
    return {
        "model": model,
        "cases": total,
        "fully_right": fully / total if total else 0.0,
        "single_cases": single_total,
        "single_intent_accuracy": single_intent_ok / single_total if single_total else 1.0,
        "single_slots_fully_correct": single_fully / single_total if single_total else 1.0,
        "multi_cases": multi_total,
        "multi_fully_right": multi_fully / multi_total if multi_total else 1.0,
        "chatter_answered": chatter_answered / chatter_total if chatter_total else 0.0,
        "failures": failures,
        "p50_ms": overall["p50_ms"],
        "p95_ms": overall["p95_ms"],
        "latency_by_actions": {count: _percentiles(values) for count, values in sorted(latencies.items())},
        "misses": misses,
        "results": results,
    }


def run_selection(client: object, model: str, cases: list[dict], verbose: bool) -> dict:
    right = added = failures = 0
    latencies: list[int] = []
    misses: list[str] = []
    for case in cases:
        expect = case["expect"]
        entries = [(number, summary) for number, summary in case["entries"]]
        shown = {number for number, _ in entries}
        result, raw, latency_ms = llm_assist.select_subset(client, entries, case["answer"], case["language"])
        latencies.append(latency_ms)
        if result is None:
            failures += 1
            misses.append(f"FAILED   {case['answer']!r}: {raw[:200]!r}")
            continue
        outside = [n for n in result.keep if n not in shown]
        if result.kind == "selection" and outside:
            added += 1
            misses.append(f"ADDED    {case['answer']!r}: keep {result.keep}, not in list {outside}")
        ok = result.kind == expect["kind"] and (expect["kind"] != "selection" or result.keep == expect["keep"])
        right += ok
        if not ok:
            misses.append(f"SUBSET   {case['answer']!r}: want {expect['kind']} {expect['keep']} got {result.kind} {result.keep}")
        if verbose:
            print(f"  {latency_ms:5d} ms  {case['answer']!r} -> {result.kind} {result.keep}")
    total = len(cases)
    return {
        "model": model,
        "cases": total,
        "selection_right": right / total if total else 1.0,
        "selection_added": added,
        "failures": failures,
        **{k: v for k, v in _percentiles(latencies).items() if k != "cases"},
        "misses": misses,
    }


# Spec 006, NFR accuracy
TARGETS = {
    "single_intent_accuracy": 1.0,
    "single_slots_fully_correct": 0.96,
    "multi_fully_right": 0.90,
}


def passes(summary: dict) -> bool:
    return all(summary[name] >= target for name, target in TARGETS.items()) and summary["chatter_answered"] == 0


SELECTION_TARGET = 0.95  # subset answers right; and no answer may keep a number not in the list


def selection_passes(summary: dict) -> bool:
    return summary["selection_right"] >= SELECTION_TARGET and summary["selection_added"] == 0


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default=os.getenv("LLM_BASE_URL", "http://localhost:11434/v1"))
    parser.add_argument("--model", action="append", help="repeat to compare several models")
    parser.add_argument("--cases", default=os.path.join(HERE, "intent_cases.jsonl"))
    parser.add_argument("--selection-cases", default=os.path.join(HERE, "selection_cases.jsonl"))
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument("--only", help="run only cases whose text (or subset answer) contains this")
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument("--echo", action="store_true", help="offline self-check: a fake model echoes each expected answer")
    args = parser.parse_args(argv)
    models = ["echo"] if args.echo else (args.model or [os.getenv("LLM_MODEL", "")])
    if not models[0]:
        parser.error("give --model (or set LLM_MODEL)")

    with open(args.cases, encoding="utf-8") as handle:
        cases = [json.loads(line) for line in handle if line.strip()]
    if args.only:
        cases = [case for case in cases if args.only.lower() in case["text"].lower()]
    with open(args.selection_cases, encoding="utf-8") as handle:
        selection_cases = [json.loads(line) for line in handle if line.strip()]
    if args.only:
        selection_cases = [case for case in selection_cases if args.only.lower() in case["answer"].lower()]

    summaries = []
    selection_summaries = []
    for model in models:
        print(f"\n=== {model} ({len(cases)} cases) ===")
        client = EchoClient(cases) if args.echo else llm_assist.LlmClient(args.base_url, model, args.timeout)
        summary = run(client, model, cases, args.verbose)
        for line in summary["misses"]:
            print("  " + line)
        summaries.append(summary)
        print(f"--- {model} subset answers ({len(selection_cases)} cases) ---")
        selection_client = SelectionEchoClient(selection_cases) if args.echo else client
        selection = run_selection(selection_client, model, selection_cases, args.verbose)
        for line in selection["misses"]:
            print("  " + line)
        selection_summaries.append(selection)

    print("\nmodel                          single-intent  single-slots  multi-fully  chatter-answered  fail  p50ms  p95ms")
    for s in summaries:
        print(
            f"{s['model']:<30} {s['single_intent_accuracy']:13.0%} {s['single_slots_fully_correct']:13.0%} "
            f"{s['multi_fully_right']:12.0%} {s['chatter_answered']:17.0%} {s['failures']:5d} {s['p50_ms']:6.0f} {s['p95_ms']:6.0f}"
        )
    print("targets                                 100%          ≥96%         ≥90%                0%")
    print("\nlatency by expected action count")
    for s in summaries:
        for count, stats in s["latency_by_actions"].items():
            print(f"{s['model']:<30} {count:2d} actions  {stats['cases']:4d} cases  p50 {stats['p50_ms']:6.0f} ms  p95 {stats['p95_ms']:6.0f} ms")
    print("\nmodel                          subset-right  added-number  fail  p50ms  p95ms")
    for s in selection_summaries:
        print(
            f"{s['model']:<30} {s['selection_right']:12.0%} {s['selection_added']:13d} {s['failures']:5d} "
            f"{s['p50_ms']:6.0f} {s['p95_ms']:6.0f}"
        )
    print("targets                                ≥95%             0")
    ok = all(passes(s) for s in summaries) and all(selection_passes(s) for s in selection_summaries)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
