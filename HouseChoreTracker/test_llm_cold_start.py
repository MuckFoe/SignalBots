from __future__ import annotations

import json
import os
import tempfile
import unittest
from unittest import mock

import llm_assist
from test_llm_assist import GROUP, SCOPE, SENDER, llm_output

_TMP = tempfile.TemporaryDirectory()
os.environ.setdefault("SIGNAL_BOT_NUMBER", "+10000000000")
os.environ["DATABASE_PATH"] = os.path.join(_TMP.name, "chores.db")
import app as chore_app  # noqa: E402  (needs the env above)


def _response(payload: dict) -> mock.Mock:
    response = mock.Mock()
    response.json.return_value = payload
    response.raise_for_status.return_value = None
    return response


def _ps(*names: str) -> mock.Mock:
    return _response({"models": [{"name": name, "model": name} for name in names]})


def _chat(content: str) -> mock.Mock:
    return _response({"choices": [{"message": {"content": content}}]})


class ClientColdCheckTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = llm_assist.LlmClient("http://mini:11434/v1", "qwen3.6:35b", 20.0)
        llm_assist.warming.clear()

    def tearDown(self) -> None:
        llm_assist.warming.clear()

    def test_loaded_model_answers_with_normal_timeout(self) -> None:
        with mock.patch("requests.get", return_value=_ps("qwen3.6:35b")) as get, mock.patch(
            "requests.post", return_value=_chat("{}")
        ) as post:
            self.assertEqual(self.client.complete([]), "{}")
        self.assertEqual(get.call_args.args[0], "http://mini:11434/api/ps")
        self.assertEqual(post.call_args.kwargs["timeout"], 20.0)

    def test_cold_model_raises_without_calling_chat(self) -> None:
        with mock.patch("requests.get", return_value=_ps()), mock.patch("requests.post") as post:
            with self.assertRaises(llm_assist.ModelCold):
                self.client.complete([])
        post.assert_not_called()

    def test_warming_queues_even_if_model_shows_loaded(self) -> None:
        llm_assist.warming.set()
        with mock.patch("requests.get", return_value=_ps("qwen3.6:35b")), mock.patch("requests.post") as post:
            with self.assertRaises(llm_assist.ModelCold):
                self.client.complete([])
        post.assert_not_called()

    def test_cold_start_allowed_waits_with_long_timeout(self) -> None:
        with mock.patch("requests.get") as get, mock.patch("requests.post", return_value=_chat("{}")) as post:
            with llm_assist.cold_start_allowed():
                self.assertEqual(self.client.complete([]), "{}")
        get.assert_not_called()
        self.assertEqual(post.call_args.kwargs["timeout"], 120.0)

    def test_failed_load_check_counts_as_loaded(self) -> None:
        with mock.patch("requests.get", side_effect=OSError("down")), mock.patch(
            "requests.post", return_value=_chat("{}")
        ) as post:
            self.assertEqual(self.client.complete([]), "{}")
        post.assert_called_once()


class ColdFakeLlm:
    """Cold until cold_start_allowed() is used, then answers like the real model would."""

    def __init__(self, answer: str) -> None:
        self.answer = answer

    def complete(self, messages: list[dict]) -> str | None:
        if not getattr(llm_assist._local, "allow_cold", False):
            raise llm_assist.ModelCold()
        return self.answer


class AppDeferTests(unittest.TestCase):
    def setUp(self) -> None:
        self.http = chore_app.app.test_client()
        self.post("deutsch")
        chore_app.storage.set_display_name(SCOPE, SENDER, "Mo")
        llm_assist.warming.clear()
        self.sent: list[tuple] = []
        patcher = mock.patch.object(chore_app, "_queue_signal_reply", lambda *args: self.sent.append(args))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(llm_assist.set_client, None)
        self.addCleanup(llm_assist.warming.clear)

    def post(self, message: str) -> dict:
        body = {"scope_id": SCOPE, "sender": SENDER, "message": message, "group_id": GROUP}
        return self.http.post("/internal/handle", json=body).get_json()

    def drain(self) -> None:
        while not chore_app.deferred_messages.empty():
            worker_once()

    def test_cold_message_gets_notice_then_answer(self) -> None:
        llm_assist.set_client(ColdFakeLlm(llm_output(intent="show", what="list")))
        first = self.post("was steht noch an?")
        self.assertIn("Kaltstart", first["reply"])
        second = self.post("und sonst so?")
        self.assertEqual(second["reply"], "")
        self.assertTrue(llm_assist.warming.is_set())
        self.drain()
        self.assertFalse(llm_assist.warming.is_set())
        self.assertEqual(len(self.sent), 2)
        self.assertTrue(all(args[0] == GROUP and args[1] == SENDER for args in self.sent))

    def test_parsed_commands_skip_the_llm(self) -> None:
        llm_assist.set_client(ColdFakeLlm(""))
        reply = self.post("liste")
        self.assertNotIn("Kaltstart", str(reply))
        self.assertTrue(chore_app.deferred_messages.empty())


class ScriptedColdLlm:
    """Answers from a queue; while `cold` is set it raises ModelCold outside cold_start_allowed()."""

    def __init__(self) -> None:
        self.queue: list[str] = []
        self.cold = False
        self.schema_names: list[str] = []

    def complete(self, messages: list[dict], schema: dict | None = None, schema_name: str = "interpretation") -> str | None:
        if self.cold and not getattr(llm_assist._local, "allow_cold", False):
            raise llm_assist.ModelCold()
        self.schema_names.append(schema_name)
        return self.queue.pop(0) if self.queue else None


def _action(intent: str, **slots) -> dict:
    full = {name: None for name in llm_assist.SLOT_NAMES}
    full.update(slots)
    return {"intent": intent, "slots": full}


class BatchSubsetColdTests(unittest.TestCase):
    """Spec 006 FR9 + FR15: a cold model while reading a subset answer keeps the batch for the replay."""

    scope = "group:cold-batch-group"
    group = "cold-batch-group"

    def setUp(self) -> None:
        self.http = chore_app.app.test_client()
        self.post("deutsch")
        chore_app.storage.set_display_name(self.scope, SENDER, "Mo")
        llm_assist.warming.clear()
        self.sent: list[tuple] = []
        patcher = mock.patch.object(chore_app, "_queue_signal_reply", lambda *args: self.sent.append(args))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.llm = ScriptedColdLlm()
        llm_assist.set_client(self.llm)
        self.addCleanup(llm_assist.set_client, None)
        self.addCleanup(llm_assist.warming.clear)

    def post(self, message: str) -> dict:
        body = {"scope_id": self.scope, "sender": SENDER, "message": message, "group_id": self.group}
        return self.http.post("/internal/handle", json=body).get_json()

    def pending_row(self):
        row = chore_app.storage.get_pending_llm_action(self.scope, SENDER)
        return None if row is None else dict(row)

    def llm_outcomes(self) -> list[str]:
        with chore_app.storage._connect() as conn:
            rows = conn.execute("SELECT outcome FROM llm_log WHERE scope_id = ? ORDER BY id", (self.scope,))
            return [row["outcome"] for row in rows]

    def test_cold_subset_answer_is_replayed_against_the_kept_batch(self) -> None:
        for name in ("Bad", "Küche", "Flur"):
            self.post(f"aufgabe {name} jeden Tag")
        self.llm.queue.append(
            json.dumps(
                {
                    "kind": "action",
                    "actions": [
                        _action("mark_done", chore="Bad"),
                        _action("mark_done", chore="Küche"),
                        _action("mark_done", chore="Flur"),
                    ],
                    "suggestions": [],
                    "confidence": 0.9,
                }
            )
        )
        listed = self.post("bad, küche und flur sind sauber")["reply"]
        self.assertIn("3. 'Flur' als erledigt markieren", str(listed))
        before = self.pending_row()
        self.assertEqual(json.loads(before["plan_json"])["type"], "batch")
        outcomes_before = self.llm_outcomes()

        # The model unloads; the subset answer hits a cold model.
        self.llm.cold = True
        self.llm.queue.append(json.dumps({"kind": "selection", "keep": [1, 3]}))
        first = self.post("ohne 2")
        self.assertIn("Kaltstart", first["reply"])  # FR9 notice
        self.assertFalse(chore_app.deferred_messages.empty())
        self.assertEqual(self.pending_row(), before)  # row untouched: same items, retries, expiry
        self.assertEqual(self.llm_outcomes(), outcomes_before)  # no llm_log row for the cold attempt
        self.assertEqual(self.sent, [])

        # The cold worker replays the message and sends the short list itself.
        while not chore_app.deferred_messages.empty():
            worker_once()
        self.assertFalse(llm_assist.warming.is_set())
        self.assertEqual(self.llm.schema_names[-1], "selection")
        self.assertEqual(len(self.sent), 1, self.sent)
        group_id, recipient, text = self.sent[0][:3]
        self.assertEqual((group_id, recipient), (self.group, SENDER))
        self.assertIn("Dann diese 2", text)
        self.assertIn("1. 'Bad' als erledigt markieren", text)
        self.assertIn("3. 'Flur' als erledigt markieren", text)
        self.assertNotIn("Küche", text)
        self.assertEqual([item["n"] for item in json.loads(self.pending_row()["plan_json"])["items"]], [1, 3])
        self.assertEqual(self.llm_outcomes(), outcomes_before + ["select:subset"])

        # FR15/FR16: yes runs only the kept entries.
        self.llm.cold = False
        self.post("ja")
        logged = sorted(row["chore_name"] for row in chore_app.storage.recent_logs(self.scope, limit=100))
        self.assertEqual(logged, ["Bad", "Flur"])
        self.assertIsNone(self.pending_row())


def worker_once() -> None:
    """One iteration of app._run_deferred_loop (the real loop never returns)."""
    stop = RuntimeError("stop")
    original_get = chore_app.deferred_messages.get
    calls = {"n": 0}

    def get_once():
        calls["n"] += 1
        if calls["n"] > 1:
            raise stop
        return original_get()

    with mock.patch.object(chore_app.deferred_messages, "get", get_once):
        try:
            chore_app._run_deferred_loop()
        except RuntimeError as exc:
            if exc is not stop:
                raise


if __name__ == "__main__":
    unittest.main()
