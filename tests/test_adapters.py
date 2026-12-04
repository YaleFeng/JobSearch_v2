from pathlib import Path

from jobapply.adapters import AdapterRuntime, adapter_type_for_url, create_adapter
from jobapply.adapters.workday import WorkdayAdapter


def test_registry_selects_workday_and_rejects_unsupported_ats():
    assert adapter_type_for_url(
        "https://example.wd3.myworkdayjobs.com/en-US/job/123"
    ) is WorkdayAdapter
    assert adapter_type_for_url("https://boards.greenhouse.io/example/jobs/123") is None


def test_workday_adapter_injects_credentials_without_mutating_base_config(monkeypatch):
    monkeypatch.setenv("WORKDAY_EMAIL", "candidate@example.com")
    monkeypatch.setenv("WORKDAY_PASSWORD", "secret")
    config = {"login": {"first_name": "Alex", "last_name": "Example"}}
    runtime = AdapterRuntime(
        config=config,
        provider=object(),
        pause=lambda message: None,
        screenshot_dir=Path("screenshots"),
        require_password=True,
    )

    adapter = create_adapter(
        "https://example.wd3.myworkdayjobs.com/en-US/job/123", runtime
    )

    assert isinstance(adapter, WorkdayAdapter)
    assert adapter.runtime.config["login"]["email"] == "candidate@example.com"
    assert adapter.runtime.config["login"]["password"] == "secret"
    assert "email" not in config["login"]
