"""One-at-a-time LinkedIn URL review using the production discovery pipeline."""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass

from notion_client import Client as NotionClient
from playwright.sync_api import sync_playwright
from pydantic import ValidationError

from .browser import cleanup_invalid_profile_locks, launch_persistent_browser
from .linkedin_jd import fetch_linkedin_jd
from .notion_io import create_job, pick_data_source_id, validate_job_schema
from .preferences import PreferencesError, apply_employer_policy, load_job_preferences
from .providers import ProviderError, create_provider
from .scoring import canonicalize_linkedin_url, score_job
from .settings import DiscoverySettings


DIMENSION_LABELS = {
    "location_fit": "Location Fit",
    "technical_capability": "Technical Capability",
    "production_engineering": "Production Engineering",
    "modeling_depth": "Modeling Depth",
    "business_domain_fit": "Business / Domain Fit",
    "role_scope_seniority": "Role Scope / Seniority",
}


class ManualReviewError(RuntimeError):
    """Safe user-facing failure in the manual review workflow."""


@dataclass(frozen=True)
class ReviewResult:
    source: str
    url: str
    title: str
    company: str
    score: float
    recommendation: str
    hard_gate: str
    confidence: str
    needs_review: bool
    rubric_version: str
    why_fit: str
    risk_flags: list[str]
    scores: dict[str, float]
    dimension_evidence: dict[str, str]
    requirements: list[dict]
    location: str = ""

    @property
    def decision(self) -> str:
        return {
            "Priority Apply": "Priority — apply first",
            "Apply": "Apply — worth submitting",
            "Low Priority": "Low priority — review before applying",
            "Skip": "Do not apply",
        }.get(self.recommendation, "Review manually")

    @property
    def decision_class(self) -> str:
        return {
            "Priority Apply": "priority",
            "Apply": "apply",
            "Low Priority": "low",
            "Skip": "skip",
        }.get(self.recommendation, "unknown")


def _rich_text(properties: dict, name: str) -> str:
    return "".join(
        str(item.get("plain_text") or item.get("text", {}).get("content") or "")
        for item in properties.get(name, {}).get("rich_text", [])
    ).strip()


def _title_text(properties: dict) -> str:
    return "".join(
        str(item.get("plain_text") or item.get("text", {}).get("content") or "")
        for item in properties.get("Title", {}).get("title", [])
    ).strip()


def _select_name(properties: dict, name: str) -> str:
    return str((properties.get(name, {}).get("select") or {}).get("name") or "")


def _parse_breakdown(value: str) -> dict[str, float]:
    scores: dict[str, float] = {}
    for name, score in re.findall(
        r"([a-z_]+)\s+((?:[01](?:\.5)?|2))/2", value, re.IGNORECASE
    ):
        key = name.casefold()
        if key in DIMENSION_LABELS:
            scores[key] = float(score)
    return scores


def _split_risk_flags(value: str) -> list[str]:
    return [line.lstrip("•- ").strip() for line in value.splitlines() if line.strip()]


def parse_notion_review(page: dict) -> ReviewResult | None:
    properties = page.get("properties", {})
    url = canonicalize_linkedin_url(properties.get("Url", {}).get("url"))
    score = properties.get("Fit Score", {}).get("number")
    if not url or score is None:
        return None
    return ReviewResult(
        source="notion",
        url=url,
        title=_title_text(properties) or "Unknown",
        company=_rich_text(properties, "Company") or "Unknown",
        score=float(score),
        recommendation=_select_name(properties, "Recommendation") or "Unknown",
        hard_gate=_select_name(properties, "Hard Gate") or "Unknown",
        confidence=_select_name(properties, "Confidence") or "Unknown",
        needs_review=bool(properties.get("Needs Review", {}).get("checkbox")),
        rubric_version=_rich_text(properties, "Rubric Version") or "Unknown",
        why_fit=_rich_text(properties, "Why Fit"),
        risk_flags=_split_risk_flags(_rich_text(properties, "Risk Flags")),
        scores=_parse_breakdown(_rich_text(properties, "Fit Breakdown")),
        dimension_evidence={},
        requirements=[],
    )


def find_notion_review(notion, database_id: str, url: str) -> ReviewResult | None:
    """Find an active canonical URL in Notion without relying on exact URL formatting."""
    data_source_id = pick_data_source_id(notion.databases.retrieve(database_id=database_id))
    cursor = None
    while True:
        kwargs = {"data_source_id": data_source_id, "page_size": 100}
        if cursor:
            kwargs["start_cursor"] = cursor
        data = notion.data_sources.query(**kwargs)
        for page in data.get("results", []):
            review = parse_notion_review(page)
            if review and review.url == url:
                return review
        if not data.get("has_more"):
            return None
        cursor = data.get("next_cursor")


def review_from_scored_job(job, fetched) -> ReviewResult:
    return ReviewResult(
        source="created",
        url=job.url,
        title=job.title,
        company=job.company,
        location=fetched.location or "",
        score=job.score,
        recommendation=job.recommendation,
        hard_gate=job.hard_gate.capitalize(),
        confidence=job.confidence.capitalize(),
        needs_review=job.needs_review,
        rubric_version=job.notion_record()["Rubric Version"],
        why_fit=job.why_fit,
        risk_flags=job.risk_flags,
        scores=job.scores.model_dump(),
        dimension_evidence=job.dimension_evidence.model_dump(),
        requirements=[item.model_dump() for item in job.requirements],
    )


class ManualReviewService:
    """Serialize browser/profile use and deduplicate before every external score call."""

    def __init__(self, settings: DiscoverySettings, *, headed_browser: bool = False):
        self.settings = settings
        self.headed_browser = headed_browser
        self.notion = NotionClient(auth=settings.notion_token)
        self.provider = create_provider(
            settings.llm_provider, settings.llm_api_key, settings.llm_model
        )
        self._lock = threading.Lock()

    def review(self, url: str) -> ReviewResult:
        canonical = canonicalize_linkedin_url(url)
        if not canonical or not re.fullmatch(
            r"https://www\.linkedin\.com/jobs/view/\d+", canonical
        ):
            raise ManualReviewError("Enter a valid LinkedIn /jobs/view/<job-id> URL.")

        with self._lock:
            existing = find_notion_review(
                self.notion, self.settings.notion_database_id, canonical
            )
            if existing:
                return existing

            try:
                validate_job_schema(self.notion, self.settings.notion_database_id)
                preferences = load_job_preferences()
            except (ValueError, PreferencesError) as exc:
                raise ManualReviewError(str(exc)) from exc

            try:
                with sync_playwright() as playwright:
                    cleanup_invalid_profile_locks()
                    context = launch_persistent_browser(
                        playwright, headless=not self.headed_browser
                    )
                    try:
                        fetched = fetch_linkedin_jd(
                            context,
                            canonical,
                            interactive_wait_ms=300_000 if self.headed_browser else 0,
                        )
                    finally:
                        context.close()
            except Exception as exc:
                raise ManualReviewError(
                    f"LinkedIn browser retrieval failed ({type(exc).__name__})."
                ) from exc

            if fetched.status != "fetched":
                guidance = ""
                if fetched.status in {"auth_required", "blocked"}:
                    guidance = (
                        " Verification was not completed within five minutes; submit the URL again."
                        if self.headed_browser
                        else " The shared discovery browser session was challenged; retry after "
                        "the discovery session is healthy."
                    )
                raise ManualReviewError(
                    f"LinkedIn JD was not scored: {fetched.status} "
                    f"({fetched.reason_code}).{guidance}"
                )

            try:
                job = apply_employer_policy(
                    score_job(self.provider, fetched, _candidate_profile()), preferences
                )
            except (ProviderError, ValidationError, ValueError) as exc:
                raise ManualReviewError(f"LLM scoring failed: {exc}") from exc

            # Manual review intentionally stores every recommendation, including Skip, so the
            # user can audit one-at-a-time ranking decisions in Notion and in this UI.
            try:
                create_job(
                    self.notion,
                    self.settings.notion_database_id,
                    job.notion_record(),
                )
            except Exception as exc:
                raise ManualReviewError(
                    f"Notion write failed ({type(exc).__name__})."
                ) from exc
            return review_from_scored_job(job, fetched)


def _candidate_profile() -> str:
    from .discovery import get_candidate_profile

    return get_candidate_profile()
