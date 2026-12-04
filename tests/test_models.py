"""Tests for validated scoring and deterministic recommendation thresholds."""

import pytest
from pydantic import ValidationError

from jobapply.models import (
    BenchmarkComparison,
    DimensionEvidence,
    FetchedJobDescription,
    RequirementAssessment,
    ScoreBreakdown,
    ScoredJob,
    ScreeningResponse,
)


def scores(total_pairs):
    return ScoreBreakdown(
        location_fit=total_pairs[0],
        technical_capability=total_pairs[1],
        production_engineering=total_pairs[2],
        modeling_depth=total_pairs[3],
        business_domain_fit=total_pairs[4],
        role_scope_seniority=total_pairs[5],
    )


def evidence():
    return DimensionEvidence(
        location_fit="Toronto hybrid",
        technical_capability="Python and SQL",
        production_engineering="Tested pipelines",
        modeling_depth="Applied machine learning",
        business_domain_fit="Transferable domain",
        role_scope_seniority="Hands-on role",
    )


def job_with_score(parts):
    return ScoredJob(
        title="Data Scientist",
        company="Example",
        scores=scores(parts),
        dimension_evidence=evidence(),
        requirements=[],
        confidence="high",
        why_fit="Relevant pipelines",
        url="https://www.linkedin.com/jobs/view/123",
        primary_work_type="analytics_modeling",
        benchmark_comparison=BenchmarkComparison(
            reference_job_id="1001",
            scope_similarity="moderate",
            shared_scope="Hands-on analytics",
            material_differences="Different domain",
        ),
    )


def test_all_six_interview_references_are_valid():
    for job_id in (
        "1001", "1002", "1003",
        "1004", "1005", "1006",
    ):
        benchmark = BenchmarkComparison(
            reference_job_id=job_id,
            scope_similarity="high",
            shared_scope="Core duties align",
            material_differences="Specific requirements differ",
        )
        assert benchmark.reference_job_id == job_id


def test_half_point_dimension_score_is_allowed_but_quarter_point_is_rejected():
    assert scores((2, 1.5, 1, 0.5, 2, 1)).total == 8
    with pytest.raises(ValidationError):
        scores((2, 1.25, 1, 0.5, 2, 1))


@pytest.mark.parametrize(
    ("parts", "score", "recommendation"),
    [
        ((2, 2, 2, 2, 2, 2), 12, "Priority Apply"),
        ((2, 2, 2, 2, 1, 1), 10, "Priority Apply"),
        ((2, 1, 1, 1, 1, 1), 7, "Apply"),
        ((2, 2, 1.5, 2, 1, 1), 9.5, "Apply"),
        ((2, 2, 1.5, 2, 2, 1), 10.5, "Priority Apply"),
        ((2, 1, 1, 1, 1, 0.5), 6.5, "Low Priority"),
        ((1, 1, 1, 1, 0, 0), 4, "Low Priority"),
        ((1, 1, 1, 0, 0, 0), 3, "Skip"),
    ],
)
def test_score_and_recommendation_are_computed(parts, score, recommendation):
    job = job_with_score(parts)
    assert job.score == score
    assert job.recommendation == recommendation


def test_dimension_rejects_out_of_range_score():
    with pytest.raises(ValidationError):
        scores((3, 0, 0, 0, 0, 0))


def test_schema_rejects_unknown_fields():
    payload = {
        "jobs": [
            {
                **job_with_score((1, 1, 1, 1, 1, 1)).model_dump(),
                "model_supplied_total": 12,
            }
        ]
    }
    with pytest.raises(ValidationError):
        ScreeningResponse.model_validate(payload)


def requirement(
    *, classification="mandatory", assessment="not_evidenced", severity="major"
):
    return RequirementAssessment(
        requirement="Five years of production experience",
        classification=classification,
        jd_evidence="Minimum five years required",
        candidate_assessment=assessment,
        candidate_evidence="Profile does not establish five years",
        severity=severity,
    )


def test_major_partial_gap_does_not_blanket_veto_balanced_priority():
    job = job_with_score((2, 2, 2, 2, 2, 2))
    job.requirements = [requirement()]
    assert job.score == 12
    assert job.hard_gate == "pass"
    assert job.recommendation == "Priority Apply"
    assert job.needs_review is False


def test_multiple_correlated_major_unknowns_do_not_double_penalize_fit():
    job = job_with_score((2, 2, 2, 2, 2, 2))
    job.requirements = [requirement() for _ in range(3)]
    assert job.major_gap_count == 3
    assert job.recommendation == "Priority Apply"


def test_major_explicit_conflict_caps_priority_at_apply():
    job = job_with_score((2, 2, 2, 2, 2, 2))
    job.requirements = [requirement(assessment="conflict")]
    assert job.hard_gate == "review"
    assert job.recommendation == "Apply"
    assert job.needs_review is True


def test_unknown_blocking_requirement_caps_priority_at_apply():
    job = job_with_score((2, 2, 2, 2, 2, 2))
    job.requirements = [requirement(severity="blocking")]
    assert job.hard_gate == "review"
    assert job.recommendation == "Apply"


def test_zero_dimension_prevents_spiky_ten_point_priority():
    job = job_with_score((2, 2, 2, 2, 2, 0))
    assert job.score == 10
    assert job.hard_gate == "pass"
    assert job.recommendation == "Apply"


def test_known_blocking_conflict_forces_skip():
    job = job_with_score((2, 2, 2, 2, 2, 2))
    job.requirements = [requirement(assessment="conflict", severity="blocking")]
    assert job.hard_gate == "fail"
    assert job.recommendation == "Skip"


def test_explicit_mandatory_phd_is_normalized_to_blocking():
    item = RequirementAssessment(
        requirement="Ph.D. in a quantitative field",
        classification="mandatory",
        jd_evidence="Ph.D. in Computer Science, Mathematics, or Physics.",
        candidate_assessment="conflict",
        candidate_evidence="Candidate has a master's degree, not a Ph.D.",
        severity="major",
    )
    job = job_with_score((2, 2, 2, 2, 2, 2))
    job.requirements = [item]
    assert item.severity == "blocking"
    assert job.hard_gate == "fail"
    assert job.recommendation == "Skip"


def test_noncredential_major_requirement_is_not_promoted_to_blocking():
    item = requirement()
    assert item.severity == "major"


def test_preferred_credential_remains_minor():
    item = RequirementAssessment(
        requirement="Ph.D. preferred",
        classification="preferred",
        jd_evidence="A Ph.D. is preferred.",
        candidate_assessment="not_evidenced",
        candidate_evidence="No Ph.D. is listed.",
        severity="major",
    )
    assert item.severity == "minor"


def test_preferred_gap_is_minor_and_does_not_gate():
    item = requirement(classification="preferred", severity="major")
    job = job_with_score((2, 2, 2, 2, 2, 2))
    job.requirements = [item]
    assert item.severity == "minor"
    assert job.hard_gate == "pass"
    assert job.recommendation == "Priority Apply"


def test_low_confidence_prevents_unattended_priority():
    job = job_with_score((2, 2, 2, 2, 2, 2))
    job.confidence = "low"
    assert job.needs_review is True
    assert job.recommendation == "Apply"


def test_major_not_evidenced_gap_normalizes_high_confidence_to_medium():
    job = ScoredJob(
        title="Senior Data Scientist",
        company="Example",
        scores=scores((2, 2, 1, 2, 2, 1)),
        dimension_evidence=evidence(),
        requirements=[requirement()],
        confidence="high",
        why_fit="Strong fit with an evidence gap",
        url="https://www.linkedin.com/jobs/view/123",
        primary_work_type="applied_ai_ml",
        benchmark_comparison=BenchmarkComparison(
            reference_job_id="1001",
            scope_similarity="high",
            shared_scope="Applied ML and analytics",
            material_differences="Specific tools differ",
        ),
    )
    assert job.confidence == "medium"
    assert job.hard_gate == "pass"
    assert job.recommendation == "Priority Apply"


def test_notion_record_preserves_half_point_scores():
    job = job_with_score((2, 1.5, 1, 0.5, 2, 1))
    record = job.notion_record()
    assert record["Fit Score"] == 8
    assert "technical_capability 1.5/2" in record["Fit Breakdown"]
    assert "modeling_depth 0.5/2" in record["Fit Breakdown"]
    assert "location_fit 2/2" in record["Fit Breakdown"]


def test_notion_record_includes_v2_gate_and_generated_risks():
    job = job_with_score((2, 2, 2, 2, 2, 2))
    job.requirements = [requirement()]
    record = job.notion_record()
    assert record["Fit Score"] == 12
    assert "production_engineering 2/2" in record["Fit Breakdown"]
    assert record["Hard Gate"] == "pass"
    assert record["Confidence"] == "high"
    assert record["Needs Review"] is False
    assert record["Rubric Version"] == "v2.14"
    assert "Benchmark Comparison" not in record
    assert "Five years" in record["Risk Flags"][0]


def test_fetched_jd_requires_complete_scoring_payload():
    with pytest.raises(ValidationError, match="require title"):
        FetchedJobDescription(
            url="https://www.linkedin.com/jobs/view/123",
            job_id="123",
            status="fetched",
            description="Responsibilities " + ("word " * 100),
            extraction_source="visible_dom",
        )


def test_failure_jd_cannot_carry_description():
    with pytest.raises(ValidationError, match="must not carry JD content"):
        FetchedJobDescription(
            url="https://www.linkedin.com/jobs/view/123",
            job_id="123",
            status="incomplete",
            description="leaked page text",
            reason_code="short_or_missing_jd",
        )


def test_job_id_must_match_url():
    with pytest.raises(ValidationError, match="must match"):
        FetchedJobDescription(
            url="https://www.linkedin.com/jobs/view/123",
            job_id="456",
            status="timeout",
            reason_code="page_load_timeout",
        )
