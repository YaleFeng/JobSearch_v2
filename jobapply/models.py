"""Validated domain models for job screening."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, model_validator


FetchStatus = Literal[
    "fetched",
    "expired",
    "auth_required",
    "blocked",
    "timeout",
    "incomplete",
    "error",
]
ExtractionSource = Literal["json_ld", "visible_dom"]


class FetchedJobDescription(BaseModel):
    """One LinkedIn retrieval outcome.

    Only ``fetched`` results can carry a JD into scoring. Failure results deliberately
    contain a short reason code rather than page content, cookies, or exception details.
    """

    model_config = ConfigDict(extra="forbid")

    url: str = Field(pattern=r"^https://www\.linkedin\.com/jobs/view/\d+$", max_length=2000)
    job_id: str = Field(pattern=r"^\d+$", max_length=40)
    status: FetchStatus
    title: str | None = Field(default=None, max_length=300)
    company: str | None = Field(default=None, max_length=300)
    location: str | None = Field(default=None, max_length=300)
    employment_type: str | None = Field(default=None, max_length=200)
    description: str | None = Field(default=None, max_length=100_000)
    extraction_source: ExtractionSource | None = None
    fetched_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    reason_code: str | None = Field(default=None, pattern=r"^[a-z0-9_:-]+$", max_length=100)

    @model_validator(mode="after")
    def validate_outcome(self) -> "FetchedJobDescription":
        text_fields = ("title", "company", "location", "employment_type", "description")
        for name in text_fields:
            value = getattr(self, name)
            if value is not None:
                normalized = value.strip()
                setattr(self, name, normalized or None)

        if not self.url.endswith("/" + self.job_id):
            raise ValueError("job_id must match the canonical LinkedIn URL")
        if self.status == "fetched":
            if not all((self.title, self.company, self.description, self.extraction_source)):
                raise ValueError(
                    "fetched results require title, company, description, and extraction_source"
                )
            if self.reason_code is not None:
                raise ValueError("fetched results must not contain a failure reason")
        else:
            if self.description is not None or self.extraction_source is not None:
                raise ValueError("non-fetched results must not carry JD content")
            if not self.reason_code:
                raise ValueError("non-fetched results require a safe reason_code")
        return self

    @property
    def can_score(self) -> bool:
        return self.status == "fetched"


class ScoreBreakdown(BaseModel):
    """V2 role-fit dimensions; eligibility is handled separately by a hard gate."""

    model_config = ConfigDict(extra="forbid")

    location_fit: float = Field(ge=0, le=2, multiple_of=0.5)
    technical_capability: float = Field(ge=0, le=2, multiple_of=0.5)
    production_engineering: float = Field(ge=0, le=2, multiple_of=0.5)
    modeling_depth: float = Field(ge=0, le=2, multiple_of=0.5)
    business_domain_fit: float = Field(ge=0, le=2, multiple_of=0.5)
    role_scope_seniority: float = Field(ge=0, le=2, multiple_of=0.5)

    @property
    def total(self) -> float:
        return sum(self.model_dump().values())


class DimensionEvidence(BaseModel):
    """Short, auditable evidence for every score instead of one halo-prone explanation."""

    model_config = ConfigDict(extra="forbid")

    location_fit: str = Field(min_length=1, max_length=1000)
    technical_capability: str = Field(min_length=1, max_length=1000)
    production_engineering: str = Field(min_length=1, max_length=1000)
    modeling_depth: str = Field(min_length=1, max_length=1000)
    business_domain_fit: str = Field(min_length=1, max_length=1000)
    role_scope_seniority: str = Field(min_length=1, max_length=1000)

    @model_validator(mode="after")
    def normalize(self) -> "DimensionEvidence":
        for name in type(self).model_fields:
            value = getattr(self, name).strip()
            if not value:
                raise ValueError("dimension evidence must not be blank")
            setattr(self, name, value)
        return self


RequirementClass = Literal["mandatory", "preferred", "ambiguous"]
CandidateAssessment = Literal["met", "partial", "not_evidenced", "conflict"]
RequirementSeverity = Literal["blocking", "major", "minor"]
Confidence = Literal["high", "medium", "low"]
HardGate = Literal["pass", "review", "fail"]
Recommendation = Literal["Priority Apply", "Apply", "Low Priority", "Skip"]
RUBRIC_VERSION = "v2.14"

_EXPLICIT_BLOCKING_REQUIREMENT_RE = re.compile(
    r"(?:"
    r"\bph\.?\s*d\.?\b|\bdoctorate\b|\bdoctoral\b|"
    r"\bbachelor(?:'s)?\b|\bmaster(?:'s)?\b|"
    r"\bsecurity clearance\b|\bwork authori[sz]ation\b|\beligib(?:le|ility) to work\b|"
    r"\b(?:driver(?:'s)?|professional) licen[cs]e\b|\bmandatory relocation\b|"
    r"\bstudent[- ]only\b|\bcurrently enrolled\b"
    r")",
    re.IGNORECASE,
)


class RequirementAssessment(BaseModel):
    model_config = ConfigDict(extra="forbid")

    requirement: str = Field(min_length=1, max_length=1000)
    classification: RequirementClass
    jd_evidence: str = Field(min_length=1, max_length=1000)
    candidate_assessment: CandidateAssessment
    candidate_evidence: str = Field(min_length=1, max_length=1000)
    severity: RequirementSeverity

    @model_validator(mode="after")
    def normalize(self) -> "RequirementAssessment":
        for name in ("requirement", "jd_evidence", "candidate_evidence"):
            value = getattr(self, name).strip()
            if not value:
                raise ValueError("requirement evidence must not be blank")
            setattr(self, name, value)
        # A preferred item can be useful context, but can never gate an application.
        if self.classification == "preferred":
            self.severity = "minor"
        # Credential and operational eligibility constraints are safety boundaries. LLMs can
        # occasionally under-label their severity, so normalize explicit mandatory constraints
        # deterministically before computing the gate.
        elif self.classification == "mandatory" and _EXPLICIT_BLOCKING_REQUIREMENT_RE.search(
            f"{self.requirement} {self.jd_evidence}"
        ):
            self.severity = "blocking"
        return self

    @property
    def is_gap(self) -> bool:
        return self.candidate_assessment != "met"


class FitAssessment(BaseModel):
    """Shared V2 evidence, deterministic gate, and recommendation logic."""

    model_config = ConfigDict(extra="forbid")

    scores: ScoreBreakdown
    dimension_evidence: DimensionEvidence
    requirements: list[RequirementAssessment] = Field(max_length=20)
    confidence: Confidence
    why_fit: str = Field(min_length=1, max_length=4000)

    @model_validator(mode="after")
    def normalize_assessment(self) -> "FitAssessment":
        self.why_fit = self.why_fit.strip()
        if not self.why_fit:
            raise ValueError("why_fit must not be blank")
        # Confidence describes evidence completeness. A model cannot call the evidence high
        # confidence while a major requirement is explicitly not evidenced in the profile.
        if self.confidence == "high" and any(
            item.classification != "preferred"
            and item.severity == "major"
            and item.candidate_assessment == "not_evidenced"
            for item in self.requirements
        ):
            self.confidence = "medium"
        return self

    @property
    def score(self) -> float:
        return self.scores.total

    @property
    def hard_gate(self) -> HardGate:
        gaps = [item for item in self.requirements if item.is_gap]
        if any(
            item.classification == "mandatory"
            and item.severity == "blocking"
            and item.candidate_assessment == "conflict"
            for item in gaps
        ):
            return "fail"
        if any(
            item.classification != "preferred"
            and (
                item.severity == "blocking"
                or (
                    item.severity == "major"
                    and item.candidate_assessment == "conflict"
                )
            )
            for item in gaps
        ):
            return "review"
        return "pass"

    @property
    def major_gap_count(self) -> int:
        return sum(
            item.is_gap
            and item.classification != "preferred"
            and item.severity == "major"
            for item in self.requirements
        )

    @property
    def needs_review(self) -> bool:
        return self.hard_gate == "review" or self.confidence == "low"

    @property
    def risk_flags(self) -> list[str]:
        flags = []
        for item in self.requirements:
            if not item.is_gap:
                continue
            flags.append(
                f"[{item.severity}/{item.classification}/{item.candidate_assessment}] "
                f"{item.requirement} — {item.candidate_evidence}"
            )
        return flags

    @property
    def recommendation(self) -> Recommendation:
        if self.hard_gate == "fail":
            return "Skip"
        balanced_fit = min(self.scores.model_dump().values()) >= 1
        if (
            self.score >= 10
            and balanced_fit
            and self.hard_gate == "pass"
            and self.confidence != "low"
        ):
            return "Priority Apply"
        if self.score >= 7:
            return "Apply"
        if self.score >= 4:
            return "Low Priority"
        return "Skip"


class BenchmarkComparison(BaseModel):
    """Auditable scope comparison; deliberately excluded from the 0–12 fit total."""

    model_config = ConfigDict(extra="forbid")

    reference_job_id: Literal[
        "1001", "1002", "1003",
        "1004", "1005", "1006",
    ]
    scope_similarity: Literal["high", "moderate", "low"]
    shared_scope: str = Field(min_length=1, max_length=1000)
    material_differences: str = Field(min_length=1, max_length=1000)


class ScoredJob(FitAssessment):
    _employer_recommendation_cap: Recommendation | None = PrivateAttr(default=None)
    _employer_policy_note: str | None = PrivateAttr(default=None)
    _role_recommendation_cap: Recommendation | None = PrivateAttr(default=None)
    _role_policy_note: str | None = PrivateAttr(default=None)

    title: str = Field(min_length=1, max_length=300)
    company: str = Field(min_length=1, max_length=300)
    url: str = Field(min_length=1, max_length=2000)
    primary_work_type: Literal[
        "applied_ai_ml", "data_engineering", "analytics_modeling", "model_monitoring",
        "workflow_automation", "reporting_engineering",
        "bi_reporting", "other"
    ]
    benchmark_comparison: BenchmarkComparison

    @model_validator(mode="after")
    def strip_identity(self) -> "ScoredJob":
        self.title = self.title.strip()
        self.company = self.company.strip()
        self.url = self.url.strip()
        if not all((self.title, self.company, self.url)):
            raise ValueError("title, company, and url must not be blank")
        return self

    def set_employer_policy(
        self, cap: Recommendation, note: str | None = None
    ) -> None:
        self._employer_recommendation_cap = cap
        self._employer_policy_note = (note or "").strip() or None

    def set_role_policy(self, cap: Recommendation, note: str) -> None:
        """Attach a deterministic role-level constraint without changing fit scores."""
        self._role_recommendation_cap = cap
        self._role_policy_note = note.strip() or None

    @property
    def recommendation(self) -> Recommendation:
        base = super().recommendation
        rank = {"Skip": 0, "Low Priority": 1, "Apply": 2, "Priority Apply": 3}
        caps = [
            cap
            for cap in (
                self._employer_recommendation_cap,
                self._role_recommendation_cap,
            )
            if cap is not None
        ]
        return min([base, *caps], key=rank.__getitem__)

    @property
    def risk_flags(self) -> list[str]:
        flags = super().risk_flags
        if self._employer_policy_note:
            flags.append(f"[employer-policy] {self._employer_policy_note}")
        if self._role_policy_note:
            flags.append(f"[role-policy] {self._role_policy_note}")
        return flags

    def notion_record(self) -> dict:
        breakdown = " | ".join(
            f"{name} {value:g}/2" for name, value in self.scores.model_dump().items()
        )
        return {
            "Title": self.title,
            "Company": self.company,
            "Fit Score": self.score,
            "Fit Breakdown": breakdown,
            "Recommendation": self.recommendation,
            "Hard Gate": self.hard_gate,
            "Confidence": self.confidence,
            "Needs Review": self.needs_review,
            "Rubric Version": RUBRIC_VERSION,
            "Why Fit": self.why_fit,
            "Risk Flags": self.risk_flags,
            "Url": self.url,
        }


class ScreeningResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    jobs: list[ScoredJob]
