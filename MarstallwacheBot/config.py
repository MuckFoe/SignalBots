"""Configuration for MarstallwacheBot, read once from the environment."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Mapping, Optional


class ConfigError(RuntimeError):
    """A required setting is missing or a value cannot be read."""


@dataclass(frozen=True)
class Config:
    festival_sheet_id: str
    operator_chat: str
    festival_keyword: str = "Marstallwache"
    google_token_file: str = "/secrets/marstallwache-google-token.json"
    festival_tz: str = "Europe/Berlin"
    plan_poll_minutes: int = 10
    llm_base_url: str = ""
    llm_model: str = ""
    llm_timeout_seconds: int = 60
    layout_reasoning: str = "low"
    layout_timeout_seconds: int = 900
    database_path: str = "marstallwache.db"


def _get(env: Mapping[str, str], key: str, default: str) -> str:
    value = (env.get(key) or "").strip()
    return value or default


def _required(env: Mapping[str, str], key: str) -> str:
    value = (env.get(key) or "").strip()
    if not value:
        raise ConfigError(f"{key} is required but not set (check the .env file)")
    return value


def _int(env: Mapping[str, str], key: str, default: int) -> int:
    raw = _get(env, key, str(default))
    try:
        return int(raw)
    except ValueError:
        raise ConfigError(f"{key} must be a whole number, got {raw!r}") from None


def load_config(env: Optional[Mapping[str, str]] = None) -> Config:
    env = os.environ if env is None else env
    d = Config
    return Config(
        festival_sheet_id=_required(env, "FESTIVAL_SHEET_ID"),
        operator_chat=_required(env, "OPERATOR_CHAT"),
        festival_keyword=_get(env, "FESTIVAL_KEYWORD", d.festival_keyword),
        google_token_file=_get(env, "GOOGLE_TOKEN_FILE", d.google_token_file),
        festival_tz=_get(env, "FESTIVAL_TZ", d.festival_tz),
        plan_poll_minutes=_int(env, "PLAN_POLL_MINUTES", d.plan_poll_minutes),
        llm_base_url=_get(env, "LLM_BASE_URL", d.llm_base_url),
        llm_model=_get(env, "LLM_MODEL", d.llm_model),
        llm_timeout_seconds=_int(env, "FESTIVAL_LLM_TIMEOUT_SECONDS", d.llm_timeout_seconds),
        layout_reasoning=_get(env, "FESTIVAL_LAYOUT_REASONING", d.layout_reasoning),
        layout_timeout_seconds=_int(env, "FESTIVAL_LAYOUT_TIMEOUT_SECONDS", d.layout_timeout_seconds),
        database_path=_get(env, "DATABASE_PATH", d.database_path),
    )
