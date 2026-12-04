"""Discovery orchestration tests with Gmail, browser, LLM, and Notion fully isolated."""

from types import SimpleNamespace

import googleapiclient.discovery

from jobapply import discovery
from jobapply.discovery_state import load_state
from jobapply.models import (
    BenchmarkComparison,
    DimensionEvidence,
    FetchedJobDescription,
    ScoreBreakdown,
    ScoredJob,
)


URL = "https://www.linkedin.com/jobs/view/123"


class FakeContext:
    def close(self):
        pass


class FakeChromium:
    def launch_persistent_context(self, path, headless):
        return FakeContext()


class FakePlaywright:
    chromium = FakeChromium()


class FakePlaywrightManager:
    def __enter__(self):
        return FakePlaywright()

    def __exit__(self, *args):
        pass


def settings():
    return SimpleNamespace(
        llm_provider="openai",
        llm_api_key="test-key",
        llm_model="test-model",
        notion_token="test-notion",
        notion_database_id="test-db",
        gmail_credentials_path="credentials.json",
        gmail_token_path="token.json",
        gmail_label="Job",
    )


def install_common(monkeypatch, tmp_path):
    monkeypatch.setattr(discovery.DiscoverySettings, "from_environment", lambda: settings())
    monkeypatch.setattr(discovery, "NotionClient", lambda auth: object())
    monkeypatch.setattr(discovery, "authenticate_gmail", lambda *args: object())
    monkeypatch.setattr(googleapiclient.discovery, "build", lambda *args, **kwargs: object())
    monkeypatch.setattr(discovery, "get_label_id", lambda *args: "label-id")
    monkeypatch.setattr(
        discovery,
        "get_messages",
        lambda *args: [discovery.GmailMessage("message-1", f"New job: {URL}")],
    )
    monkeypatch.setattr(discovery, "fetch_all_job_urls", lambda *args: [])
    monkeypatch.setattr(discovery, "validate_job_schema", lambda *args: {})
    monkeypatch.setattr(discovery, "get_candidate_profile", lambda: "Candidate Profile")
    monkeypatch.setattr(discovery, "create_provider", lambda *args: object())
    monkeypatch.setattr(discovery, "sync_playwright", lambda: FakePlaywrightManager())
    monkeypatch.setattr(discovery, "cleanup_invalid_profile_locks", lambda: [])
    monkeypatch.setattr(discovery, "STATE_PATH", tmp_path / "state.json")
    monkeypatch.setattr(discovery, "DISCOVERY_REPORT_PATH", tmp_path / "discovery-stats.xlsx")


def fetched():
    return FetchedJobDescription(
        url=URL,
        job_id="123",
        status="fetched",
        title="Data Scientist",
        company="Example",
        location="Toronto",
        description="Responsibilities " + ("Python SQL machine learning pipeline " * 50),
        extraction_source="visible_dom",
    )


def scored():
    return ScoredJob(
        title="Data Scientist",
        company="Example",
        scores=ScoreBreakdown(
            location_fit=2,
            technical_capability=2,
            production_engineering=2,
            modeling_depth=1,
            business_domain_fit=1,
            role_scope_seniority=1,
        ),
        dimension_evidence=DimensionEvidence(
            location_fit="Toronto",
            technical_capability="Python",
            production_engineering="Pipelines",
            modeling_depth="Applied ML",
            business_domain_fit="Transferable",
            role_scope_seniority="Hands-on",
        ),
        requirements=[],
        confidence="high",
        why_fit="Strong pipeline overlap",
        url=URL,
        primary_work_type="analytics_modeling",
        benchmark_comparison=BenchmarkComparison(
            reference_job_id="1001",
            scope_similarity="moderate",
            shared_scope="Hands-on analytics",
            material_differences="Different domain",
        ),
    )


def run(**overrides):
    kwargs = dict(
        max_emails=10,
        dry_run=False,
        reprocess=False,
        headed=False,
        fetch_only=False,
        match=None,
        retry_failed_fetches=False,
        show_details=False,
        direct_urls=None,
    )
    kwargs.update(overrides)
    return discovery.run_discovery(**kwargs)


def test_incomplete_fetch_never_calls_llm_or_notion(monkeypatch, tmp_path):
    install_common(monkeypatch, tmp_path)
    monkeypatch.setattr(
        discovery,
        "fetch_linkedin_jd",
        lambda *args: FetchedJobDescription(
            url=URL,
            job_id="123",
            status="incomplete",
            reason_code="short_or_missing_jd",
        ),
    )
    monkeypatch.setattr(
        discovery, "score_job", lambda *args: (_ for _ in ()).throw(AssertionError("LLM called"))
    )
    monkeypatch.setattr(
        discovery, "create_job", lambda *args: (_ for _ in ()).throw(AssertionError("Notion wrote"))
    )
    assert run() == 0
    assert load_state(discovery.STATE_PATH)["jobs"]["123"]["status"] == "incomplete"


def test_verified_jd_is_scored_and_saved_at_url_level(monkeypatch, tmp_path):
    install_common(monkeypatch, tmp_path)
    monkeypatch.setattr(discovery, "fetch_linkedin_jd", lambda *args: fetched())
    calls = {"score": 0, "notion": 0}

    def fake_score(*args):
        calls["score"] += 1
        return scored()

    def fake_create(*args):
        calls["notion"] += 1

    monkeypatch.setattr(discovery, "score_job", fake_score)
    monkeypatch.setattr(discovery, "create_job", fake_create)
    assert run() == 0
    assert calls == {"score": 1, "notion": 1}
    record = load_state(discovery.STATE_PATH)["jobs"]["123"]
    assert record["status"] == "saved"
    assert record["source_message_id"] == "message-1"


def test_fetch_only_never_creates_provider_or_durable_state(monkeypatch, tmp_path):
    install_common(monkeypatch, tmp_path)
    monkeypatch.setattr(discovery, "fetch_linkedin_jd", lambda *args: fetched())
    monkeypatch.setattr(
        discovery,
        "create_provider",
        lambda *args: (_ for _ in ()).throw(AssertionError("provider created")),
    )
    monkeypatch.setattr(
        discovery, "score_job", lambda *args: (_ for _ in ()).throw(AssertionError("LLM called"))
    )
    assert run(fetch_only=True) == 0
    assert not discovery.STATE_PATH.exists()


def test_dry_run_scores_but_does_not_write_notion_or_state(monkeypatch, tmp_path):
    install_common(monkeypatch, tmp_path)
    monkeypatch.setattr(discovery, "fetch_linkedin_jd", lambda *args: fetched())
    monkeypatch.setattr(discovery, "score_job", lambda *args: scored())
    monkeypatch.setattr(
        discovery, "create_job", lambda *args: (_ for _ in ()).throw(AssertionError("Notion wrote"))
    )
    assert run(dry_run=True) == 0
    assert not discovery.STATE_PATH.exists()


def test_show_details_prints_jd_and_dimension_scores(monkeypatch, tmp_path, capsys):
    install_common(monkeypatch, tmp_path)
    monkeypatch.setattr(discovery, "fetch_linkedin_jd", lambda *args: fetched())
    monkeypatch.setattr(discovery, "score_job", lambda *args: scored())
    monkeypatch.setattr(discovery, "create_job", lambda *args: None)
    assert run(dry_run=True, show_details=True) == 0
    output = capsys.readouterr().out
    assert "--- VERIFIED FULL JD ---" in output
    assert "Python SQL machine learning pipeline" in output
    assert "technical_capability: 2/2" in output
    assert "total: 9/12" in output
    assert "why_fit: Strong pipeline overlap" in output


def test_direct_url_bypasses_gmail_and_can_dry_run_existing_notion_url(
    monkeypatch, tmp_path
):
    install_common(monkeypatch, tmp_path)
    monkeypatch.setattr(
        discovery,
        "authenticate_gmail",
        lambda *args: (_ for _ in ()).throw(AssertionError("Gmail accessed")),
    )
    monkeypatch.setattr(discovery, "fetch_all_job_urls", lambda *args: [URL])
    monkeypatch.setattr(discovery, "fetch_linkedin_jd", lambda *args: fetched())
    calls = {"score": 0}

    def fake_score(*args):
        calls["score"] += 1
        return scored()

    monkeypatch.setattr(discovery, "score_job", fake_score)
    assert run(dry_run=True, direct_urls=[URL]) == 0
    assert calls["score"] == 1
