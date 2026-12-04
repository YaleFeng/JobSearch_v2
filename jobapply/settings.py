"""Environment-backed settings.

Secrets live in ``.env`` and are loaded by CLI entrypoints.  This module never opens
that file directly; it only reads the current process environment.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


DEFAULT_MODELS = {
    "openai": "gpt-5.6-luna",
    "gemini": "gemini-3.1-flash-lite",
    "deepseek": "deepseek-v4-flash",
}

PROVIDER_KEY_NAMES = {
    "openai": "OPENAI_API_KEY",
    "gemini": "GEMINI_API_KEY",
    "deepseek": "DEEPSEEK_API_KEY",
}

PROVIDER_MODEL_KEY_NAMES = {
    "openai": "OPENAI_MODEL",
    "gemini": "GEMINI_MODEL",
    "deepseek": "DEEPSEEK_MODEL",
}


class SettingsError(ValueError):
    """Raised when required runtime configuration is absent or invalid."""


@dataclass(frozen=True)
class ProviderSettings:
    """One provider's credentials and model, without unrelated app settings."""

    name: str
    model: str
    api_key: str

    @classmethod
    def from_environment(cls, name: str) -> "ProviderSettings":
        normalized = name.strip().lower()
        if normalized not in DEFAULT_MODELS:
            supported = ", ".join(sorted(DEFAULT_MODELS))
            raise SettingsError(f"Unsupported provider {name!r}; choose {supported}")
        model_key = PROVIDER_MODEL_KEY_NAMES[normalized]
        return cls(
            name=normalized,
            model=(
                os.getenv("LLM_MODEL")
                or os.getenv(model_key)
                or DEFAULT_MODELS[normalized]
            ).strip(),
            api_key=_required(PROVIDER_KEY_NAMES[normalized]),
        )


def _required(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise SettingsError(f"Missing required environment variable: {name}")
    return value


@dataclass(frozen=True)
class DiscoverySettings:
    llm_provider: str
    llm_model: str
    llm_api_key: str
    notion_token: str
    notion_database_id: str
    gmail_credentials_path: Path
    gmail_token_path: Path
    gmail_label: str

    @classmethod
    def from_environment(cls) -> "DiscoverySettings":
        provider = os.getenv("LLM_PROVIDER", "openai").strip().lower()
        if provider not in DEFAULT_MODELS:
            supported = ", ".join(sorted(DEFAULT_MODELS))
            raise SettingsError(f"Unsupported LLM_PROVIDER {provider!r}; choose {supported}")
        key_name = PROVIDER_KEY_NAMES[provider]
        return cls(
            llm_provider=provider,
            llm_model=(os.getenv("LLM_MODEL") or DEFAULT_MODELS[provider]).strip(),
            llm_api_key=_required(key_name),
            notion_token=_required("NOTION_TOKEN"),
            notion_database_id=_required("NOTION_DATABASE_ID"),
            gmail_credentials_path=Path(
                os.getenv("GMAIL_CREDENTIALS_PATH", "utils/credentials.json")
            ),
            gmail_token_path=Path(os.getenv("GMAIL_TOKEN_PATH", "utils/token.json")),
            gmail_label=os.getenv("GMAIL_LABEL_NAME", "Job").strip() or "Job",
        )


@dataclass(frozen=True)
class LookupSettings:
    """Only the read-only Gmail and Notion settings needed by check_job.py."""

    notion_token: str
    notion_database_id: str
    gmail_credentials_path: Path
    gmail_token_path: Path
    gmail_label: str

    @classmethod
    def from_environment(cls) -> "LookupSettings":
        return cls(
            notion_token=_required("NOTION_TOKEN"),
            notion_database_id=_required("NOTION_DATABASE_ID"),
            gmail_credentials_path=Path(
                os.getenv("GMAIL_CREDENTIALS_PATH", "utils/credentials.json")
            ),
            gmail_token_path=Path(os.getenv("GMAIL_TOKEN_PATH", "utils/token.json")),
            gmail_label=os.getenv("GMAIL_LABEL_NAME", "Job").strip() or "Job",
        )


def inject_workday_credentials(config: dict, *, require_password: bool) -> dict:
    """Return a copy of application config with Workday secrets from the environment.

    The populated YAML remains the source of identity/profile data, but its legacy
    email/password values are deliberately ignored.
    """
    result = dict(config or {})
    login = dict(result.get("login") or {})
    login["email"] = _required("WORKDAY_EMAIL")
    password = os.getenv("WORKDAY_PASSWORD", "").strip()
    if require_password and not password:
        raise SettingsError("Missing required environment variable: WORKDAY_PASSWORD")
    login["password"] = password
    result["login"] = login
    return result
