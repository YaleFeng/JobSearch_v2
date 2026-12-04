"""Deterministic employer preference tests."""

from jobapply.models import BenchmarkComparison, DimensionEvidence, ScoreBreakdown, ScoredJob
from jobapply.preferences import (
    JobPreferences,
    apply_employer_policy,
    load_job_preferences,
)


def _job(company="Deloitte Canada"):
    return ScoredJob(
        title="Data Scientist",
        company=company,
        scores=ScoreBreakdown(
            location_fit=2,
            technical_capability=2,
            production_engineering=2,
            modeling_depth=2,
            business_domain_fit=1,
            role_scope_seniority=1,
        ),
        dimension_evidence=DimensionEvidence(
            location_fit="Toronto",
            technical_capability="Python and SQL",
            production_engineering="Data pipelines",
            modeling_depth="Applied ML",
            business_domain_fit="Transferable",
            role_scope_seniority="Hands-on role",
        ),
        requirements=[],
        confidence="high",
        why_fit="Strong technical fit",
        url="https://www.linkedin.com/jobs/view/123",
        primary_work_type="analytics_modeling",
        benchmark_comparison=BenchmarkComparison(
            reference_job_id="1001",
            scope_similarity="moderate",
            shared_scope="Hands-on analytics",
            material_differences="Different industry",
        ),
    )


def _preferences():
    return JobPreferences(
        employer_recommendation_caps={"Deloitte": "Low Priority"},
        employer_policy_notes={
            "Deloitte": "Known application-account access issue; do not auto-apply."
        },
    )


def test_deloitte_cap_preserves_fit_score_but_lowers_recommendation():
    job = apply_employer_policy(_job(), _preferences())
    assert job.score == 10
    assert job.recommendation == "Low Priority"
    assert any("application-account access issue" in flag for flag in job.risk_flags)
    assert job.notion_record()["Recommendation"] == "Low Priority"
    assert "_employer_recommendation_cap" not in ScoredJob.model_json_schema().get(
        "properties", {}
    )


def test_employer_matching_is_case_insensitive_and_policy_blocks_priority_queue():
    preferences = _preferences()
    assert preferences.cap_for("DELOITTE consulting") == "Low Priority"
    assert preferences.allows_priority_application("Deloitte Canada") is False
    assert preferences.allows_application_queue("Deloitte Canada") is False
    assert preferences.allows_priority_application("BMO") is True
    assert preferences.allows_application_queue("BMO") is True


def test_apply_cap_is_allowed_in_broadened_application_queue():
    preferences = JobPreferences(employer_recommendation_caps={"Example": "Apply"})
    assert preferences.allows_priority_application("Example Inc") is False
    assert preferences.allows_application_queue("Example Inc") is True


def test_cap_never_increases_an_existing_lower_recommendation():
    preferences = JobPreferences(
        employer_recommendation_caps={"Example": "Apply"}
    )
    assert preferences.adjusted_recommendation("Example Inc", "Skip") == "Skip"


def test_optional_preferences_file_defaults_to_no_overrides(tmp_path):
    preferences = load_job_preferences(tmp_path / "missing.yaml")
    assert preferences.employer_recommendation_caps == {}
