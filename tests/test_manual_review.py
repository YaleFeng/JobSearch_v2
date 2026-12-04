import jobapply.manual_review as manual_review
from jobapply.manual_review import (
    ManualReviewService,
    ManualReviewError,
    ReviewResult,
    parse_notion_review,
)
from jobapply.models import DimensionEvidence, FetchedJobDescription, ScoreBreakdown, ScoredJob
from jobapply.review_ui import create_app


URL = "https://www.linkedin.com/jobs/view/123"


def notion_page(recommendation="Apply"):
    return {
        "properties": {
            "Url": {"url": URL + "?tracking=x"},
            "Title": {"title": [{"plain_text": "AI Engineer"}]},
            "Company": {"rich_text": [{"plain_text": "Example"}]},
            "Fit Score": {"number": 9},
            "Fit Breakdown": {
                "rich_text": [
                    {
                        "plain_text": (
                            "location_fit 2/2 | technical_capability 2/2 | "
                            "production_engineering 1/2 | modeling_depth 2/2 | "
                            "business_domain_fit 1/2 | role_scope_seniority 1/2"
                        )
                    }
                ]
            },
            "Recommendation": {"select": {"name": recommendation}},
            "Hard Gate": {"select": {"name": "Pass"}},
            "Confidence": {"select": {"name": "High"}},
            "Needs Review": {"checkbox": False},
            "Rubric Version": {"rich_text": [{"plain_text": "v2.2"}]},
            "Why Fit": {"rich_text": [{"plain_text": "Strong applied ML fit."}]},
            "Risk Flags": {"rich_text": [{"plain_text": "• Cloud depth\n• Seniority"}]},
        }
    }


def test_parse_existing_notion_review_for_ui():
    review = parse_notion_review(notion_page())
    assert review.url == URL
    assert review.score == 9
    assert review.scores["production_engineering"] == 1
    assert review.risk_flags == ["Cloud depth", "Seniority"]
    assert review.decision == "Apply — worth submitting"


def test_parse_half_point_notion_review_without_truncation():
    page = notion_page()
    page["properties"]["Fit Score"]["number"] = 8.5
    page["properties"]["Fit Breakdown"]["rich_text"][0]["plain_text"] = (
        "location_fit 2/2 | technical_capability 1.5/2 | "
        "production_engineering 1/2 | modeling_depth 0.5/2 | "
        "business_domain_fit 2/2 | role_scope_seniority 1.5/2"
    )
    review = parse_notion_review(page)
    assert review.score == 8.5
    assert review.scores["technical_capability"] == 1.5
    assert review.scores["modeling_depth"] == 0.5
    assert review.scores["role_scope_seniority"] == 1.5


def sample_result():
    return ReviewResult(
        source="notion",
        url=URL,
        title="AI Engineer",
        company="Example",
        score=9,
        recommendation="Apply",
        hard_gate="Pass",
        confidence="High",
        needs_review=False,
        rubric_version="v2.2",
        why_fit="Strong applied ML fit.",
        risk_flags=[],
        scores={"location_fit": 2},
        dimension_evidence={},
        requirements=[],
    )


class FakeService:
    def __init__(self, *, error=None):
        self.error = error
        self.urls = []

    def review(self, url):
        self.urls.append(url)
        if self.error:
            raise ManualReviewError(self.error)
        return sample_result()


def test_ui_posts_url_and_renders_existing_result():
    service = FakeService()
    client = create_app(service).test_client()
    response = client.post("/", data={"url": URL})
    assert response.status_code == 200
    assert service.urls == [URL]
    assert b"Existing Notion record" in response.data
    assert b"9/12" in response.data
    assert b"Apply" in response.data


def test_ui_renders_half_point_scores():
    class HalfPointService:
        def review(self, url):
            result = sample_result()
            return ReviewResult(
                **{
                    **result.__dict__,
                    "score": 8.5,
                    "scores": {"location_fit": 1.5},
                }
            )

    response = create_app(HalfPointService()).test_client().post("/", data={"url": URL})
    assert response.status_code == 200
    assert b"8.5/12" in response.data
    assert b"1.5/2" in response.data


def test_ui_renders_safe_workflow_error():
    client = create_app(FakeService(error="LinkedIn JD was not scored: expired")).test_client()
    response = client.post("/", data={"url": URL})
    assert response.status_code == 200
    assert b"Could not complete review" in response.data
    assert b"expired" in response.data


class FakeContext:
    def close(self):
        pass


class FakePlaywrightManager:
    def __enter__(self):
        return object()

    def __exit__(self, *args):
        pass


def scored_job():
    return ScoredJob(
        title="AI Engineer",
        company="Example",
        scores=ScoreBreakdown(
            location_fit=2,
            technical_capability=2,
            production_engineering=1,
            modeling_depth=2,
            business_domain_fit=1,
            role_scope_seniority=1,
        ),
        dimension_evidence=DimensionEvidence(
            location_fit="Toronto",
            technical_capability="Strong Python and ML",
            production_engineering="Some deployment depth",
            modeling_depth="Applied ML",
            business_domain_fit="Transferable",
            role_scope_seniority="Hands-on role",
        ),
        requirements=[],
        confidence="high",
        why_fit="Strong applied ML fit.",
        url=URL,
        primary_work_type="applied_ai_ml",
        benchmark_comparison={
            "reference_job_id": "1001",
            "scope_similarity": "high",
            "shared_scope": "Applied ML and AI",
            "material_differences": "Some deployment requirements differ",
        },
    )


def test_new_url_reuses_discovery_score_and_creates_notion_record(monkeypatch):
    settings = type(
        "Settings",
        (),
        {
            "notion_token": "notion",
            "notion_database_id": "database",
            "llm_provider": "openai",
            "llm_api_key": "key",
            "llm_model": "model",
        },
    )()
    notion = object()
    created = []
    fetch_options = []
    fetched = FetchedJobDescription(
        url=URL,
        job_id="123",
        status="fetched",
        title="AI Engineer",
        company="Example",
        location="Toronto",
        description="Responsibilities " + "Python SQL machine learning pipeline " * 50,
        extraction_source="visible_dom",
    )
    monkeypatch.setattr(manual_review, "NotionClient", lambda auth: notion)
    monkeypatch.setattr(manual_review, "create_provider", lambda *args: object())
    monkeypatch.setattr(manual_review, "find_notion_review", lambda *args: None)
    monkeypatch.setattr(manual_review, "validate_job_schema", lambda *args: {})
    monkeypatch.setattr(manual_review, "load_job_preferences", lambda: object())
    monkeypatch.setattr(manual_review, "sync_playwright", lambda: FakePlaywrightManager())
    monkeypatch.setattr(manual_review, "cleanup_invalid_profile_locks", lambda: [])
    monkeypatch.setattr(
        manual_review, "launch_persistent_browser", lambda *args, **kwargs: FakeContext()
    )
    monkeypatch.setattr(
        manual_review,
        "fetch_linkedin_jd",
        lambda *args, **kwargs: fetch_options.append(kwargs) or fetched,
    )
    monkeypatch.setattr(manual_review, "_candidate_profile", lambda: "Candidate profile")
    monkeypatch.setattr(manual_review, "score_job", lambda *args: scored_job())
    monkeypatch.setattr(manual_review, "apply_employer_policy", lambda job, prefs: job)
    monkeypatch.setattr(
        manual_review, "create_job", lambda *args: created.append(args[2])
    )

    result = ManualReviewService(settings, headed_browser=True).review(URL + "?tracking=x")

    assert result.source == "created"
    assert result.score == 9
    assert result.recommendation == "Apply"
    assert created[0]["Url"] == URL
    assert created[0]["Recommendation"] == "Apply"
    assert fetch_options == [{"interactive_wait_ms": 300_000}]
