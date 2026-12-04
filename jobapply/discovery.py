"""Gmail -> local full-JD retrieval -> validated LLM screening -> Notion pipeline."""

from __future__ import annotations

import argparse
import base64
import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from bs4 import BeautifulSoup
from dotenv import load_dotenv
from notion_client import Client as NotionClient
from .browser import cleanup_invalid_profile_locks, launch_persistent_browser
from playwright.sync_api import sync_playwright
from pydantic import ValidationError

from .discovery_state import (
    load_state,
    record_outcome,
    retryable_urls,
    save_state,
    should_process,
)
from .discovery_report import DiscoveryRunStats, append_discovery_stats, format_run_stats
from .linkedin_jd import fetch_linkedin_jd
from .matching import is_linkedin_authwall
from .notion_io import create_job, fetch_all_job_urls, validate_job_schema
from .preferences import PreferencesError, apply_employer_policy, load_job_preferences
from .providers import ProviderError, create_provider
from .scoring import canonicalize_linkedin_url, extract_linkedin_urls, score_job
from .settings import DiscoverySettings, SettingsError


SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]
PROFILE_PATH = Path("profile.txt")
STATE_PATH = Path(".discovery_state.json")
DISCOVERY_REPORT_PATH = Path("logs/discovery-run-stats.xlsx")


@dataclass(frozen=True)
class GmailMessage:
    message_id: str
    body: str


def authenticate_gmail(credentials_path: Path, token_path: Path):
    """Authenticate lazily so pure discovery modules remain importable in unit tests."""
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow

    credentials = None
    if token_path.exists():
        credentials = Credentials.from_authorized_user_file(str(token_path), SCOPES)
    if not credentials or not credentials.valid:
        if credentials and credentials.expired and credentials.refresh_token:
            credentials.refresh(Request())
        else:
            flow = InstalledAppFlow.from_client_secrets_file(str(credentials_path), SCOPES)
            credentials = flow.run_local_server(port=0)
        token_path.parent.mkdir(parents=True, exist_ok=True)
        token_path.write_text(credentials.to_json())
        token_path.chmod(0o600)
    return credentials


def _decode_body(data: str) -> str:
    if not data:
        return ""
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + padding).decode("utf-8", errors="replace")


def extract_message_body(payload: dict) -> str:
    """Prefer plain text; fall back to HTML text to avoid duplicate MIME alternatives."""
    plain: list[str] = []
    html: list[str] = []

    def visit(part: dict) -> None:
        mime_type = part.get("mimeType", "")
        data = part.get("body", {}).get("data", "")
        if mime_type == "text/plain" and data:
            plain.append(_decode_body(data))
        elif mime_type == "text/html" and data:
            soup = BeautifulSoup(_decode_body(data), "html.parser")
            html.append(soup.get_text(separator=" "))
        for child in part.get("parts", []):
            visit(child)

    visit(payload)
    return " ".join(plain or html)


def get_label_id(service, label_name: str) -> str | None:
    data = service.users().labels().list(userId="me").execute()
    return next((label["id"] for label in data.get("labels", []) if label["name"] == label_name), None)


def get_messages(service, label_id: str, max_emails: int) -> list[GmailMessage]:
    data = service.users().messages().list(
        userId="me", labelIds=[label_id], maxResults=max_emails
    ).execute()
    messages: list[GmailMessage] = []
    for item in data.get("messages", []):
        message = service.users().messages().get(userId="me", id=item["id"]).execute()
        body = extract_message_body(message.get("payload", {}))[:15000]
        messages.append(GmailMessage(message_id=item["id"], body=body))
    return messages


def get_candidate_profile(path: Path = PROFILE_PATH) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return "- Location: [YOUR CITY]\n- Role: [YOUR ROLE]\n- Strengths: [YOUR SKILLS]"


def _matches_job(job, query: str | None) -> bool:
    if not query:
        return True
    haystack = " ".join((job.title or "", job.company or "", job.url)).casefold()
    return query.strip().casefold() in haystack


def _safe_scoring_error(exc: Exception) -> str:
    """Summarize failures without logging model output that may quote JD/profile text."""
    if isinstance(exc, ValidationError):
        return f"invalid structured output ({exc.error_count()} validation error(s))"
    if isinstance(exc, ProviderError):
        return str(exc)
    return str(exc)


def _ensure_headed_login(context) -> bool:
    """Allow an explicit headed run to refresh the local LinkedIn session once."""
    page = context.new_page()
    try:
        page.goto("https://www.linkedin.com/feed/", wait_until="domcontentloaded", timeout=30_000)
        if not is_linkedin_authwall(page.url):
            return True
        print(
            "LinkedIn login is required. Complete login in the visible browser, then press Enter "
            "here to verify the saved session."
        )
        input("> ")
        page.goto("https://www.linkedin.com/feed/", wait_until="domcontentloaded", timeout=30_000)
        return not is_linkedin_authwall(page.url)
    except Exception:
        return False
    finally:
        page.close()


def _run_discovery(
    *,
    max_emails: int,
    dry_run: bool,
    reprocess: bool,
    stats: DiscoveryRunStats,
    headed: bool = False,
    fetch_only: bool = False,
    match: str | None = None,
    retry_failed_fetches: bool = False,
    show_details: bool = False,
    direct_urls: list[str] | None = None,
) -> int:
    try:
        preferences = load_job_preferences()
    except PreferencesError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    settings = DiscoverySettings.from_environment()
    stats.provider = settings.llm_provider
    stats.model = settings.llm_model
    provider = None if fetch_only else create_provider(
        settings.llm_provider, settings.llm_api_key, settings.llm_model
    )
    notion = NotionClient(auth=settings.notion_token)
    try:
        validate_job_schema(notion, settings.notion_database_id)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    direct_urls = direct_urls or []
    if direct_urls:
        messages = []
    else:
        credentials = authenticate_gmail(
            settings.gmail_credentials_path, settings.gmail_token_path
        )
        from googleapiclient.discovery import build

        gmail = build("gmail", "v1", credentials=credentials)
        label_id = get_label_id(gmail, settings.gmail_label)
        if not label_id:
            print(f"Gmail label not found: {settings.gmail_label}", file=sys.stderr)
            return 2
        messages = get_messages(gmail, label_id, max_emails)
    stats.emails_read = len(messages)
    state = load_state(STATE_PATH)
    existing = {
        canonicalize_linkedin_url(url)
        for url in fetch_all_job_urls(notion, settings.notion_database_id)
    }
    profile = get_candidate_profile()

    source_ids: dict[str, str | None] = {}
    if direct_urls:
        source_ids.update({url: None for url in direct_urls})
    else:
        email_urls: list[str] = []
        for message in messages:
            message_urls = extract_linkedin_urls(message.body)
            email_urls.extend(message_urls)
            for url in message_urls:
                source_ids.setdefault(url, message.message_id)
        unique_email_urls = set(email_urls)
        stats.email_job_links = len(email_urls)
        stats.unique_email_jobs = len(unique_email_urls)
        stats.duplicate_email_links = len(email_urls) - len(unique_email_urls)
        stats.existing_in_notion = len(unique_email_urls & existing)
        stats.previously_processed = sum(
            1
            for url in unique_email_urls - existing
            if not should_process(
                state,
                url,
                reprocess=reprocess,
                retry_failed=retry_failed_fetches,
            )
        )
        for url in retryable_urls(state, retry_failed=retry_failed_fetches):
            source_ids.setdefault(url, None)

    candidates = [
        url
        for url in source_ids
        if (url not in existing or (url in direct_urls and (dry_run or fetch_only)))
        and should_process(
            state,
            url,
            reprocess=reprocess or (url in direct_urls and (dry_run or fetch_only)),
            retry_failed=retry_failed_fetches,
        )
    ]
    stats.candidate_urls = len(candidates)

    print(
        f"Provider={settings.llm_provider} model={settings.llm_model}; "
        f"messages={len(messages)}; candidate_urls={len(candidates)}; "
        f"dry_run={dry_run}; fetch_only={fetch_only}; headed={headed}"
    )
    if not candidates:
        print("Done. No new or retryable LinkedIn job URLs.")
        return 0

    saved = 0
    would_save = 0
    durable_writes = not dry_run and not fetch_only
    try:
        with sync_playwright() as playwright:
            removed_locks = cleanup_invalid_profile_locks()
            if removed_locks:
                print(f"Removed invalid stale Chromium lock file(s): {', '.join(removed_locks)}")
            context = launch_persistent_browser(playwright, headless=not headed)
            try:
                if headed and not _ensure_headed_login(context):
                    print("LinkedIn session could not be verified.", file=sys.stderr)
                    return 3

                for index, url in enumerate(candidates, 1):
                    print(f"[{index}/{len(candidates)}] fetching {url}")
                    result = fetch_linkedin_jd(context, url)
                    if result.status != "fetched":
                        if result.status == "expired":
                            stats.expired += 1
                        else:
                            stats.fetch_failed += 1
                        print(f"  fetch={result.status}; reason={result.reason_code}")
                        if durable_writes:
                            record_outcome(
                                state,
                                url,
                                result.status,
                                reason_code=result.reason_code,
                                source_message_id=source_ids.get(url),
                            )
                            save_state(state, STATE_PATH)
                        if result.status in {"auth_required", "blocked"}:
                            print(
                                "LinkedIn requires user action. Run discovery with --headed "
                                "to refresh or verify the session.",
                                file=sys.stderr,
                            )
                            return 3
                        continue

                    print(
                        f"  fetch=fetched; source={result.extraction_source}; "
                        f"jd_chars={len(result.description or '')}; "
                        f"job={result.title} @ {result.company}"
                    )
                    if not _matches_job(result, match):
                        print(f"  not matched by --match {match!r}; leaving retryable")
                        continue
                    if show_details:
                        print("\n--- VERIFIED FULL JD ---")
                        print(result.description)
                        print("--- END VERIFIED FULL JD ---\n")
                    if fetch_only:
                        print("  fetch-only: LLM and Notion writes skipped")
                        continue

                    try:
                        job = apply_employer_policy(
                            score_job(provider, result, profile), preferences
                        )
                    except (ProviderError, ValidationError, ValueError) as exc:
                        stats.scoring_failed += 1
                        print(f"  scoring failed: {_safe_scoring_error(exc)}", file=sys.stderr)
                        if durable_writes:
                            record_outcome(
                                state,
                                url,
                                "error",
                                reason_code="llm_or_validation_error",
                                source_message_id=source_ids.get(url),
                            )
                            save_state(state, STATE_PATH)
                        continue

                    stats.scored_successfully += 1
                    if job.recommendation == "Skip":
                        stats.skipped += 1
                        if show_details:
                            _print_score_details(job)
                        print(f"  filtered: {job.title} ({job.score}/12)")
                        if durable_writes:
                            record_outcome(
                                state,
                                url,
                                "skipped",
                                reason_code="llm_skip",
                                source_message_id=source_ids.get(url),
                            )
                            save_state(state, STATE_PATH)
                        existing.add(job.url)
                        continue

                    action = "would save" if dry_run else "saving"
                    if show_details:
                        _print_score_details(job)
                    print(f"  {action}: {job.title} @ {job.company} ({job.score}/12)")
                    would_save += 1
                    if durable_writes:
                        try:
                            create_job(notion, settings.notion_database_id, job.notion_record())
                        except Exception as exc:
                            stats.notion_write_failed += 1
                            print(f"  Notion write failed: {type(exc).__name__}", file=sys.stderr)
                            record_outcome(
                                state,
                                url,
                                "error",
                                reason_code="notion_write_error",
                                source_message_id=source_ids.get(url),
                            )
                            save_state(state, STATE_PATH)
                            continue
                        record_outcome(
                            state,
                            url,
                            "saved",
                            source_message_id=source_ids.get(url),
                        )
                        save_state(state, STATE_PATH)
                        saved += 1
                        stats.saved_to_notion += 1
                    existing.add(job.url)
                    if index < len(candidates):
                        time.sleep(1)
            finally:
                context.close()
    except Exception as exc:
        print(f"Browser startup or discovery failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 4

    if fetch_only:
        print("Done. Fetch-only mode completed; no LLM or durable writes were used.")
    elif dry_run:
        print(f"Done. Would save {would_save} job(s); no Notion or state writes were made.")
    else:
        print(f"Done. Saved {saved} job(s).")
    return 0


def run_discovery(
    *,
    max_emails: int,
    dry_run: bool,
    reprocess: bool,
    headed: bool = False,
    fetch_only: bool = False,
    match: str | None = None,
    retry_failed_fetches: bool = False,
    show_details: bool = False,
    direct_urls: list[str] | None = None,
) -> int:
    """Run discovery and always emit one console/Excel audit record."""
    mode = "fetch-only" if fetch_only else "dry-run" if dry_run else "live"
    stats = DiscoveryRunStats(mode=mode)
    exit_code = 1
    try:
        exit_code = _run_discovery(
            max_emails=max_emails,
            dry_run=dry_run,
            reprocess=reprocess,
            headed=headed,
            fetch_only=fetch_only,
            match=match,
            retry_failed_fetches=retry_failed_fetches,
            show_details=show_details,
            direct_urls=direct_urls,
            stats=stats,
        )
        return exit_code
    except SettingsError:
        exit_code = 2
        raise
    finally:
        stats.finish(exit_code)
        print(format_run_stats(stats))
        try:
            append_discovery_stats(DISCOVERY_REPORT_PATH, stats)
            print(f"Discovery statistics appended to {DISCOVERY_REPORT_PATH}")
        except Exception as exc:
            print(
                f"Discovery statistics Excel write failed: {type(exc).__name__}: {exc}",
                file=sys.stderr,
            )


def _print_score_details(job) -> None:
    print("--- SCORE DETAILS ---")
    for name, value in job.scores.model_dump().items():
        print(f"{name}: {value:g}/2")
        print(f"  evidence: {getattr(job.dimension_evidence, name)}")
    print(f"total: {job.score:g}/12")
    print(f"primary_work_type: {job.primary_work_type}")
    print(f"hard_gate: {job.hard_gate}")
    print(f"confidence: {job.confidence}")
    print(f"needs_review: {job.needs_review}")
    print(f"recommendation: {job.recommendation}")
    print(f"why_fit: {job.why_fit}")
    benchmark = job.benchmark_comparison
    print(f"benchmark_reference_job_id: {benchmark.reference_job_id}")
    print(f"benchmark_scope_similarity: {benchmark.scope_similarity}")
    print(f"  shared_scope: {benchmark.shared_scope}")
    print(f"  material_differences: {benchmark.material_differences}")
    print("requirements:")
    if job.requirements:
        for item in job.requirements:
            print(
                f"- [{item.severity}/{item.classification}/{item.candidate_assessment}] "
                f"{item.requirement}"
            )
            print(f"  JD: {item.jd_evidence}")
            print(f"  Candidate: {item.candidate_evidence}")
    else:
        print("- None")
    print("risk_flags:")
    if job.risk_flags:
        for flag in job.risk_flags:
            print(f"- {flag}")
    else:
        print("- None")
    print("--- END SCORE DETAILS ---")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Discover and score LinkedIn jobs from Gmail")
    parser.add_argument("--max-emails", type=int, default=10)
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Call Gmail/LLM/Notion reads but do not write Notion or discovery state",
    )
    parser.add_argument(
        "--reprocess",
        action="store_true",
        help="ignore terminal URL outcomes in local discovery state (Notion dedup still applies)",
    )
    parser.add_argument(
        "--headed",
        action="store_true",
        help="show Chromium and allow a one-time LinkedIn login/session refresh",
    )
    parser.add_argument(
        "--fetch-only",
        action="store_true",
        help="retrieve and validate complete JDs without calling an LLM or writing state/Notion",
    )
    parser.add_argument(
        "--match",
        help="after fetching, only process a title, company, or URL containing this text",
    )
    parser.add_argument(
        "--retry-failed-fetches",
        action="store_true",
        help="retry URL failures even after the normal attempt limit",
    )
    parser.add_argument(
        "--show-details",
        action="store_true",
        help="print the verified full JD and detailed score (dry-run/fetch-only only)",
    )
    parser.add_argument(
        "--url",
        action="append",
        default=[],
        help="process this exact LinkedIn job URL instead of reading Gmail (repeatable)",
    )
    args = parser.parse_args(argv)
    if args.max_emails < 1:
        parser.error("--max-emails must be at least 1")
    if args.show_details and not (args.dry_run or args.fetch_only):
        parser.error("--show-details requires --dry-run or --fetch-only")
    direct_urls = []
    for raw_url in args.url:
        canonical = canonicalize_linkedin_url(raw_url)
        if not canonical or not re.fullmatch(
            r"https://www\.linkedin\.com/jobs/view/\d+", canonical
        ):
            parser.error(f"--url is not a LinkedIn job URL: {raw_url}")
        if canonical not in direct_urls:
            direct_urls.append(canonical)

    # Per user policy, this is the only interaction with .env: load it into the process.
    load_dotenv()
    try:
        raise SystemExit(
            run_discovery(
                max_emails=args.max_emails,
                dry_run=args.dry_run,
                reprocess=args.reprocess,
                headed=args.headed,
                fetch_only=args.fetch_only,
                match=args.match,
                retry_failed_fetches=args.retry_failed_fetches,
                show_details=args.show_details,
                direct_urls=direct_urls,
            )
        )
    except SettingsError as exc:
        parser.error(str(exc))
