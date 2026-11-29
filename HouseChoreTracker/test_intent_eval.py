"""Offline checks of the intent eval: case file shape and the runner's scoring."""
from __future__ import annotations

import io
import json
import os
import sys
import unittest
from contextlib import redirect_stdout

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "evals"))

import llm_assist  # noqa: E402
import run_intent_eval  # noqa: E402

CASES_PATH = os.path.join(HERE, "evals", "intent_cases.jsonl")


def load_cases() -> list[dict]:
    with open(CASES_PATH, encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


class QueueClient:
    """Answers each call with the next queued raw output."""

    def __init__(self, answers: list[str]):
        self.answers = list(answers)

    def complete(self, messages, schema=None, schema_name=None):
        return self.answers.pop(0)


def answer(kind: str, *actions: tuple[str, dict], confidence: float = 0.9) -> str:
    return json.dumps(
        {
            "kind": kind,
            "actions": [{"intent": intent, "slots": slots} for intent, slots in actions],
            "suggestions": [],
            "confidence": confidence,
        }
    )


def case(text: str, kind: str, *actions: tuple[str, dict]) -> dict:
    return {
        "language": "de",
        "text": text,
        "chores": ["Bad putzen", "Küche"],
        "group": True,
        "expect": {"kind": kind, "actions": [{"intent": i, "slots": s} for i, s in actions]},
    }


class CaseFileTests(unittest.TestCase):
    def test_every_case_uses_the_action_list_shape(self):
        for item in load_cases():
            expect = item["expect"]
            self.assertEqual(set(expect), {"kind", "actions"}, item["text"])
            self.assertIn(expect["kind"], llm_assist.KINDS)
            if expect["kind"] == "action":
                self.assertGreaterEqual(len(expect["actions"]), 1, item["text"])
            for action in expect["actions"]:
                self.assertIn(action["intent"], llm_assist.INTENTS, item["text"])
                self.assertIsInstance(action["slots"], dict)


class RunnerTests(unittest.TestCase):
    def test_echoing_the_expected_answers_scores_full_marks(self):
        cases = load_cases()
        summary = run_intent_eval.run(run_intent_eval.EchoClient(cases), "echo", cases, verbose=False)
        self.assertEqual(summary["cases"], len(cases))
        self.assertEqual(summary["fully_right"], 1.0)
        self.assertEqual(summary["single_intent_accuracy"], 1.0)
        self.assertEqual(summary["single_slots_fully_correct"], 1.0)
        self.assertEqual(summary["chatter_answered"], 0.0)
        self.assertEqual(summary["failures"], 0)
        self.assertEqual(summary["misses"], [])
        self.assertTrue(run_intent_eval.passes(summary))

    def test_echo_mode_exits_zero(self):
        with redirect_stdout(io.StringIO()), self.assertRaises(SystemExit) as exit_info:
            run_intent_eval.main(["--echo"])
        self.assertEqual(exit_info.exception.code, 0)

    def test_found_missed_and_extra_actions_per_case(self):
        cases = [case("bad und küche sind sauber", "action", ("mark_done", {"chore": "Bad putzen"}), ("mark_done", {"chore": "Küche"}))]
        client = QueueClient([answer("action", ("mark_done", {"chore": "Bad putzen"}), ("delete_chore", {"chore": "Küche"}))])
        summary = run_intent_eval.run(client, "fake", cases, verbose=False)
        result = summary["results"][0]
        self.assertEqual([a["intent"] for a in result["found"]], ["mark_done"])
        self.assertEqual(result["missed"], [{"intent": "mark_done", "slots": {"chore": "Küche"}}])
        self.assertEqual([a["intent"] for a in result["extra"]], ["delete_chore"])
        self.assertFalse(result["fully_right"])
        self.assertEqual(summary["multi_fully_right"], 0.0)
        self.assertFalse(run_intent_eval.passes(summary))

    def test_slots_are_compared_through_the_bot_parsers(self):
        cases = [case("neue aufgabe staubsaugen alle 2 wochen", "action", ("add_chore", {"name": "Staubsaugen", "schedule": "every 2 weeks"}))]
        client = QueueClient([answer("action", ("add_chore", {"name": "staubsaugen", "schedule": "alle 2 wochen"}))])
        summary = run_intent_eval.run(client, "fake", cases, verbose=False)
        self.assertTrue(summary["results"][0]["fully_right"])

    def test_wrong_order_is_not_fully_right(self):
        cases = [case("bad und küche", "action", ("mark_done", {"chore": "Bad putzen"}), ("mark_done", {"chore": "Küche"}))]
        client = QueueClient([answer("action", ("mark_done", {"chore": "Küche"}), ("mark_done", {"chore": "Bad putzen"}))])
        summary = run_intent_eval.run(client, "fake", cases, verbose=False)
        result = summary["results"][0]
        self.assertEqual(result["missed"], [])
        self.assertEqual(result["extra"], [])
        self.assertFalse(result["fully_right"])

    def test_answered_chatter_counts_against_the_chatter_target(self):
        cases = [case("haha", "chatter")]
        client = QueueClient([answer("action", ("show", {"what": "list"}))])
        summary = run_intent_eval.run(client, "fake", cases, verbose=False)
        self.assertEqual(summary["chatter_answered"], 1.0)
        self.assertEqual(summary["single_intent_accuracy"], 0.0)

    def test_latency_is_grouped_by_expected_action_count(self):
        cases = [
            case("haha", "chatter"),
            case("bad ist sauber", "action", ("mark_done", {"chore": "Bad putzen"})),
            case("bad und küche", "action", ("mark_done", {"chore": "Bad putzen"}), ("mark_done", {"chore": "Küche"})),
        ]
        summary = run_intent_eval.run(run_intent_eval.EchoClient(cases), "echo", cases, verbose=False)
        self.assertEqual(sorted(summary["latency_by_actions"]), [0, 1, 2])
        for stats in summary["latency_by_actions"].values():
            self.assertEqual(stats["cases"], 1)
            self.assertIn("p50_ms", stats)
            self.assertIn("p95_ms", stats)



SELECTION_PATH = os.path.join(HERE, "evals", "selection_cases.jsonl")


def load_selection_cases() -> list[dict]:
    with open(SELECTION_PATH, encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def selection_case(answer_text: str, kind: str, keep: list[int], entries: int = 4) -> dict:
    return {
        "language": "de",
        "entries": [[n, f"Aktion {n}"] for n in range(1, entries + 1)],
        "answer": answer_text,
        "expect": {"kind": kind, "keep": keep},
    }


def selection_answer(kind: str, keep: list[int]) -> str:
    return json.dumps({"kind": kind, "keep": keep})


class SelectionCaseFileTests(unittest.TestCase):
    def test_about_thirty_well_formed_cases(self):
        cases = load_selection_cases()
        self.assertGreaterEqual(len(cases), 28)
        for item in cases:
            self.assertEqual(set(item["expect"]), {"kind", "keep"}, item["answer"])
            self.assertIn(item["expect"]["kind"], llm_assist.SELECTION_KINDS, item["answer"])
            numbers = [number for number, _ in item["entries"]]
            self.assertTrue(set(item["expect"]["keep"]) <= set(numbers), item["answer"])
            self.assertEqual(item["expect"]["keep"], sorted(set(item["expect"]["keep"])), item["answer"])
            if item["expect"]["kind"] != "selection":
                self.assertEqual(item["expect"]["keep"], [], item["answer"])

    def test_fr14_without_the_one_for_max(self):
        matches = [
            item for item in load_selection_cases()
            if item["answer"] == "ohne das mit max" and len(item["entries"]) == 4
            and "max" in item["entries"][2][1].lower() and "müll" in item["entries"][2][1].lower()
        ]
        self.assertTrue(matches)
        self.assertEqual(matches[0]["expect"], {"kind": "selection", "keep": [1, 2, 4]})

    def test_fr15_dinner_question_is_not_an_answer(self):
        matches = [item for item in load_selection_cases() if item["answer"] == "wer kommt heute zum essen?"]
        self.assertTrue(matches)
        self.assertEqual(matches[0]["expect"]["kind"], "not_an_answer")


class SelectionRunnerTests(unittest.TestCase):
    def test_echoing_the_expected_selections_scores_full_marks(self):
        cases = load_selection_cases()
        summary = run_intent_eval.run_selection(run_intent_eval.SelectionEchoClient(cases), "echo", cases, verbose=False)
        self.assertEqual(summary["cases"], len(cases))
        self.assertEqual(summary["selection_right"], 1.0)
        self.assertEqual(summary["selection_added"], 0)
        self.assertEqual(summary["failures"], 0)
        self.assertEqual(summary["misses"], [])
        self.assertTrue(run_intent_eval.selection_passes(summary))

    def test_wrong_keep_or_kind_is_not_right(self):
        cases = [selection_case("ohne 3", "selection", [1, 2, 4]), selection_case("hä?", "unclear", [])]
        client = QueueClient([selection_answer("selection", [1, 2]), selection_answer("selection", [1])])
        summary = run_intent_eval.run_selection(client, "fake", cases, verbose=False)
        self.assertEqual(summary["selection_right"], 0.0)
        self.assertEqual(summary["selection_added"], 0)
        self.assertEqual(len(summary["misses"]), 2)
        self.assertFalse(run_intent_eval.selection_passes(summary))

    def test_a_number_not_in_the_list_is_counted_separately(self):
        cases = [selection_case("nur 1 und 2", "selection", [1, 2])]
        client = QueueClient([selection_answer("selection", [1, 2, 7])])
        summary = run_intent_eval.run_selection(client, "fake", cases, verbose=False)
        self.assertEqual(summary["selection_added"], 1)
        self.assertFalse(run_intent_eval.selection_passes(summary))

    def test_unparsable_output_is_a_failure(self):
        cases = [selection_case("nur 1", "selection", [1])]
        summary = run_intent_eval.run_selection(QueueClient(["kaputt"]), "fake", cases, verbose=False)
        self.assertEqual(summary["failures"], 1)
        self.assertEqual(summary["selection_right"], 0.0)

    def test_the_selection_call_uses_the_selection_schema(self):
        seen = []

        class Spy:
            def complete(self, messages, schema=None, schema_name=None):
                seen.append(schema_name)
                return selection_answer("selection", [1])

        run_intent_eval.run_selection(Spy(), "fake", [selection_case("nur 1", "selection", [1])], verbose=False)
        self.assertEqual(seen, ["selection"])

    def test_main_fails_when_the_selection_target_is_missed(self):
        bad = selection_case("nur 1", "selection", [1])
        original = run_intent_eval.SelectionEchoClient

        class WrongEcho:
            def __init__(self, cases):
                self.inner = QueueClient([selection_answer("selection", [2])] * len(cases))

            def complete(self, messages, schema=None, schema_name=None):
                return self.inner.complete(messages, schema, schema_name)

        import tempfile

        with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False, encoding="utf-8") as handle:
            handle.write(json.dumps(bad) + "\n")
        try:
            run_intent_eval.SelectionEchoClient = WrongEcho
            with redirect_stdout(io.StringIO()), self.assertRaises(SystemExit) as exit_info:
                run_intent_eval.main(["--echo", "--selection-cases", handle.name])
            self.assertEqual(exit_info.exception.code, 1)
        finally:
            run_intent_eval.SelectionEchoClient = original
            os.unlink(handle.name)


if __name__ == "__main__":
    unittest.main()
