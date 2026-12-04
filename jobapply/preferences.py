"""Local, deterministic employer preferences shared by discovery and apply."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError


Recommendation = Literal["Priority Apply", "Apply", "Low Priority", "Skip"]
PREFERENCES_PATH = Path("job_preferences.yaml")
_RANK = {"Skip": 0, "Low Priority": 1, "Apply": 2, "Priority Apply": 3}


class PreferencesError(ValueError):
    """Raised when the local preferences file is invalid."""


class JobPreferences(BaseModel):
    model_config = ConfigDict(extra="forbid")

    employer_recommendation_caps: dict[str, Recommendation] = Field(default_factory=dict)
    employer_policy_notes: dict[str, str] = Field(default_factory=dict)

    def matching_employer(self, company: str | None) -> str | None:
        """Return the most-specific configured employer substring that matches company."""
        company_key = (company or "").strip().casefold()
        matches = [
            employer
            for employer in self.employer_recommendation_caps
            if employer.strip() and employer.strip().casefold() in company_key
        ]
        return max(matches, key=len, default=None)

    def cap_for(self, company: str | None) -> Recommendation | None:
        employer = self.matching_employer(company)
        return self.employer_recommendation_caps.get(employer) if employer else None

    def note_for(self, company: str | None) -> str | None:
        employer = self.matching_employer(company)
        if not employer:
            return None
        note = self.employer_policy_notes.get(employer, "").strip()
        return note or f"Employer policy caps recommendation at {self.cap_for(company)}."

    def adjusted_recommendation(
        self, company: str | None, recommendation: Recommendation
    ) -> Recommendation:
        cap = self.cap_for(company)
        if cap and _RANK[cap] < _RANK[recommendation]:
            return cap
        return recommendation

    def allows_priority_application(self, company: str | None) -> bool:
        """False when policy explicitly caps this employer below Priority Apply."""
        cap = self.cap_for(company)
        return cap is None or _RANK[cap] >= _RANK["Priority Apply"]

    def allows_application_queue(self, company: str | None) -> bool:
        """False when policy explicitly caps this employer below Apply."""
        cap = self.cap_for(company)
        return cap is None or _RANK[cap] >= _RANK["Apply"]


def load_job_preferences(path: Path = PREFERENCES_PATH) -> JobPreferences:
    """Load optional non-secret preferences; absence means no employer overrides."""
    if not path.exists():
        return JobPreferences()
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        return JobPreferences.model_validate(raw)
    except (OSError, yaml.YAMLError, ValidationError) as exc:
        if isinstance(exc, ValidationError):
            count = exc.error_count()
            detail = f"{count} validation error(s)"
        else:
            detail = type(exc).__name__
        raise PreferencesError(f"Invalid {path}: {detail}") from None


def apply_employer_policy(job, preferences: JobPreferences):
    """Attach a deterministic recommendation cap to a scored job."""
    cap = preferences.cap_for(job.company)
    if cap:
        job.set_employer_policy(cap, preferences.note_for(job.company))
    return job
