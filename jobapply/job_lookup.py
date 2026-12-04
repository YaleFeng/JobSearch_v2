"""Read-only lookup across Gmail alerts, discovery state, and Notion scores."""

from __future__ import annotations

import argparse
import re
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv
from notion_client import Client as NotionClient

from .discovery import authenticate_gmail, extract_message_body, get_label_id
from .discovery_state import job_id_from_url, load_state
from .scoring import canonicalize_linkedin_url, extract_linkedin_urls
from .settings import LookupSettings, SettingsError
from .validation import fetch_assessments


STATE_PATH = Path(".discovery_state.json")


@dataclass(frozen=True)
class LookupResult:
    url: str
    email_covered: bool
    email_evidence: str
    state_record: dict | None
    notion_assessment: dict | None

    @property
    def conclusion(self) -> str:
        recommendation = (self.notion_assessment or {}).get("recommendation")
        if recommendation == "Priority Apply":
            return "PRIORITY_APPLY"
        if recommendation in {"Apply", "Low Priority"}:
            return "SCORED_NOT_PRIORITY"
        if recommendation == "Skip":
            return "SCORED_SKIP"

        status = (self.state_record or {}).get("status")
        if status == "skipped":
            return "SCORED_SKIP"
        if status == "expired":
            return "EXPIRED_NOT_SCORED"
        if status == "saved":
            return "SAVED_NOT_FOUND_IN_NOTION"
        if status in {"timeout", "incomplete", "error", "auth_required", "blocked"}:
            return "PROCESSING_FAILED"
        if self.email_covered:
            return "COVERED_NOT_PROCESSED"
        return "NOT_COVERED_BY_EMAIL"


CONCLUSION_EXPLANATIONS = {
    "PRIORITY_APPLY": "It was scored and the final recommendation is Priority Apply.",
    "SCORED_NOT_PRIORITY": (
        "It was scored, but the final recommendation is Apply or Low Priority rather than "
        "Priority Apply."
    ),
    "SCORED_SKIP": "It was scored and the final recommendation was Skip.",
    "EXPIRED_NOT_SCORED": "LinkedIn reported the posting as expired before AI scoring.",
    "PROCESSING_FAILED": "Discovery found it, but retrieval or scoring did not finish successfully.",
    "COVERED_NOT_PROCESSED": (
        "A labeled alert email contains it, but no completed discovery outcome was found."
    ),
    "NOT_COVERED_BY_EMAIL": (
        "No labeled alert email contains this job and no prior score was found."
    ),
    "SAVED_NOT_FOUND_IN_NOTION": (
        "Local state says it was saved, but its active Notion assessment is no longer present."
    ),
}


def find_url_in_alerts(service, label_id: str, url: str) -> bool:
    """Search labeled Gmail messages for the exact canonical LinkedIn job URL."""
    job_id = job_id_from_url(url)
    data = service.users().messages().list(
        userId="me",
        labelIds=[label_id],
        q=job_id,
        maxResults=50,
    ).execute()
    for item in data.get("messages", []):
        message = service.users().messages().get(
            userId="me", id=item["id"], format="full"
        ).execute()
        body = extract_message_body(message.get("payload", {}))
        if url in extract_linkedin_urls(body):
            return True
    return False


def lookup_job(url: str, settings: LookupSettings) -> LookupResult:
    """Collect read-only evidence without fetching the JD or invoking an LLM."""
    state = load_state(STATE_PATH)
    state_record = state.get("jobs", {}).get(job_id_from_url(url))

    if state_record and state_record.get("source_message_id"):
        email_covered = True
        email_evidence = "local discovery state contains a source Gmail message"
    else:
        from googleapiclient.discovery import build

        credentials = authenticate_gmail(
            settings.gmail_credentials_path, settings.gmail_token_path
        )
        gmail = build("gmail", "v1", credentials=credentials)
        label_id = get_label_id(gmail, settings.gmail_label)
        if not label_id:
            raise SettingsError(f"Gmail label not found: {settings.gmail_label}")
        email_covered = find_url_in_alerts(gmail, label_id, url)
        email_evidence = (
            "exact URL found in a labeled Gmail alert"
            if email_covered
            else "exact URL not found in labeled Gmail alerts"
        )

    notion = NotionClient(auth=settings.notion_token)
    assessments = fetch_assessments(notion, settings.notion_database_id, [url])
    notion_assessment = assessments[0] if assessments else None
    return LookupResult(
        url=url,
        email_covered=email_covered,
        email_evidence=email_evidence,
        state_record=state_record,
        notion_assessment=notion_assessment,
    )


def print_result(result: LookupResult) -> None:
    print("LinkedIn job lookup")
    print(f"URL: {result.url}")
    print(f"Email alert coverage: {'Yes' if result.email_covered else 'No'}")
    print(f"Email evidence: {result.email_evidence}")

    if result.state_record:
        record = result.state_record
        print(f"Discovery state: {record.get('status') or 'unknown'}")
        print(f"State reason: {record.get('reason_code') or 'none'}")
        print(f"Last discovery attempt: {record.get('last_attempt') or 'unknown'}")
        print(f"Rubric version: {record.get('rubric_version') or 'unknown'}")
    else:
        print("Discovery state: Not found")

    if result.notion_assessment:
        assessment = result.notion_assessment
        print(
            "Notion assessment: "
            f"{assessment['title']} @ {assessment['company']}"
        )
        print(f"Fit Score: {assessment['score']}/12")
        print(f"Recommendation: {assessment['recommendation']}")
    else:
        print("Notion assessment: Not found")

    print(f"Conclusion: {result.conclusion}")
    print(f"Meaning: {CONCLUSION_EXPLANATIONS[result.conclusion]}")
    if result.conclusion in {
        "NOT_COVERED_BY_EMAIL",
        "COVERED_NOT_PROCESSED",
        "PROCESSING_FAILED",
        "SAVED_NOT_FOUND_IN_NOTION",
    }:
        print("Score this exact posting with:")
        print(f'.venv/bin/python discover.py --url "{result.url}"')


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Check whether one LinkedIn job was covered and how it was scored"
    )
    parser.add_argument("url", help="LinkedIn /jobs/view/<job-id> URL")
    args = parser.parse_args(argv)
    canonical = canonicalize_linkedin_url(args.url)
    if not canonical or not re.fullmatch(
        r"https://www\.linkedin\.com/jobs/view/\d+", canonical
    ):
        parser.error(f"not a LinkedIn job URL: {args.url}")

    # Per user policy, load .env into the process without directly inspecting it.
    load_dotenv()
    try:
        print_result(lookup_job(canonical, LookupSettings.from_environment()))
    except SettingsError as exc:
        parser.error(str(exc))
