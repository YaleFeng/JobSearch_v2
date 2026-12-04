"""Tests for the provider-neutral JD comparison mode."""

import json

from jobapply.comparison import JDAnalysisResponse, build_comparison_prompt, compare


def payload(score=2):
    return {
        "analysis": {
            "inferred_title": "Data Scientist",
            "inferred_company": "Example Corp",
            "scores": {
                "location_fit": score,
                "technical_capability": score,
                "production_engineering": score,
                "modeling_depth": score,
                "business_domain_fit": score,
                "role_scope_seniority": score,
            },
            "dimension_evidence": {
                "location_fit": "Toronto role",
                "technical_capability": "Python and SQL",
                "production_engineering": "Production pipelines",
                "modeling_depth": "Applied ML",
                "business_domain_fit": "Transferable domain",
                "role_scope_seniority": "Hands-on scope",
            },
            "requirements": [],
            "confidence": "high",
            "why_fit": "Strong Python and ETL alignment.",
        }
    }


class FakeProvider:
    def __init__(self, provider_name):
        self.provider_name = provider_name

    def generate(self, prompt, schema):
        assert "<job_description>" in prompt
        assert schema["additionalProperties"] is False
        return json.dumps(payload())


def test_analysis_computes_total_and_recommendation_locally():
    analysis = JDAnalysisResponse.model_validate(payload()).analysis
    assert analysis.score == 12
    assert analysis.recommendation == "Priority Apply"
    assert "score" not in JDAnalysisResponse.model_json_schema()["$defs"]["JDAnalysis"]["properties"]
    assert "recommendation" not in JDAnalysisResponse.model_json_schema()["$defs"]["JDAnalysis"]["properties"]


def test_comparison_prompt_keeps_profile_and_jd_in_data_boundaries():
    prompt = build_comparison_prompt("JD text", "Profile text")
    assert "<candidate_profile>\nProfile text\n</candidate_profile>" in prompt
    assert "<job_description>\nJD text\n</job_description>" in prompt
    assert "production_engineering" in prompt
    assert "preferred/nice-to-have items are always minor" in prompt


def test_compare_runs_same_number_of_repeats_for_each_provider(monkeypatch):
    for provider in ("openai", "gemini", "deepseek"):
        monkeypatch.setenv(f"{provider.upper()}_API_KEY", "test-key")

    def factory(name, api_key, model):
        assert api_key == "test-key"
        return FakeProvider(name)

    results, errors = compare(
        "JD text",
        "Profile text",
        ["openai", "gemini", "deepseek"],
        2,
        provider_factory=factory,
    )
    assert errors == []
    assert len(results) == 6
    assert {item["provider"] for item in results} == {"openai", "gemini", "deepseek"}
    assert all(item["score"] == 12 for item in results)


def test_compare_reports_missing_provider_key_without_exposing_others(monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    results, errors = compare(
        "JD text", "Profile text", ["deepseek"], 1, provider_factory=lambda *args: None
    )
    assert results == []
    assert errors[0]["provider"] == "deepseek"
    assert "DEEPSEEK_API_KEY" in errors[0]["error"]
