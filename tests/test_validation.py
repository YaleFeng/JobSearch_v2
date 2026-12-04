"""Tests for blinded score validation and Notion assessment parsing."""

import json

import pytest

from jobapply.validation import (
    AdjudicationResponse,
    IndependentReviewResponse,
    build_adjudication_prompt,
    build_blind_prompt,
    parse_notion_assessment,
    sanitize_email_source,
    validate_with_provider,
)


URL = "https://www.linkedin.com/jobs/view/123"


def assessment():
    return {
        "url": URL,
        "title": "AI Engineer",
        "company": "Example",
        "score": 10,
        "recommendation": "Priority Apply",
        "why_fit": "Strong Python overlap",
        "risk_flags": "",
    }


def blind_payload():
    return {
        "jobs": [
            {
                "url": URL,
                "scores": {
                    "location_fit": 2,
                    "technical_capability": 2,
                    "production_engineering": 2,
                    "modeling_depth": 2,
                    "business_domain_fit": 1,
                    "role_scope_seniority": 2,
                },
                "dimension_evidence": {
                    "location_fit": "Toronto role",
                    "technical_capability": "Python overlap",
                    "production_engineering": "Pipeline overlap",
                    "modeling_depth": "Applied AI",
                    "business_domain_fit": "Transferable domain",
                    "role_scope_seniority": "Hands-on role",
                },
                "requirements": [],
                "confidence": "high",
                "why_fit": "Applied AI and pipeline overlap",
            }
        ]
    }


def adjudication_payload():
    return {
        "jobs": [
            {
                "url": URL,
                "agreement": "agree",
                "recommended_score": 11,
                "explanation": "The one-point difference is immaterial.",
                "current_reasoning_issues": [],
            }
        ]
    }


class FakeProvider:
    def __init__(self):
        self.calls = []

    def generate(self, prompt, schema):
        self.calls.append((prompt, schema))
        return json.dumps(blind_payload() if len(self.calls) == 1 else adjudication_payload())


def test_validate_uses_blind_call_before_adjudication():
    provider = FakeProvider()
    results = validate_with_provider(provider, "JD", "Profile", [assessment()])
    assert len(provider.calls) == 2
    assert "existing_openai_assessments" not in provider.calls[0][0]
    assert "existing_openai_assessments" in provider.calls[1][0]
    assert results[0]["independent_score"] == 11
    assert results[0]["score_delta"] == 1
    assert results[0]["agreement"] == "agree"
    assert results[0]["independent_hard_gate"] == "pass"


def test_sanitize_email_removes_email_and_non_job_url():
    text = f"person@example.com {URL}?tracking=x https://unsubscribe.example/x"
    sanitized = sanitize_email_source(text, [URL])
    assert "person@example.com" not in sanitized
    assert "unsubscribe.example" not in sanitized
    assert URL in sanitized


def test_parse_notion_assessment():
    page = {
        "properties": {
            "Url": {"url": URL + "?tracking=x"},
            "Title": {"title": [{"plain_text": "AI Engineer"}]},
            "Company": {"rich_text": [{"plain_text": "Example"}]},
            "Fit Score": {"number": 10},
            "Recommendation": {"select": {"name": "Priority Apply"}},
            "Why Fit": {"rich_text": [{"plain_text": "Strong fit"}]},
            "Risk Flags": {"rich_text": []},
        }
    }
    parsed = parse_notion_assessment(page)
    assert parsed["url"] == URL
    assert parsed["score"] == 10
    assert parsed["company"] == "Example"


def test_parse_fractional_notion_assessment_without_truncation():
    page = {
        "properties": {
            "Url": {"url": URL},
            "Title": {"title": [{"plain_text": "AI Engineer"}]},
            "Company": {"rich_text": [{"plain_text": "Example"}]},
            "Fit Score": {"number": 9.5},
            "Recommendation": {"select": {"name": "Apply"}},
        }
    }
    assert parse_notion_assessment(page)["score"] == 9.5


def test_response_schemas_are_strict():
    assert IndependentReviewResponse.model_json_schema()["additionalProperties"] is False
    assert AdjudicationResponse.model_json_schema()["additionalProperties"] is False


def test_blind_prompt_excludes_current_score_and_adjudication_includes_it():
    blind = build_blind_prompt("JD", "Profile", [assessment()])
    adjudication = build_adjudication_prompt(
        "JD",
        "Profile",
        [assessment()],
        {URL: IndependentReviewResponse.model_validate(blind_payload()).jobs[0]},
    )
    assert "Strong Python overlap" not in blind
    assert '"score": 10' in adjudication


def test_validation_rejects_missing_job():
    class EmptyProvider:
        def generate(self, prompt, schema):
            return '{"jobs": []}'

    with pytest.raises(ValueError, match="omitted"):
        validate_with_provider(EmptyProvider(), "JD", "Profile", [assessment()])
