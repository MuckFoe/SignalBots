import json
import unittest
from unittest import mock

import requests

from llm import LlmClient

SCHEMA = {
    "type": "object",
    "properties": {"kind": {"type": "string"}, "day": {"type": ["string", "null"]}},
    "required": ["kind", "day"],
    "additionalProperties": False,
}
MESSAGES = [{"role": "user", "content": "heute"}]


def _reply(content, status=200, **message_extra):
    response = mock.Mock()
    response.status_code = status
    if status >= 400:
        response.raise_for_status.side_effect = requests.HTTPError(f"{status} error")
    else:
        response.raise_for_status.return_value = None
    response.json.return_value = {"choices": [{"message": dict({"content": content}, **message_extra)}]}
    return response


class LlmClientTest(unittest.TestCase):
    def setUp(self):
        self.client = LlmClient("http://mini.local:11434/v1/", "qwen", 60)

    def test_request_goes_only_to_local_base_url_with_strict_schema_and_temperature_0(self):
        with mock.patch("requests.post", return_value=_reply(json.dumps({"kind": "today", "day": None}))) as post:
            self.client.complete_json(MESSAGES, SCHEMA, "intent")
        post.assert_called_once()
        args, kwargs = post.call_args
        url = args[0] if args else kwargs["url"]
        self.assertEqual(url, "http://mini.local:11434/v1/chat/completions")
        payload = kwargs["json"]
        self.assertEqual(payload["model"], "qwen")
        self.assertEqual(payload["messages"], MESSAGES)
        self.assertEqual(payload["temperature"], 0)
        self.assertEqual(payload["reasoning_effort"], "none")  # thinking off
        self.assertEqual(
            payload["response_format"],
            {"type": "json_schema", "json_schema": {"name": "intent", "schema": SCHEMA, "strict": True}},
        )
        self.assertEqual(kwargs["timeout"], 60)

    def test_good_reply_returns_parsed_dict(self):
        with mock.patch("requests.post", return_value=_reply('{"kind": "day", "day": "2026-07-03"}')):
            self.assertEqual(self.client.complete_json(MESSAGES, SCHEMA, "intent"), {"kind": "day", "day": "2026-07-03"})

    def test_timeout_returns_none(self):
        with mock.patch("requests.post", side_effect=requests.Timeout("slow")):
            self.assertIsNone(self.client.complete_json(MESSAGES, SCHEMA, "intent"))

    def test_http_500_returns_none(self):
        with mock.patch("requests.post", return_value=_reply("{}", status=500)):
            self.assertIsNone(self.client.complete_json(MESSAGES, SCHEMA, "intent"))

    def test_invalid_json_returns_none(self):
        with mock.patch("requests.post", return_value=_reply("not json {")):
            self.assertIsNone(self.client.complete_json(MESSAGES, SCHEMA, "intent"))

    def test_non_object_json_returns_none(self):
        with mock.patch("requests.post", return_value=_reply("[1, 2]")):
            self.assertIsNone(self.client.complete_json(MESSAGES, SCHEMA, "intent"))

    def test_missing_required_key_returns_none(self):
        with mock.patch("requests.post", return_value=_reply('{"kind": "today"}')):
            self.assertIsNone(self.client.complete_json(MESSAGES, SCHEMA, "intent"))

    def test_malformed_envelope_returns_none(self):
        response = _reply("{}")
        response.json.side_effect = ValueError("no json body")
        with mock.patch("requests.post", return_value=response):
            self.assertIsNone(self.client.complete_json(MESSAGES, SCHEMA, "intent"))


class LlmReasoningTest(unittest.TestCase):
    """Layout detection runs with thinking on; intents keep the default (off)."""

    def _payload(self, client):
        with mock.patch("requests.post", return_value=_reply(json.dumps({"kind": "today", "day": None}))) as post:
            client.complete_json(MESSAGES, SCHEMA, "intent")
        return post.call_args.kwargs

    def test_default_is_thinking_off(self):
        self.assertEqual(LlmClient("http://x/v1", "qwen", 60).reasoning_effort, "none")

    def test_reasoning_effort_is_sent(self):
        kwargs = self._payload(LlmClient("http://x/v1", "qwen", 900, reasoning_effort="medium"))
        self.assertEqual(kwargs["json"]["reasoning_effort"], "medium")
        self.assertEqual(kwargs["timeout"], 900)

    def test_thinking_off_is_greedy_without_top_p(self):
        payload = self._payload(LlmClient("http://x/v1", "qwen", 60))["json"]
        self.assertEqual(payload["temperature"], 0)
        self.assertNotIn("top_p", payload)

    def test_thinking_on_uses_sampling_settings_against_endless_loops(self):
        payload = self._payload(LlmClient("http://x/v1", "qwen", 900, reasoning_effort="low"))["json"]
        self.assertEqual(payload["temperature"], 0.6)
        self.assertEqual(payload["top_p"], 0.95)

    def test_thinking_on_sends_schema_in_prompt_not_as_grammar(self):
        # Ollama's MLX runner stalls when a json_schema grammar meets thinking.
        payload = self._payload(LlmClient("http://x/v1", "qwen", 900, reasoning_effort="low"))["json"]
        self.assertNotIn("response_format", payload)
        self.assertEqual(payload["messages"][1:], MESSAGES)
        self.assertEqual(payload["messages"][0]["role"], "system")
        self.assertIn(json.dumps(SCHEMA), payload["messages"][0]["content"])

    def test_thinking_on_schema_joins_existing_system_message(self):
        client = LlmClient("http://x/v1", "qwen", 900, reasoning_effort="low")
        messages = [{"role": "system", "content": "You read sheets."}] + MESSAGES
        with mock.patch("requests.post", return_value=_reply('{"kind": "x", "day": null}')) as post:
            client.complete_json(messages, SCHEMA, "intent")
        sent = post.call_args.kwargs["json"]["messages"]
        self.assertEqual(len(sent), 2)
        self.assertTrue(sent[0]["content"].startswith("You read sheets."))
        self.assertIn(json.dumps(SCHEMA), sent[0]["content"])
        self.assertEqual(messages[0]["content"], "You read sheets.")  # caller's list untouched

    def test_thinking_on_code_fence_and_chatter_are_stripped(self):
        client = LlmClient("http://x/v1", "qwen", 900, reasoning_effort="low")
        for content in ('```json\n{"kind": "all", "day": null}\n```',
                        'Here it is:\n{"kind": "all", "day": null}\nDone.'):
            with self.subTest(content=content):
                with mock.patch("requests.post", return_value=_reply(content)):
                    self.assertEqual(client.complete_json(MESSAGES, SCHEMA, "intent"),
                                     {"kind": "all", "day": None})

    def test_thinking_off_never_strips_chatter(self):
        with mock.patch("requests.post", return_value=_reply('ok {"kind": "all", "day": null}')):
            self.assertIsNone(LlmClient("http://x/v1", "qwen", 60).complete_json(MESSAGES, SCHEMA, "intent"))

    def test_explicit_temperature_wins(self):
        payload = self._payload(LlmClient("http://x/v1", "qwen", 900, reasoning_effort="low",
                                          temperature=0.2))["json"]
        self.assertEqual(payload["temperature"], 0.2)

    def test_reasoning_effort_none_leaves_field_out(self):
        kwargs = self._payload(LlmClient("http://x/v1", "qwen", 60, reasoning_effort=None))
        self.assertNotIn("reasoning_effort", kwargs["json"])

    def test_reasoning_field_in_reply_is_ignored(self):
        client = LlmClient("http://x/v1", "qwen", 60, reasoning_effort="low")
        reply = _reply('{"kind": "today", "day": null}', reasoning="Let me think {not json")
        with mock.patch("requests.post", return_value=reply):
            self.assertEqual(client.complete_json(MESSAGES, SCHEMA, "intent"), {"kind": "today", "day": None})

    def test_think_block_in_content_is_stripped(self):
        client = LlmClient("http://x/v1", "qwen", 60, reasoning_effort="low")
        content = '<think>\nrows or columns? {"kind": "x"}\n</think>\n\n{"kind": "all", "day": null}'
        with mock.patch("requests.post", return_value=_reply(content)):
            self.assertEqual(client.complete_json(MESSAGES, SCHEMA, "intent"), {"kind": "all", "day": None})

    def test_empty_content_after_think_returns_none(self):
        client = LlmClient("http://x/v1", "qwen", 60, reasoning_effort="low")
        with mock.patch("requests.post", return_value=_reply("<think>hmm</think>")):
            self.assertIsNone(client.complete_json(MESSAGES, SCHEMA, "intent"))


if __name__ == "__main__":
    unittest.main()
