"""Tests for model-independent URL extraction and output validation."""

import json

import pytest
from pydantic import ValidationError

from jobapply.scoring import (
    SCORING_RUBRIC,
    build_verified_jd_prompt,
    canonicalize_linkedin_url,
    canadian_work_authorization_policy,
    extract_linkedin_urls,
    preferred_location_policy,
    resolved_job_location,
    score_job,
    score_jobs,
)
from jobapply.models import FetchedJobDescription


class FakeProvider:
    def __init__(self, payload):
        self.payload = payload
        self.schema = None

    def generate(self, prompt, schema):
        self.schema = schema
        return json.dumps(self.payload)


def result(url):
    return {
        "title": "Data Scientist",
        "company": "Example",
        "scores": {
            "location_fit": 2,
            "technical_capability": 2,
            "production_engineering": 2,
            "modeling_depth": 1,
            "business_domain_fit": 1,
            "role_scope_seniority": 2,
        },
        "dimension_evidence": {
            "location_fit": "Toronto role",
            "technical_capability": "Python overlap",
            "production_engineering": "Pipeline overlap",
            "modeling_depth": "Applied ML",
            "business_domain_fit": "Transferable domain",
            "role_scope_seniority": "Hands-on scope",
        },
        "requirements": [],
        "primary_work_type": "analytics_modeling",
        "benchmark_comparison": {
            "reference_job_id": "1001",
            "scope_similarity": "moderate",
            "shared_scope": "Hands-on analytics and Python work",
            "material_differences": "Different business domain and ownership depth",
        },
        "confidence": "high",
        "why_fit": "Strong ETL overlap",
        "url": url,
    }


def test_canonicalize_linkedin_tracking_url():
    raw = "https://ca.linkedin.com/jobs/view/12345?trackingId=abc"
    assert canonicalize_linkedin_url(raw) == "https://www.linkedin.com/jobs/view/12345"


def test_extract_urls_deduplicates_canonical_job_ids():
    body = (
        "https://www.linkedin.com/jobs/view/123?x=1 "
        "https://ca.linkedin.com/jobs/view/123?x=2 "
        "https://www.linkedin.com/jobs/view/456"
    )
    assert extract_linkedin_urls(body) == [
        "https://www.linkedin.com/jobs/view/123",
        "https://www.linkedin.com/jobs/view/456",
    ]


def test_score_jobs_rejects_hallucinated_url_and_duplicate():
    allowed = "https://www.linkedin.com/jobs/view/123"
    provider = FakeProvider(
        {"jobs": [result(allowed + "?tracking=x"), result(allowed), result("https://evil.test/1")]}
    )
    jobs = score_jobs(provider, "email", [allowed], "profile")
    assert [job.url for job in jobs] == [allowed]
    assert jobs[0].score == 10
    assert provider.schema["additionalProperties"] is False


def test_rubric_reflects_current_applied_ai_profile_and_hard_constraints():
    assert "rubric version v2.14" in SCORING_RUBRIC
    assert "workflow_automation" in SCORING_RUBRIC
    assert "LinkedIn job 1001" in SCORING_RUBRIC
    assert "LinkedIn job 1002" in SCORING_RUBRIC
    assert "LinkedIn job 1003" in SCORING_RUBRIC
    assert "LinkedIn job 1004" in SCORING_RUBRIC
    assert "LinkedIn job 1005" in SCORING_RUBRIC
    assert "LinkedIn job 1006" in SCORING_RUBRIC
    assert "reporting_engineering" in SCORING_RUBRIC
    assert "reference_job_id" in SCORING_RUBRIC
    assert "0.5-point increments only" in SCORING_RUBRIC
    assert "1.5 = strong overlap with one bounded gap" in SCORING_RUBRIC
    assert "A data model or KPI data mart is data engineering" in SCORING_RUBRIC
    assert "LinkedIn job 1007" in SCORING_RUBRIC
    assert "LinkedIn job 1008" in SCORING_RUBRIC
    assert "LinkedIn job 1009" in SCORING_RUBRIC
    assert "LinkedIn job 1010" in SCORING_RUBRIC
    assert "SAS-dominant" in SCORING_RUBRIC
    assert "Do not add benchmark points" in SCORING_RUBRIC
    assert "authorization to work for employers in Canada" in SCORING_RUBRIC
    assert "Markham" in SCORING_RUBRIC
    assert "Canada-remote/Ontario-remote" in SCORING_RUBRIC
    assert "RAG/embeddings" in SCORING_RUBRIC
    assert "healthcare/medical AI" in SCORING_RUBRIC
    assert "student-only" in SCORING_RUBRIC
    assert "not_evidenced" in SCORING_RUBRIC
    assert "fixed-term work are eligible" in SCORING_RUBRIC
    assert "production_engineering" in SCORING_RUBRIC
    assert "role_scope_seniority" in SCORING_RUBRIC
    assert "not automatically a hard mandatory requirement" in SCORING_RUBRIC


def fetched_job():
    return FetchedJobDescription(
        url="https://www.linkedin.com/jobs/view/123",
        job_id="123",
        status="fetched",
        title="Authoritative Title",
        company="Authoritative Company",
        location="Toronto, ON",
        employment_type="Contract",
        description=(
            "Responsibilities: build Python and SQL machine learning pipelines. "
            + "Qualifications: ten years of experience and strong AWS skills. " * 20
        ),
        extraction_source="visible_dom",
    )


def test_verified_prompt_contains_full_jd_and_no_email_summary_block():
    prompt = build_verified_jd_prompt(fetched_job(), "Candidate Profile")
    assert "ten years of experience" in prompt
    assert "<verified_full_job_description>" in prompt
    assert "<email_content>" not in prompt
    assert "extract requirements" in prompt
    assert "benchmark_comparison" in prompt
    assert "primary_work_type" in prompt
    assert "hard gate" in prompt


def test_score_job_requires_one_result_and_uses_page_identity():
    job = fetched_job()
    provider = FakeProvider({"jobs": [result(job.url)]})
    scored = score_job(provider, job, "profile")
    assert scored.title == "Authoritative Title"
    assert scored.company == "Authoritative Company"
    assert scored.url == job.url


def test_benchmark_similarity_does_not_raise_score_or_bypass_gate():
    source = fetched_job()
    payload = result(source.url)
    payload["scores"] = {
        "location_fit": 2,
        "technical_capability": 1,
        "production_engineering": 1,
        "modeling_depth": 1,
        "business_domain_fit": 1,
        "role_scope_seniority": 1,
    }
    payload["benchmark_comparison"]["scope_similarity"] = "high"
    scored = score_job(FakeProvider({"jobs": [payload]}), source, "profile")
    assert scored.score == 7
    assert scored.recommendation == "Apply"


@pytest.mark.parametrize(("location_fit", "expected_score"), [(1, 6), (2, 7)])
def test_reporting_dominant_role_cannot_receive_priority_from_unused_modeling_skills(
    location_fit, expected_score
):
    source = fetched_job().model_copy(
        update={"location": None if location_fit == 1 else "Toronto, ON"}
    )
    payload = result(source.url)
    payload["primary_work_type"] = "bi_reporting"
    payload["scores"] = {
        "location_fit": location_fit,
        "technical_capability": 2,
        "production_engineering": 1,
        "modeling_depth": 2,
        "business_domain_fit": 2,
        "role_scope_seniority": 2,
    }
    scored = score_job(FakeProvider({"jobs": [payload]}), source, "profile")
    assert scored.score == expected_score
    assert scored.scores.modeling_depth == 0
    assert scored.scores.role_scope_seniority == 0
    assert scored.recommendation == "Low Priority"
    assert any("recurring BI reporting" in flag for flag in scored.risk_flags)


def test_code_heavy_risk_reporting_is_engineering_not_bi():
    source = fetched_job().model_copy(update={
        "title": "Manager, Risk Report Development",
        "description": (
            "Migrate a portfolio of risk reports from SAS to Python. The role focuses "
            "on code development and code review using GitHub. Execute scheduled "
            "reporting production processes, optimize existing code and automate "
            "risk reporting. Use AI-assisted coding tools for developer productivity."
        ),
    })
    payload = result(source.url)
    payload["primary_work_type"] = "bi_reporting"
    payload["scores"].update(
        location_fit=2, technical_capability=2, production_engineering=2,
        modeling_depth=1, business_domain_fit=2, role_scope_seniority=1,
    )
    scored = score_job(FakeProvider({"jobs": [payload]}), source, "profile")
    assert scored.primary_work_type == "reporting_engineering"
    assert scored.scores.production_engineering == 2
    assert scored.scores.modeling_depth == 0
    assert scored.scores.role_scope_seniority == 1
    assert scored.recommendation == "Apply"


def test_new_credit_scorecard_development_is_not_monitoring_only():
    source = fetched_job().model_copy(update={
        "title": "Senior Data Scientist, Credit Scorecards",
        "description": (
            "Own full-cycle scorecard design and model development for credit decisions. "
            "Deploy new models, monitor their performance, and build customer segmentation."
        ),
    })
    payload = result(source.url)
    payload["primary_work_type"] = "model_monitoring"
    payload["scores"] = {key: 2 for key in payload["scores"]}
    scored = score_job(FakeProvider({"jobs": [payload]}), source, "profile")
    assert scored.primary_work_type == "analytics_modeling"
    assert scored.scores.modeling_depth == 2
    assert scored.scores.role_scope_seniority == 2
    assert scored.recommendation == "Priority Apply"


def test_oakville_ontario_is_gta_local_for_location_scoring():
    source = fetched_job().model_copy(update={"location": "Oakville, Ontario, Canada"})
    payload = result(source.url)
    payload["scores"]["location_fit"] = 1
    scored = score_job(FakeProvider({"jobs": [payload]}), source, "profile")
    assert scored.scores.location_fit == 2


def test_model_development_role_keeps_evidenced_scores():
    source = fetched_job()
    payload = result(source.url)
    payload["primary_work_type"] = "analytics_modeling"
    scored = score_job(FakeProvider({"jobs": [payload]}), source, "profile")
    assert scored.score == 10
    assert scored.recommendation == "Priority Apply"


@pytest.mark.parametrize(("production_score", "expected_total"), [(2, 10), (1, 9)])
def test_existing_model_monitoring_is_high_fit_but_not_perfect(
    production_score, expected_total
):
    source = fetched_job()
    payload = result(source.url)
    payload["primary_work_type"] = "model_monitoring"
    payload["scores"] = {
        "location_fit": 2,
        "technical_capability": 2,
        "production_engineering": production_score,
        "modeling_depth": 2,
        "business_domain_fit": 2,
        "role_scope_seniority": 2,
    }
    scored = score_job(FakeProvider({"jobs": [payload]}), source, "profile")
    assert scored.score == expected_total
    assert scored.scores.modeling_depth == 1
    assert scored.scores.role_scope_seniority == 1
    assert scored.scores.production_engineering == production_score


def test_model_building_role_is_not_capped_by_monitoring_policy():
    source = fetched_job()
    payload = result(source.url)
    payload["primary_work_type"] = "applied_ai_ml"
    payload["scores"] = {key: 2 for key in payload["scores"]}
    scored = score_job(FakeProvider({"jobs": [payload]}), source, "profile")
    assert scored.score == 12


def test_new_grad_ai_program_is_not_a_priority_role():
    source = fetched_job().model_copy(update={
        "title": "Associate AI Scientist, Technology Leadership Advancement Program (TLAP)",
        "description": (
            "Join our Career Programs as an AI Scientist in the Technology Leadership "
            "Advancement Program. TLAP is a 2-year rotational program with three "
            "8-month rotations. You will develop AI and Generative AI models and work "
            "with AI Platforms teams. You have completed or are in the last semester "
            "of your Masters. You receive a Rotation Manager and Executive Mentor."
        ),
    })
    payload = result(source.url)
    payload["primary_work_type"] = "applied_ai_ml"
    payload["scores"].update(
        location_fit=2, technical_capability=2, production_engineering=1,
        modeling_depth=2, business_domain_fit=2, role_scope_seniority=1,
    )
    scored = score_job(FakeProvider({"jobs": [payload]}), source, "profile")
    assert scored.score == 9
    assert scored.scores.production_engineering == 1
    assert scored.scores.role_scope_seniority == 0
    assert scored.recommendation == "Low Priority"
    assert scored.hard_gate == "pass"


def test_new_grad_program_with_production_ownership_keeps_engineering_credit():
    source = fetched_job().model_copy(update={
        "title": "AI Graduate Program",
        "description": (
            "A graduate program for new graduates. Build and deploy production ML pipelines "
            "and maintain AI systems across rotations."
        ),
    })
    payload = result(source.url)
    scored = score_job(FakeProvider({"jobs": [payload]}), source, "profile")
    assert scored.scores.production_engineering == 2
    assert scored.scores.role_scope_seniority == 0
    assert scored.recommendation == "Low Priority"


def test_ordinary_associate_role_does_not_trigger_new_grad_policy():
    source = fetched_job().model_copy(update={
        "title": "Associate AI Scientist",
        "description": "Build and deploy production ML pipelines with the AI team.",
    })
    scored = score_job(FakeProvider({"jobs": [result(source.url)]}), source, "profile")
    assert scored.scores.role_scope_seniority == 2
    assert scored.recommendation == "Priority Apply"


def test_senior_rotation_is_not_downgraded_for_rotations():
    source = fetched_job().model_copy(update={
        "title": "Senior AI Scientist, Leadership Rotation",
        "description": (
            "Experienced scientists rotate through AI teams while owning production "
            "ML deployment and mentoring engineers."
        ),
    })
    scored = score_job(FakeProvider({"jobs": [result(source.url)]}), source, "profile")
    assert scored.scores.role_scope_seniority == 2
    assert scored.scores.production_engineering == 2
    assert scored.recommendation == "Priority Apply"


def test_new_grad_title_is_capped_without_rotations():
    source = fetched_job().model_copy(update={
        "title": "New Graduate Data Scientist",
        "description": "Build ML models and maintain production pipelines in a permanent role.",
    })
    scored = score_job(FakeProvider({"jobs": [result(source.url)]}), source, "profile")
    assert scored.scores.role_scope_seniority == 0
    assert scored.scores.production_engineering == 2
    assert scored.recommendation == "Low Priority"


def test_sas_to_python_migration_respects_required_legacy_and_unix_gaps():
    source = fetched_job().model_copy(update={
        "title": "SAS Developer",
        "company": "Apptoza Inc.",
        "location": "Toronto Metropolitan Area",
        "description": (
            "Role: SAS Developer\nLocation: Toronto, ON\n"
            "Support the SAS decommissioning program by migrating legacy SAS-based "
            "workloads to Anaconda/Python. Interpret SAS programs and develop Python "
            "applications. Build Linux automation with CRON and SQL pipelines. "
            "Top 3 Required Skills: Python and SAS, SAS-to-Python migration, "
            "SQL, Linux/Unix scripting and CRON."
        ),
    })
    payload = result(source.url)
    payload["primary_work_type"] = "data_engineering"
    payload["scores"].update(
        location_fit=1, technical_capability=2, production_engineering=2,
        modeling_depth=1, business_domain_fit=2, role_scope_seniority=2,
    )
    payload["requirements"] = [
        {
            "requirement": "Python and SAS, including SAS-to-Python migration",
            "classification": "mandatory",
            "jd_evidence": "Top 3 Required Skills: Python and SAS",
            "candidate_assessment": "partial",
            "candidate_evidence": "Python and legacy SAS extraction logic; SAS program conversion not evidenced",
            "severity": "major",
        },
        {
            "requirement": "Linux/Unix scripting and CRON",
            "classification": "mandatory",
            "jd_evidence": "Top 3 Required Skills: Linux/Unix scripting and CRON",
            "candidate_assessment": "not_evidenced",
            "candidate_evidence": "No direct Linux or CRON evidence",
            "severity": "major",
        },
    ]
    scored = score_job(FakeProvider({"jobs": [payload]}), source, "profile")
    assert scored.scores.model_dump() == {
        "location_fit": 2,
        "technical_capability": 1,
        "production_engineering": 1,
        "modeling_depth": 0,
        "business_domain_fit": 2,
        "role_scope_seniority": 2,
    }
    assert scored.score == 8
    assert scored.recommendation == "Apply"


def test_sas_migration_with_met_legacy_skills_and_models_keeps_credit():
    source = fetched_job().model_copy(update={
        "description": (
            "Migrate SAS models to Python and develop machine learning models. "
            "Deploy production ML pipelines with Linux scheduling."
        ),
    })
    payload = result(source.url)
    payload["scores"].update(technical_capability=2, production_engineering=2, modeling_depth=2)
    scored = score_job(FakeProvider({"jobs": [payload]}), source, "profile")
    assert scored.scores.technical_capability == 2
    assert scored.scores.production_engineering == 2
    assert scored.scores.modeling_depth == 2


def test_workflow_automation_role_can_fit_without_modeling_depth():
    source = fetched_job()
    payload = result(source.url)
    payload["primary_work_type"] = "workflow_automation"
    payload["scores"].update(
        location_fit=2,
        technical_capability=1,
        production_engineering=2,
        modeling_depth=0,
        business_domain_fit=2,
        role_scope_seniority=1,
    )
    scored = score_job(FakeProvider({"jobs": [payload]}), source, "profile")
    assert scored.score == 8
    assert scored.recommendation == "Apply"


def test_closest_interview_reference_does_not_change_dimension_scores():
    source = fetched_job()
    payload = result(source.url)
    payload["primary_work_type"] = "data_engineering"
    payload["benchmark_comparison"]["reference_job_id"] = "1002"
    payload["benchmark_comparison"]["scope_similarity"] = "high"
    payload["scores"].update(
        location_fit=2, technical_capability=1, production_engineering=1,
        modeling_depth=0, business_domain_fit=2, role_scope_seniority=2,
    )
    scored = score_job(FakeProvider({"jobs": [payload]}), source, "profile")
    assert scored.score == 8
    assert scored.recommendation == "Apply"
    assert scored.benchmark_comparison.reference_job_id == "1002"


def test_benchmark_comparison_is_required_for_new_scores():
    source = fetched_job()
    payload = result(source.url)
    payload.pop("benchmark_comparison")
    with pytest.raises(ValidationError, match="benchmark_comparison"):
        score_job(FakeProvider({"jobs": [payload]}), source, "profile")


def test_closest_interview_reference_must_be_identified():
    source = fetched_job()
    payload = result(source.url)
    payload["benchmark_comparison"].pop("reference_job_id")
    with pytest.raises(ValidationError, match="reference_job_id"):
        score_job(FakeProvider({"jobs": [payload]}), source, "profile")


def test_primary_work_type_is_required_for_new_scores():
    source = fetched_job()
    payload = result(source.url)
    payload.pop("primary_work_type")
    with pytest.raises(ValidationError, match="primary_work_type"):
        score_job(FakeProvider({"jobs": [payload]}), source, "profile")


def test_variable_hours_contract_is_deterministically_skipped():
    source = fetched_job().model_copy(
        update={
            "description": (
                "Hourly contract opportunity. Commitment: 10–40 hours/week. "
                "Build Python and SQL machine learning pipelines. " * 20
            )
        }
    )
    scored = score_job(FakeProvider({"jobs": [result(source.url)]}), source, "profile")
    assert scored.score == 10
    assert scored.recommendation == "Skip"
    assert any("10–40 hours/week" in flag for flag in scored.risk_flags)


def test_stable_full_time_contract_remains_priority_eligible():
    source = fetched_job().model_copy(
        update={
            "description": (
                "Fixed-term contract with a stable commitment of 40 hours/week. "
                "Build Python and SQL machine learning pipelines. " * 20
            )
        }
    )
    scored = score_job(FakeProvider({"jobs": [result(source.url)]}), source, "profile")
    assert scored.recommendation == "Priority Apply"


def test_markham_area_location_is_deterministically_promoted_to_full_fit():
    source = fetched_job().model_copy(
        update={"company": "Aviva Canada", "location": "Markham, Ontario, Canada"}
    )
    payload = result(source.url)
    payload["scores"]["location_fit"] = 1
    payload["dimension_evidence"]["location_fit"] = "GTA location"

    scored = score_job(FakeProvider({"jobs": [payload]}), source, "profile")

    assert scored.scores.location_fit == 2
    assert "Preferred Markham-area location" in scored.dimension_evidence.location_fit


def test_verified_cibc_141_bay_address_resolves_to_toronto():
    source = fetched_job().model_copy(
        update={"company": "CIBC", "location": "141 Bay, 22nd Floor"}
    )
    payload = result(source.url)
    payload["scores"]["location_fit"] = 1
    scored = score_job(FakeProvider({"jobs": [payload]}), source, "profile")
    assert resolved_job_location(source) == "Toronto, Ontario, Canada (141 Bay Street)"
    assert scored.scores.location_fit == 2
    assert "Toronto/GTA local role" in scored.dimension_evidence.location_fit


def test_cibc_automation_role_recalibration_keeps_low_code_and_scope_gaps():
    source = fetched_job().model_copy(
        update={
            "company": "CIBC",
            "location": None,
            "description": (
                "Responsibilities: design operational automation and analytics solutions. " * 20
                + "Job Location\nToronto-141 Bay, 22nd Floor"
            ),
        }
    )
    payload = result(source.url)
    payload["primary_work_type"] = "workflow_automation"
    payload["scores"].update(
        location_fit=1,
        technical_capability=1,
        production_engineering=2,
        modeling_depth=0,
        business_domain_fit=2,
        role_scope_seniority=1,
    )
    scored = score_job(FakeProvider({"jobs": [payload]}), source, "profile")
    assert scored.score == 8
    assert scored.scores.location_fit == 2
    assert scored.scores.technical_capability == 1
    assert scored.scores.role_scope_seniority == 1


def test_unverified_141_bay_address_is_not_generalized_to_other_employers():
    source = fetched_job().model_copy(
        update={"company": "Other Employer", "location": "141 Bay"}
    )
    assert preferred_location_policy(source) is None


def test_explicit_canada_remote_location_is_deterministically_promoted():
    source = fetched_job().model_copy(
        update={"location": "Canada (Remote)"}
    )
    payload = result(source.url)
    payload["scores"]["location_fit"] = 1

    scored = score_job(FakeProvider({"jobs": [payload]}), source, "profile")

    assert scored.scores.location_fit == 2
    assert "available from Canada/Ontario" in scored.dimension_evidence.location_fit


def test_remote_outside_canada_is_not_promoted():
    source = fetched_job().model_copy(update={"location": "United States (Remote)"})
    payload = result(source.url)
    payload["scores"]["location_fit"] = 1

    scored = score_job(FakeProvider({"jobs": [payload]}), source, "profile")

    assert preferred_location_policy(source) is None
    assert scored.scores.location_fit == 1


@pytest.mark.parametrize(
    ("location", "expected"),
    [
        ("Toronto, Ontario, Canada", True),
        ("Vancouver, BC", True),
        ("Canada (Remote)", True),
        ("New York, NY, United States", False),
        ("Ontario, California, United States", False),
        ("Remote", False),
    ],
)
def test_canadian_work_authorization_requires_canadian_job_location(location, expected):
    source = fetched_job().model_copy(update={"location": location})
    assert canadian_work_authorization_policy(source) is expected


def test_canadian_job_general_work_eligibility_is_met(monkeypatch):
    monkeypatch.setenv("CANDIDATE_AUTHORIZED_TO_WORK_IN_CANADA", "true")
    source = fetched_job().model_copy(update={"location": "Toronto, Ontario, Canada"})
    payload = result(source.url)
    payload["requirements"] = [
        {
            "requirement": "Legally eligible to work in Canada",
            "classification": "mandatory",
            "jd_evidence": "You need to be legally eligible to work at the location specified.",
            "candidate_assessment": "not_evidenced",
            "candidate_evidence": "No work authorization stated in profile.",
            "severity": "blocking",
        }
    ]
    scored = score_job(FakeProvider({"jobs": [payload]}), source, "profile")
    assert scored.requirements[0].candidate_assessment == "met"
    assert scored.hard_gate == "pass"
    assert scored.recommendation == "Priority Apply"


def test_us_job_work_eligibility_still_requires_review(monkeypatch):
    monkeypatch.setenv("CANDIDATE_AUTHORIZED_TO_WORK_IN_CANADA", "true")
    source = fetched_job().model_copy(update={"location": "New York, NY, United States"})
    payload = result(source.url)
    payload["requirements"] = [
        {
            "requirement": "Authorized to work in the United States",
            "classification": "mandatory",
            "jd_evidence": "Must be authorized to work in the United States.",
            "candidate_assessment": "not_evidenced",
            "candidate_evidence": "US work authorization is not established.",
            "severity": "blocking",
        }
    ]
    scored = score_job(FakeProvider({"jobs": [payload]}), source, "profile")
    assert scored.hard_gate == "review"
    assert scored.recommendation == "Apply"


def test_canadian_job_citizenship_requirement_is_not_exempted(monkeypatch):
    monkeypatch.setenv("CANDIDATE_AUTHORIZED_TO_WORK_IN_CANADA", "true")
    source = fetched_job().model_copy(update={"location": "Ottawa, Ontario, Canada"})
    payload = result(source.url)
    payload["requirements"] = [
        {
            "requirement": "Canadian citizenship and eligibility to work",
            "classification": "mandatory",
            "jd_evidence": "Must have Canadian citizenship and be eligible to work in Canada.",
            "candidate_assessment": "not_evidenced",
            "candidate_evidence": "Citizenship is not established.",
            "severity": "blocking",
        }
    ]
    scored = score_job(FakeProvider({"jobs": [payload]}), source, "profile")
    assert scored.hard_gate == "review"


def test_score_job_rejects_non_fetched_input():
    incomplete = FetchedJobDescription(
        url="https://www.linkedin.com/jobs/view/123",
        job_id="123",
        status="incomplete",
        reason_code="short_or_missing_jd",
    )
    with pytest.raises(ValueError, match="verified full JD"):
        score_job(FakeProvider({"jobs": []}), incomplete, "profile")
