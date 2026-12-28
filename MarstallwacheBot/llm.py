"""Client for the local LLM (Ollama on the Mac mini) via its OpenAI-compatible API.

Privacy: talks only to ``base_url``; nothing goes to an outside AI service.
Fails open: any problem (timeout, HTTP error, bad JSON, missing required keys) gives ``None``.
Thinking is off by default (``reasoning_effort="none"``, fast, for intents); layout
detection uses its own client with thinking on (e.g. ``"low"``) and a longer timeout.
The JSON answer is read from ``message.content``; a ``reasoning`` field is ignored
and a leading ``<think>…</think>`` block in the content is stripped.
With thinking on, the schema goes into the system message instead of
``response_format`` (Ollama's MLX runner stalls when a json_schema grammar meets
thinking), and the JSON object is taken from the content (code fences and text
around it ignored); callers check the fields (layout.validate).
"""
from __future__ import annotations

import json
import logging
import re

logger = logging.getLogger(__name__)

_THINK = re.compile(r"^\s*<think>.*?</think>", re.DOTALL)
SCHEMA_PROMPT = "Answer with one JSON object only, matching this JSON schema exactly:\n"


def _with_schema(messages: list[dict], schema: dict) -> list[dict]:
    """The schema as text in the system message (thinking on: no grammar)."""
    note = SCHEMA_PROMPT + json.dumps(schema)
    if messages and messages[0].get("role") == "system":
        first = dict(messages[0], content=messages[0]["content"] + "\n\n" + note)
        return [first] + list(messages[1:])
    return [{"role": "system", "content": note}] + list(messages)


def _json_object_text(content: str) -> str:
    """From the first { to the last } (drops code fences and text around it)."""
    start, end = content.find("{"), content.rfind("}")
    return content[start:end + 1] if 0 <= start < end else content


class LlmClient:
    def __init__(self, base_url: str, model: str, timeout: float,
                 reasoning_effort: str | None = "none", temperature: float | None = None) -> None:
        """reasoning_effort: "none" = thinking off; "low"/"medium"/"high" = thinking on;
        None leaves the field out (the model's own default).
        temperature: None = 0 with thinking off; with thinking on 0.6 and top_p 0.95
        (Qwen's advice: greedy decoding while thinking can repeat itself endlessly)."""
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout
        self.reasoning_effort = reasoning_effort
        self.thinking = reasoning_effort not in (None, "none")
        if temperature is None:
            temperature = 0.6 if self.thinking else 0
        self.temperature = temperature

    def complete_json(self, messages: list[dict], schema: dict, name: str) -> dict | None:
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature,
        }
        if self.thinking:
            payload["messages"] = _with_schema(messages, schema)
            payload["top_p"] = 0.95
        else:
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": name, "schema": schema, "strict": True},
            }
        if self.reasoning_effort is not None:
            payload["reasoning_effort"] = self.reasoning_effort  # "none" = thinking off
        import requests  # imported here so modules load without it

        try:
            response = requests.post(f"{self.base_url}/chat/completions", json=payload, timeout=self.timeout)
            response.raise_for_status()
            content = response.json()["choices"][0]["message"]["content"]
            content = _THINK.sub("", content, count=1)
            if self.thinking:
                content = _json_object_text(content)
            result = json.loads(content)
        except Exception as exc:  # fail open
            logger.warning("LLM call failed: %s", exc)
            return None
        if not isinstance(result, dict):
            logger.warning("LLM reply is not a JSON object")
            return None
        missing = [key for key in schema.get("required", []) if key not in result]
        if missing:
            logger.warning("LLM reply misses required keys: %s", missing)
            return None
        return result
