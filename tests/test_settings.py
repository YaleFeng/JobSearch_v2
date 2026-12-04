"""Settings tests never open .env; they operate on an isolated process environment."""

import pytest

from jobapply.settings import (
    DiscoverySettings,
    ProviderSettings,
    SettingsError,
    inject_workday_credentials,
)


def set_common(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("NOTION_TOKEN", "test-notion")
    monkeypatch.setenv("NOTION_DATABASE_ID", "test-db")


def test_discovery_defaults_to_openai_luna(monkeypatch):
    set_common(monkeypatch)
    settings = DiscoverySettings.from_environment()
    assert settings.llm_provider == "openai"
    assert settings.llm_model == "gpt-5.6-luna"


def test_selected_provider_requires_its_own_key(monkeypatch):
    set_common(monkeypatch)
    monkeypatch.setenv("LLM_PROVIDER", "deepseek")
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    with pytest.raises(SettingsError, match="DEEPSEEK_API_KEY"):
        DiscoverySettings.from_environment()


def test_application_provider_uses_shared_model_override(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("LLM_MODEL", "test-application-model")
    settings = ProviderSettings.from_environment("gemini")
    assert settings.name == "gemini"
    assert settings.model == "test-application-model"


def test_workday_yaml_credentials_are_ignored(monkeypatch):
    monkeypatch.setenv("WORKDAY_EMAIL", "env@example.com")
    monkeypatch.setenv("WORKDAY_PASSWORD", "env-password")
    config = {"login": {"email": "yaml@example.com", "password": "yaml-password", "city": "Toronto"}}
    result = inject_workday_credentials(config, require_password=True)
    assert result["login"] == {
        "email": "env@example.com",
        "password": "env-password",
        "city": "Toronto",
    }


def test_workday_password_optional_for_interactive_mode(monkeypatch):
    monkeypatch.setenv("WORKDAY_EMAIL", "env@example.com")
    monkeypatch.delenv("WORKDAY_PASSWORD", raising=False)
    result = inject_workday_credentials({"login": {}}, require_password=False)
    assert result["login"]["password"] == ""
