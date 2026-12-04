"""Generic CLI orchestration for LinkedIn discovery and ATS adapters.

This layer owns Notion state, LinkedIn URL resolution, runtime configuration, and adapter
selection. Platform-specific browser behavior belongs under ``jobapply.adapters``.
Secrets are loaded only at runtime; nothing reads configuration at module import time.
"""

from __future__ import annotations

import argparse
import datetime
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlparse, urlunparse

from dotenv import load_dotenv
from notion_client import Client as NotionClient
from playwright.sync_api import TimeoutError as PlaywrightTimeout
from playwright.sync_api import sync_playwright

from .adapters import AdapterRuntime, adapter_type_for_url, create_adapter
from .adapters.base import SUBMIT_UNVERIFIED_PREFIX
from .browser import cleanup_invalid_profile_locks, launch_persistent_browser
from .config import load_config
from .linkedin_apply import classify_apply_page
from .matching import is_linkedin_authwall
from .notion_io import (
    fetch_pending_apply_jobs,
    fetch_recoverable_apply_jobs,
    update_apply_record,
    validate_job_schema,
)
from .preferences import PreferencesError, load_job_preferences
from .providers import ProviderError, create_provider
from .settings import ProviderSettings, SettingsError

CONFIG_PATH = Path("apply_config.yaml")
SCREENSHOT_DIR = Path("screenshots")
LINKEDIN_FEED = "https://www.linkedin.com/feed/"
PAUSE_BANNER = (
    "\n" + "=" * 60 + "\n[PAUSE] {msg}\n"
    "  Press Enter to continue, or Ctrl+C to abort.\n" + "=" * 60 + "\n> "
)


def filter_jobs(jobs, query):
    """Return jobs whose title, company, or URL contains a case-insensitive query."""
    if not query:
        return jobs
    needle = query.casefold().strip()
    matches = []
    for job in jobs:
        if hasattr(job, "title"):
            searchable = " ".join(
                (job.url, job.title, job.company, job.apply_url or "")
            )
        else:
            searchable = " ".join(str(value) for value in job[1:])
        if needle in searchable.casefold():
            matches.append(job)
    return matches


def safe_url_for_log(url):
    """Remove query, fragment, and userinfo before a URL reaches terminal logs."""
    try:
        parsed = urlparse(url)
        host = (parsed.hostname or "").rstrip(".")
        if not host:
            return "(invalid URL)"
        port = f":{parsed.port}" if parsed.port else ""
        return urlunparse((parsed.scheme, host + port, parsed.path, "", "", ""))
    except (TypeError, ValueError):
        return "(invalid URL)"


def pause(msg):
    input(PAUSE_BANNER.format(msg=msg))


def submission_is_allowed(*, requested, recovery, notes):
    """Central safety gate for final Submit authorization."""
    return bool(
        requested
        and not recovery
        and not (notes or "").startswith(SUBMIT_UNVERIFIED_PREFIX)
    )


def ensure_linkedin_login(context):
    """Pause once when the persistent browser profile needs a LinkedIn login."""
    page = context.new_page()
    try:
        try:
            page.goto(LINKEDIN_FEED, wait_until="domcontentloaded", timeout=30000)
        except PlaywrightTimeout:
            pass
        if is_linkedin_authwall(page.url):
            pause(
                "Log into LinkedIn in the browser window, then return here.\n"
                "  Your session is saved to the persistent profile, so this is normally "
                "needed only once."
            )
    finally:
        page.close()


def resolve_apply_url(context, linkedin_url):
    """Resolve and classify one LinkedIn posting without clicking its off-site link."""
    page = context.new_page()
    try:
        try:
            page.goto(linkedin_url, wait_until="domcontentloaded", timeout=30000)
        except PlaywrightTimeout:
            if is_linkedin_authwall(page.url):
                return {"url": None, "state": "auth_required"}
            partial = classify_apply_page(page)
            return (
                partial
                if partial["state"] != "unknown"
                else {"url": None, "state": "retry"}
            )

        if is_linkedin_authwall(page.url):
            return {"url": None, "state": "auth_required"}

        for dismiss_label in ["Dismiss", "Not now", "Skip", "No thanks"]:
            try:
                page.get_by_role(
                    "button", name=re.compile(dismiss_label, re.I)
                ).first.click(timeout=1000)
            except Exception:
                pass

        try:
            page.wait_for_selector(
                'a[href*="/safety/go"], button:has-text("Easy Apply")',
                timeout=8000,
            )
        except PlaywrightTimeout:
            pass
        return classify_apply_page(page)
    finally:
        page.close()


def _record_resolution_state(notion, page_id, resolution, *, dry_run):
    """Handle terminal LinkedIn states; return True when the job is finished here."""
    state = resolution["state"]
    now = datetime.datetime.now(datetime.timezone.utc)
    if state == "expired":
        action = "would mark Expired" if dry_run else "marking Expired"
        print(f"  -> Expired posting (explicit notice); {action} in Notion.")
        if not dry_run:
            update_apply_record(
                notion,
                page_id,
                status="Expired",
                notes="LinkedIn explicitly reported that the posting expired",
                attempted_at=now,
            )
        return True
    if state == "easy_apply":
        print("  -> LinkedIn Easy Apply (apply manually in LinkedIn).")
        if not dry_run:
            update_apply_record(
                notion,
                page_id,
                status="Easy Apply",
                notes="Manual LinkedIn Easy Apply required",
                attempted_at=now,
            )
        return True
    if state == "unknown":
        reason = "LinkedIn apply control was not found"
        action = "would mark Expired" if dry_run else "marking Expired"
        print(f"  -> {reason}; {action}.")
        if not dry_run:
            update_apply_record(
                notion,
                page_id,
                status="Expired",
                notes=reason,
                attempted_at=now,
            )
        return True
    if state in {"retry", "auth_required"}:
        reason = {
            "retry": "LinkedIn page did not finish loading",
            "auth_required": "LinkedIn login/session refresh required",
        }[state]
        print(f"  -> {reason}; marking Retry.")
        if not dry_run:
            update_apply_record(
                notion,
                page_id,
                status="Retry",
                notes=reason,
                attempted_at=now,
            )
        return True
    return False


def _handle_outcome(notion, page_id, outcome):
    now = datetime.datetime.now(datetime.timezone.utc)
    if outcome.status == "submitted":
        update_apply_record(
            notion,
            page_id,
            status="Applied",
            notes=outcome.note,
            attempted_at=now,
            applied=True,
        )
        print("  applied.")
    elif outcome.status == "review":
        update_apply_record(
            notion,
            page_id,
            status="Ready for Review",
            notes=outcome.note,
            attempted_at=now,
        )
        print("  reached Review; not submitted.")
    else:
        update_apply_record(
            notion,
            page_id,
            status="Incomplete",
            notes=outcome.note or "Application did not reach Review",
            attempted_at=now,
        )
        print("  application remains Incomplete; automatic retry is disabled.")


def build_parser():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Resolve and classify URLs without writing Notion or opening applications",
    )
    parser.add_argument("--limit", type=int, default=None, help="Max jobs to process")
    parser.add_argument(
        "--match",
        help="Only process jobs whose title, company, or URL contains this text",
    )
    parser.add_argument(
        "--auto",
        action="store_true",
        help=(
            "Hands-off: adapter may auto sign-in and advance; stop at Review without "
            "submitting"
        ),
    )
    parser.add_argument(
        "--submit",
        action="store_true",
        help="Allow submission after an explicit confirmation at Review",
    )
    parser.add_argument(
        "--retry-failed",
        action="store_true",
        help="Also retry eligible score-qualified jobs currently marked Failed",
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help=(
            "Explicitly resume one Incomplete/Ready for Review job selected by --match "
            "(review-only; Submit remains disabled)"
        ),
    )
    return parser


def main():
    parser = build_parser()
    args = parser.parse_args()
    if args.resume and not args.match:
        parser.error("--resume requires --match so only one recoverable job is opened")

    load_dotenv()
    try:
        preferences = load_job_preferences()
    except PreferencesError as exc:
        sys.exit(str(exc))
    notion_token = os.getenv("NOTION_TOKEN")
    notion_database_id = os.getenv("NOTION_DATABASE_ID")
    if not (notion_token and notion_database_id):
        sys.exit("NOTION_TOKEN / NOTION_DATABASE_ID missing from environment (.env).")

    config = None
    provider = None
    if not args.dry_run:
        SCREENSHOT_DIR.mkdir(exist_ok=True)
        try:
            config = load_config(CONFIG_PATH)
            provider_name = os.getenv("LLM_PROVIDER", "openai").strip().lower()
            provider_settings = ProviderSettings.from_environment(provider_name)
            provider = create_provider(
                provider_settings.name,
                provider_settings.api_key,
                provider_settings.model,
            )
        except (SettingsError, ProviderError) as exc:
            sys.exit(str(exc))

    notion = NotionClient(auth=notion_token)
    try:
        validate_job_schema(notion, notion_database_id, include_apply=True)
    except ValueError as exc:
        sys.exit(str(exc))

    if args.resume:
        print("Fetching recoverable Apply/Priority Apply jobs with score >= 9 from Notion...")
        jobs = fetch_recoverable_apply_jobs(notion, notion_database_id)
    else:
        print("Fetching pending Apply/Priority Apply jobs with score >= 9 from Notion...")
        jobs = fetch_pending_apply_jobs(
            notion, notion_database_id, retry_failed=args.retry_failed
        )
    print(f"Found {len(jobs)} eligible job(s).")
    jobs = filter_jobs(jobs, args.match)
    if args.match:
        print(f"Matched {len(jobs)} job(s) for: {args.match}")
    excluded = [
        job for job in jobs if not preferences.allows_application_queue(job.company)
    ]
    jobs = [
        job for job in jobs if preferences.allows_application_queue(job.company)
    ]
    if excluded:
        print(
            f"Excluded {len(excluded)} job(s) by employer policy: "
            + ", ".join(sorted({job.company for job in excluded}))
        )
    print()
    if not jobs:
        return

    if args.resume:
        jobs = jobs[:1]
    elif args.limit:
        jobs = jobs[: args.limit]

    runtime = None
    if not args.dry_run:
        runtime = AdapterRuntime(
            config=config,
            provider=provider,
            pause=pause,
            screenshot_dir=SCREENSHOT_DIR,
            require_password=args.auto,
        )

    with sync_playwright() as playwright:
        removed_locks = cleanup_invalid_profile_locks()
        if removed_locks:
            print(
                "Removed invalid stale Chromium lock file(s): "
                + ", ".join(removed_locks)
            )
        context = launch_persistent_browser(playwright, headless=False)
        if not args.resume:
            ensure_linkedin_login(context)

        for index, job in enumerate(jobs, 1):
            page_id = job.page_id
            print(f"[{index}/{len(jobs)}] {job.title} @ {job.company}")
            print(f"  notion url: {job.url}")
            if args.resume:
                print(
                    f"  current status: {job.status}; note: {job.notes or '(none)'}"
                )

            if args.resume and adapter_type_for_url(job.apply_url):
                resolution = {"url": job.apply_url, "state": "offsite"}
            else:
                try:
                    resolution = resolve_apply_url(context, job.url)
                except Exception as exc:
                    print(f"  ! URL resolve failed: {type(exc).__name__}")
                    if not args.dry_run:
                        update_apply_record(
                            notion,
                            page_id,
                            status="Retry",
                            notes="LinkedIn URL resolution raised a temporary error",
                            attempted_at=datetime.datetime.now(datetime.timezone.utc),
                        )
                    continue

            if _record_resolution_state(
                notion, page_id, resolution, dry_run=args.dry_run
            ):
                continue

            final_url = resolution["url"]
            print(f"  apply url: {safe_url_for_log(final_url)}")
            adapter_type = adapter_type_for_url(final_url)
            if adapter_type is None:
                print("  -> Unsupported ATS (no adapter registered).")
                if not args.dry_run:
                    update_apply_record(
                        notion,
                        page_id,
                        status="Skipped-NotWorkday",
                        notes="Unsupported ATS; no adapter registered",
                        attempted_at=datetime.datetime.now(datetime.timezone.utc),
                    )
                continue

            persisted_apply_url = adapter_type.stable_url(final_url)
            if persisted_apply_url is None:
                print("  -> ATS URL failed persistence safety checks; marking Retry.")
                if not args.dry_run:
                    update_apply_record(
                        notion,
                        page_id,
                        status="Retry",
                        notes="ATS URL failed persistence safety checks",
                        attempted_at=datetime.datetime.now(datetime.timezone.utc),
                    )
                continue

            if args.dry_run:
                print(f"  -> {adapter_type.name} detected (dry-run, not applying).")
                continue

            effective_submit = submission_is_allowed(
                requested=args.submit,
                recovery=args.resume,
                notes=job.notes,
            )
            if args.resume and args.submit:
                print("  recovery mode is review-only; --submit is disabled for this run.")
            if (job.notes or "").startswith(SUBMIT_UNVERIFIED_PREFIX):
                effective_submit = False
                print("  prior Submit result is unverified; this run cannot submit again.")

            try:
                adapter = create_adapter(persisted_apply_url, runtime)
            except SettingsError as exc:
                sys.exit(str(exc))
            if adapter is None:
                update_apply_record(
                    notion,
                    page_id,
                    status="Retry",
                    notes="Registered ATS adapter could not be created",
                    attempted_at=datetime.datetime.now(datetime.timezone.utc),
                )
                continue

            try:
                update_apply_record(
                    notion,
                    page_id,
                    status="Incomplete",
                    apply_url=persisted_apply_url,
                    notes=adapter.start_note(job.notes),
                    attempted_at=datetime.datetime.now(datetime.timezone.utc),
                )
            except Exception as exc:
                print(
                    "  ! Could not persist safe start state: "
                    f"{type(exc).__name__}; not opening form."
                )
                continue

            apply_page = context.new_page()
            interrupted = False
            try:
                outcome = adapter.apply(
                    apply_page,
                    persisted_apply_url,
                    job.title,
                    current_company=job.company,
                    auto=args.auto,
                    submit=effective_submit,
                )
                _handle_outcome(notion, page_id, outcome)
            except KeyboardInterrupt:
                interrupted = True
                print("\n  ! Aborted by user. Leaving Incomplete to prevent automatic restart.")
                update_apply_record(
                    notion,
                    page_id,
                    status="Incomplete",
                    notes="Application interrupted by user; explicit resume required",
                    attempted_at=datetime.datetime.now(datetime.timezone.utc),
                )
                raise
            except Exception as exc:
                print(f"  ! Apply failed: {type(exc).__name__}")
                update_apply_record(
                    notion,
                    page_id,
                    status="Incomplete",
                    notes=(
                        f"Application stopped after {type(exc).__name__}; "
                        "explicit resume required"
                    ),
                    attempted_at=datetime.datetime.now(datetime.timezone.utc),
                )
            finally:
                if not interrupted:
                    try:
                        apply_page.close()
                    except Exception:
                        pass

        context.close()
