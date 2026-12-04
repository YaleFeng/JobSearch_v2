"""Retrieve and extract complete LinkedIn job descriptions.

Extraction is deterministic and local. A URL is never handed to an LLM with the expectation
that the provider will browse it. Only a validated ``fetched`` result may cross the scoring
boundary.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from typing import Any

from bs4 import BeautifulSoup
from playwright.sync_api import TimeoutError as PlaywrightTimeout

from .matching import is_linkedin_authwall
from .models import FetchedJobDescription
from .scoring import canonicalize_linkedin_url


MIN_DESCRIPTION_CHARS = 400
MIN_DESCRIPTION_WORDS = 60
_SECTION_SIGNALS = re.compile(
    r"\b(?:responsibilit(?:y|ies)|qualifications?|requirements?|experience|skills?|what you(?:'ll| will) do|"
    r"about (?:the role|you)|job description)\b",
    re.IGNORECASE,
)
_EXPIRED = re.compile(
    r"no longer accepting applications|job(?: you(?:'re| are) looking for)? is no longer "
    r"available|position (?:has been|is) filled|job posting (?:has )?expired",
    re.IGNORECASE,
)
_CHALLENGE = re.compile(
    r"security verification|verify (?:that )?you(?:'re| are) human|captcha|unusual activity|"
    r"automated access",
    re.IGNORECASE,
)
_AUTH_TEXT = re.compile(r"sign in to (?:view|continue)|join linkedin|sign in or join", re.I)

_DESCRIPTION_SELECTORS = (
    ".jobs-description-content__text",
    ".jobs-description__content",
    ".show-more-less-html__markup",
    "[data-test-job-description]",
    "[class*='jobs-description']",
)
_TITLE_SELECTORS = (
    "h1",
    ".job-details-jobs-unified-top-card__job-title",
    ".top-card-layout__title",
    "[data-test-job-title]",
)
_COMPANY_SELECTORS = (
    ".job-details-jobs-unified-top-card__company-name",
    ".jobs-unified-top-card__company-name",
    ".topcard__org-name-link",
    ".topcard__flavor",
    "[data-test-job-company-name]",
)
_LOCATION_SELECTORS = (
    ".job-details-jobs-unified-top-card__bullet",
    ".jobs-unified-top-card__bullet",
    ".topcard__flavor--bullet",
    "[data-test-job-location]",
)


def _clean_text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, (dict, list)):
        return None
    soup = BeautifulSoup(str(value), "html.parser")
    lines = []
    for line in soup.get_text("\n").splitlines():
        normalized = re.sub(r"[ \t\xa0]+", " ", line).strip()
        if normalized and (not lines or normalized != lines[-1]):
            lines.append(normalized)
    return "\n".join(lines) or None


def _iter_json_objects(value: Any) -> Iterable[dict]:
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _iter_json_objects(child)
    elif isinstance(value, list):
        for child in value:
            yield from _iter_json_objects(child)


def _is_job_posting(value: dict) -> bool:
    kinds = value.get("@type")
    if isinstance(kinds, str):
        kinds = [kinds]
    return any(str(kind).lower() == "jobposting" for kind in (kinds or []))


def _address_text(job: dict) -> str | None:
    locations = job.get("jobLocation")
    if not isinstance(locations, list):
        locations = [locations] if locations else []
    for location in locations:
        if not isinstance(location, dict):
            continue
        address = location.get("address", location)
        if not isinstance(address, dict):
            continue
        parts = [
            address.get("addressLocality"),
            address.get("addressRegion"),
            address.get("addressCountry"),
        ]
        result = ", ".join(str(part).strip() for part in parts if part)
        if result:
            return result
    return None


def _organization_name(job: dict) -> str | None:
    organization = job.get("hiringOrganization")
    if isinstance(organization, dict):
        return _clean_text(organization.get("name"))
    return _clean_text(organization)


def _first_selected_text(soup: BeautifulSoup, selectors: tuple[str, ...]) -> str | None:
    for selector in selectors:
        node = soup.select_one(selector)
        if node:
            text = _clean_text(node.decode_contents())
            if text:
                return text
    return None


def _location_from_description(description: str | None) -> str | None:
    """Use a JD's explicit Job Location field when page metadata omits the city."""
    if not description:
        return None
    lines = [line.strip() for line in description.splitlines() if line.strip()]
    for index, line in enumerate(lines):
        inline = re.match(r"^Job Location\s*[:–—-]\s*(.+)$", line, re.IGNORECASE)
        if inline:
            return inline.group(1)[:300]
        if line.casefold() == "job location" and index + 1 < len(lines):
            candidate = lines[index + 1]
            if candidate.casefold() not in {"employment type", "weekly hours", "skills"}:
                return candidate[:300]
    return None


def _description_below_heading(soup: BeautifulSoup) -> str | None:
    """Handle LinkedIn layouts whose CSS classes are randomized on every deployment."""
    headings = soup.find_all(re.compile(r"^h[1-6]$", re.I))
    for heading in headings:
        label = (_clean_text(heading.decode_contents()) or "").casefold()
        if label not in {"about the job", "job description", "about this job"}:
            continue
        anchor = heading
        for _ in range(3):
            for sibling in anchor.find_next_siblings(limit=3):
                candidate = _clean_text(sibling.decode_contents())
                if description_is_complete(candidate, structured=False):
                    return candidate
            if anchor.parent is None:
                break
            anchor = anchor.parent
    return None


def _identity_from_document_title(soup: BeautifulSoup) -> tuple[str | None, str | None]:
    """LinkedIn document titles consistently use ``job | company | LinkedIn``."""
    title = _clean_text(soup.title.string if soup.title else None)
    if not title:
        return None, None
    parts = [part.strip() for part in title.split("|") if part.strip()]
    if parts and parts[-1].casefold() == "linkedin":
        parts.pop()
    if len(parts) >= 2:
        return parts[0], parts[1]
    return None, None


def description_is_complete(description: str | None, *, structured: bool) -> bool:
    """Require adequate length plus JD structure, not merely a single selector match."""
    if not description:
        return False
    word_count = len(re.findall(r"\b[\w+#.-]+\b", description))
    if len(description) < MIN_DESCRIPTION_CHARS or word_count < MIN_DESCRIPTION_WORDS:
        return False
    return structured or bool(_SECTION_SIGNALS.search(description))


def extract_job_from_html(html: str, url: str) -> FetchedJobDescription:
    """Extract one credible JD from page HTML or return an explicit incomplete result."""
    canonical = canonicalize_linkedin_url(url)
    match = re.search(r"/jobs/view/(\d+)", canonical or "")
    if not canonical or not match:
        raise ValueError("A canonical LinkedIn job URL is required")
    job_id = match.group(1)
    soup = BeautifulSoup(html, "html.parser")
    page_text = _clean_text(soup.get_text("\n")) or ""

    if _EXPIRED.search(page_text):
        return _failure(canonical, job_id, "expired", "expired_notice")

    json_job = None
    for script in soup.select('script[type="application/ld+json"]'):
        try:
            parsed = json.loads(script.string or script.get_text() or "")
        except (TypeError, ValueError, json.JSONDecodeError):
            continue
        json_job = next((obj for obj in _iter_json_objects(parsed) if _is_job_posting(obj)), None)
        if json_job:
            break

    if json_job:
        description = _clean_text(json_job.get("description"))
        if description_is_complete(description, structured=True):
            employment = json_job.get("employmentType")
            if isinstance(employment, list):
                employment = ", ".join(str(value) for value in employment)
            title = _clean_text(json_job.get("title")) or _first_selected_text(
                soup, _TITLE_SELECTORS
            )
            company = _organization_name(json_job) or _first_selected_text(
                soup, _COMPANY_SELECTORS
            )
            if title and company:
                return FetchedJobDescription(
                    url=canonical,
                    job_id=job_id,
                    status="fetched",
                    title=title,
                    company=company,
                    location=_address_text(json_job)
                    or _location_from_description(description)
                    or _first_selected_text(soup, _LOCATION_SELECTORS),
                    employment_type=_clean_text(employment),
                    description=description,
                    extraction_source="json_ld",
                )

    description = _first_selected_text(soup, _DESCRIPTION_SELECTORS) or _description_below_heading(soup)
    document_title, document_company = _identity_from_document_title(soup)
    title = _first_selected_text(soup, _TITLE_SELECTORS) or document_title
    company = _first_selected_text(soup, _COMPANY_SELECTORS) or document_company
    if description_is_complete(description, structured=False) and title and company:
        return FetchedJobDescription(
            url=canonical,
            job_id=job_id,
            status="fetched",
            title=title,
            company=company,
            location=_location_from_description(description)
            or _first_selected_text(soup, _LOCATION_SELECTORS),
            description=description,
            extraction_source="visible_dom",
        )

    # Security-related job descriptions can legitimately contain phrases such as "automated
    # access" or "security verification". Only classify those phrases as a LinkedIn challenge
    # after both complete extraction paths fail.
    if _CHALLENGE.search(page_text):
        return _failure(canonical, job_id, "blocked", "linkedin_challenge")

    # LinkedIn can render sign-in calls-to-action around public job content. Treat them as an
    # auth wall only after both complete extraction paths failed.
    if _AUTH_TEXT.search(page_text):
        return _failure(canonical, job_id, "auth_required", "linkedin_authwall")
    reason = "missing_metadata" if description and (not title or not company) else "short_or_missing_jd"
    return _failure(canonical, job_id, "incomplete", reason)


def _failure(url: str, job_id: str, status: str, reason: str) -> FetchedJobDescription:
    return FetchedJobDescription(url=url, job_id=job_id, status=status, reason_code=reason)


def _wait_for_interactive_recovery(
    page,
    canonical: str,
    *,
    wait_ms: int,
    navigation_timeout_ms: int,
) -> FetchedJobDescription | None:
    """Keep a headed page available while the user clears login/security verification."""
    job_path = re.search(r"/jobs/view/\d+", canonical).group(0)
    target_reloaded = False
    poll_ms = 1_000

    print(
        "LinkedIn requires verification. Complete it in the visible Chrome window; "
        "this review will continue automatically."
    )
    for _ in range(max(1, wait_ms // poll_ms)):
        page.wait_for_timeout(poll_ms)
        if is_linkedin_authwall(page.url):
            continue

        try:
            result = extract_job_from_html(page.content(), canonical)
        except Exception:
            continue
        if result.status in {"fetched", "expired"}:
            return result

        # Login/checkpoint completion can redirect to the feed. Return to the exact job once,
        # then let the normal DOM/JSON-LD extractor decide when the JD is ready.
        if job_path not in page.url and not target_reloaded:
            try:
                page.goto(
                    canonical,
                    wait_until="domcontentloaded",
                    timeout=navigation_timeout_ms,
                )
            except PlaywrightTimeout:
                pass
            target_reloaded = True

    return None


def fetch_linkedin_jd(
    context,
    url: str,
    *,
    timeout_ms: int = 30_000,
    interactive_wait_ms: int = 0,
) -> FetchedJobDescription:
    """Open one job in an existing persistent context and extract its full description."""
    canonical = canonicalize_linkedin_url(url)
    match = re.search(r"/jobs/view/(\d+)", canonical or "")
    if not canonical or not match:
        raise ValueError("A canonical LinkedIn job URL is required")
    job_id = match.group(1)
    page = context.new_page()
    timed_out = False
    try:
        try:
            page.goto(canonical, wait_until="domcontentloaded", timeout=timeout_ms)
        except PlaywrightTimeout:
            timed_out = True

        current_url = page.url
        if is_linkedin_authwall(current_url):
            if interactive_wait_ms:
                recovered = _wait_for_interactive_recovery(
                    page,
                    canonical,
                    wait_ms=interactive_wait_ms,
                    navigation_timeout_ms=timeout_ms,
                )
                if recovered:
                    return recovered
            reason = "linkedin_checkpoint" if "/checkpoint" in current_url.lower() else "linkedin_authwall"
            status = "blocked" if reason == "linkedin_checkpoint" else "auth_required"
            return _failure(canonical, job_id, status, reason)

        for label in (r"show more", r"see more"):
            try:
                control = page.get_by_role("button", name=re.compile(label, re.I)).first
                if control.is_visible(timeout=800):
                    control.click(timeout=1500)
                    break
            except Exception:
                continue

        # JSON-LD is often available at DOMContentLoaded. Accept a complete/terminal result
        # immediately instead of waiting for a visual description selector that may not exist.
        try:
            initial = extract_job_from_html(page.content(), canonical)
            if initial.status in {"blocked", "auth_required"} and interactive_wait_ms:
                recovered = _wait_for_interactive_recovery(
                    page,
                    canonical,
                    wait_ms=interactive_wait_ms,
                    navigation_timeout_ms=timeout_ms,
                )
                if recovered:
                    return recovered
            if initial.status in {"fetched", "expired", "blocked", "auth_required"}:
                return initial
        except Exception:
            pass

        try:
            page.wait_for_function(
                """() => {
                    const known = document.querySelector(
                        '.jobs-description-content__text, .jobs-description__content, '
                        + '.show-more-less-html__markup, [data-test-job-description], '
                        + '[class*=jobs-description]'
                    );
                    const semantic = [...document.querySelectorAll('h1,h2,h3,h4')].some(
                        node => /^(about the job|job description|about this job)$/i.test(
                            (node.innerText || '').trim()
                        )
                    );
                    return known || semantic;
                }""",
                timeout=min(timeout_ms, 10_000),
            )
        except PlaywrightTimeout:
            pass

        try:
            result = extract_job_from_html(page.content(), canonical)
        except Exception:
            return _failure(canonical, job_id, "error", "extractor_error")
        if result.status in {"blocked", "auth_required"} and interactive_wait_ms:
            recovered = _wait_for_interactive_recovery(
                page,
                canonical,
                wait_ms=interactive_wait_ms,
                navigation_timeout_ms=timeout_ms,
            )
            if recovered:
                return recovered
        if timed_out and result.status == "incomplete":
            return _failure(canonical, job_id, "timeout", "page_load_timeout")
        return result
    finally:
        page.close()
