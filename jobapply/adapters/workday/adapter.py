"""Complete Workday ATS driver.

All Workday-specific URL, authentication, draft safety, DOM, navigation, review, and
submission behavior lives in this package. The outer runner only selects and invokes adapters.
"""

from __future__ import annotations

import re
import time
from dataclasses import replace
from pathlib import Path

from playwright.sync_api import TimeoutError as PlaywrightTimeout

from ...application_flow import assist_current_page
from ...settings import inject_workday_credentials
from .fields import audit_fields, extract_fields, fill_snapshot_answer
from .forms import (
    auto_fill_current_page,
    click_next,
    has_required_cover_letter,
    has_validation_errors,
    is_review_step,
    submit_application,
    upload_resume,
    wait_for_submission_result,
)
from .urls import is_workday_url, stable_workday_url
from ..base import ATSAdapter, ApplyOutcome, SUBMIT_UNVERIFIED_PREFIX


def page_signature(page):
    try:
        parts = [page.url]
        parts.extend(
            page.locator(
                'h1,h2,h3,[data-automation-id*="progress"], '
                '[aria-current="step"],label'
            ).evaluate_all(
                """els => els.filter(el => {
                    const style = getComputedStyle(el);
                    return style.visibility !== 'hidden' && style.display !== 'none'
                        && el.getClientRects().length > 0;
                }).slice(0, 40).map(el =>
                    (el.innerText || el.getAttribute('aria-label') || '').trim()
                )"""
            )
        )
        return "|".join(parts)
    except Exception:
        return ""


def wait_for_page_change(page, previous_signature, *, timeout=10000):
    deadline = time.monotonic() + timeout / 1000
    while time.monotonic() < deadline:
        if page_signature(page) != previous_signature:
            return True
        page.wait_for_timeout(100)
    return False


def is_application_step(page):
    try:
        headings = page.get_by_role(
            "heading",
            name=re.compile(
                r"^(My Information|My Experience|Application Questions|"
                r"Voluntary Disclosures|Self Identify|Review)$",
                re.I,
            ),
        )
        return any(
            headings.nth(index).is_visible() for index in range(headings.count())
        )
    except Exception:
        return False


def dismiss_cookie_banner(page):
    """Dismiss Workday's optional cookie overlay without accepting optional cookies."""
    try:
        decline = page.get_by_role(
            "button", name=re.compile(r"^Decline$", re.I)
        ).first
        if decline.count() > 0 and decline.is_visible(timeout=500):
            decline.click(timeout=2000)
            print("  browser: declined optional Workday cookies")
            return True
    except Exception:
        pass
    return False


def auto_sign_in(page, config):
    """Submit exactly one user-visible Workday Sign In action."""

    def wait_for_application_or_error(timeout=15000):
        deadline = time.monotonic() + timeout / 1000
        while time.monotonic() < deadline:
            if is_application_step(page):
                return "application"
            try:
                login_inputs = page.locator(
                    'form[data-automation-id^="signInForm"] '
                    'input[data-automation-id="email"]:visible'
                )
                apply_controls = page.get_by_role(
                    "button", name=re.compile(r"^Apply$", re.I)
                )
                if login_inputs.count() == 0 and any(
                    apply_controls.nth(index).is_visible()
                    for index in range(apply_controls.count())
                ):
                    return "authenticated_posting"
            except Exception:
                pass
            try:
                errors = page.get_by_text("Something went wrong", exact=True)
                if any(
                    errors.nth(index).is_visible()
                    for index in range(errors.count())
                ):
                    return "refresh_error"
            except Exception:
                pass
            try:
                alerts = page.locator('[role="alert"]:visible')
                if any(
                    (alerts.nth(index).inner_text() or "").strip()
                    for index in range(alerts.count())
                ):
                    return "auth_error"
            except Exception:
                pass
            page.wait_for_timeout(100)
        return "timeout"

    try:
        auth_selector = (
            'input[data-automation-id="verifyPassword"]:visible, '
            'form[data-automation-id^="signInForm"] '
            'input[data-automation-id="email"]:visible'
        )
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            if is_application_step(page):
                return True
            if page.locator(auth_selector).count() > 0:
                break
            page.wait_for_timeout(100)
        else:
            return False

        verify = page.locator('input[data-automation-id="verifyPassword"]:visible')
        if verify.count() > 0:
            print("  auth: Create Account detected; switching to Sign In")
            sign_in_links = page.get_by_role(
                "button", name=re.compile(r"^Sign In$", re.I)
            )
            visible_links = [
                sign_in_links.nth(index)
                for index in range(sign_in_links.count())
                if sign_in_links.nth(index).is_visible()
            ]
            if not visible_links:
                return False
            visible_links[-1].click(timeout=4000)
            verify.first.wait_for(state="hidden", timeout=5000)

        email = page.locator('input[data-automation-id="email"]:visible').last
        password = page.locator('input[data-automation-id="password"]:visible').last
        email.wait_for(state="visible", timeout=5000)
        password.wait_for(state="visible", timeout=5000)
        sign_in_form = email.locator("xpath=ancestor::form[1]")
        if sign_in_form.count() != 1:
            return False

        expected_email = str(config["login"]["email"]).strip()
        email.fill(expected_email, timeout=2500)
        if email.input_value(timeout=500).strip().casefold() != expected_email.casefold():
            return False
        print("  auth: target email verified")
        password.fill(config["login"]["password"], timeout=2500)
        if not password.input_value(timeout=500) or not email.evaluate(
            "el => el.checkValidity()"
        ):
            return False
        password.evaluate("el => el.blur()")
        page.wait_for_timeout(150)

        click_filter = sign_in_form.locator(
            '[data-automation-id="click_filter"][role="button"][aria-label="Sign In"]'
        )
        if click_filter.count() != 1 or not click_filter.is_visible():
            print("  auth: unique visible Sign In control was not found; no submit attempted")
            return False
    except Exception as exc:
        print(f"  auth: Sign In preparation failed ({type(exc).__name__})")
        return False

    print("  auth: clicking Workday's visible Sign In control once")
    try:
        click_filter.click(timeout=4000)
    except Exception as exc:
        print(f"  auth: Sign In click did not complete ({type(exc).__name__})")
        return False
    print("  auth: Sign In click completed; waiting for a verified page transition")

    result = wait_for_application_or_error(timeout=30000)
    if result in {"application", "authenticated_posting"}:
        return True
    if result == "refresh_error":
        print("  auth: Workday returned an error; not refreshing or retrying automatically")
    elif result == "auth_error":
        print("  auth: Workday displayed a Sign In error; no retry attempted")
    else:
        print("  auth: no verified page transition after Sign In; no retry attempted")
    return False


def choose_application_method(page, config):
    """Choose Last Application, or explicit resume autofill; never auto-select manual."""
    try:
        button = page.get_by_role(
            "button", name=re.compile(r"^Use My Last Application$", re.I)
        ).first
        button.wait_for(state="visible", timeout=10000)
        button.click(timeout=4000)
        print("  application method: Use My Last Application")
        return "last_application"
    except Exception:
        pass
    if config.get("upload_resume_early", False):
        try:
            button = page.get_by_role(
                "button", name=re.compile(r"^Autofill with Resume$", re.I)
            ).first
            if button.is_visible(timeout=2000):
                button.click(timeout=4000)
                try:
                    page.locator('input[type="file"]').first.wait_for(
                        state="attached", timeout=5000
                    )
                except PlaywrightTimeout:
                    pass
                upload_resume(page, config.get("resume_path"))
                print("  application method: Autofill with Resume")
                return "autofill_resume"
        except Exception:
            pass
    print("  application method: no safe automatic method selected")
    return None


def start_application(page, config):
    if is_application_step(page):
        return "already_in_form"
    try:
        page.wait_for_selector(
            'button:has-text("Apply"), a:has-text("Apply"), '
            'input[type="email"], [data-automation-id*="applicationForm"]',
            timeout=8000,
        )
    except PlaywrightTimeout:
        pass
    try:
        button = page.get_by_role(
            "button", name=re.compile(r"^Apply$", re.I)
        ).first
        if button.is_visible(timeout=2000):
            button.click(timeout=4000)
        else:
            link = page.get_by_role("link", name=re.compile(r"^Apply$", re.I)).first
            if link.is_visible(timeout=1200):
                link.click(timeout=4000)
    except Exception:
        pass
    return choose_application_method(page, config)


class WorkdayAdapter(ATSAdapter):
    name = "workday"

    @classmethod
    def prepare_runtime(cls, runtime):
        return replace(
            runtime,
            config=inject_workday_credentials(
                runtime.config,
                require_password=runtime.require_password,
            ),
        )

    def start_note(self, existing_notes):
        if (existing_notes or "").startswith(SUBMIT_UNVERIFIED_PREFIX):
            return existing_notes or ""
        return "Workday application opened; completion not yet confirmed"

    @classmethod
    def can_handle(cls, url):
        return is_workday_url(url)

    @classmethod
    def stable_url(cls, url):
        return stable_workday_url(url)

    def extract_fields(self, page):
        return extract_fields(page)

    def fill_snapshot_answer(self, page, field, answer):
        return fill_snapshot_answer(page, field, answer)

    def audit_fields(
        self,
        fields,
        *,
        failed_mapping_ids=None,
        unresolved_mapping_ids=None,
    ):
        return audit_fields(
            fields,
            failed_mapping_ids=failed_mapping_ids,
            unresolved_mapping_ids=unresolved_mapping_ids,
        )

    def click_next_if_safe(self, page, audit):
        if not audit.safe_to_advance:
            return False
        return click_next(page)

    def apply(
        self,
        page,
        url,
        job_title,
        *,
        current_company=None,
        auto=False,
        submit=False,
    ):
        config = self.runtime.config
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
        if not self.can_handle(page.url):
            return ApplyOutcome("incomplete", "Workday redirected to an untrusted hostname")
        dismiss_cookie_banner(page)

        initial_method = start_application(page, config)
        if initial_method is None:
            return ApplyOutcome(
                "incomplete", "No safe Workday application method was selected"
            )

        upload_early = bool(config.get("upload_resume_early", False))
        resume_hint = "" if upload_early else (
            "\n  (Resume parser prefill is OFF. The script will attach the configured resume "
            "only when a unique Resume/CV field appears.)"
        )
        if auto and auto_sign_in(page, config):
            print("  auto sign-in succeeded.")
        else:
            self.runtime.pause(
                f"Sign in or create an account for '{job_title}' in the browser.\n"
                f"  Complete any email verification or CAPTCHA.\n"
                f"  When you see the first application form page, return here.{resume_hint}"
            )

        if not is_application_step(page):
            authenticated_method = start_application(page, config)
            if authenticated_method is None and not is_application_step(page):
                return ApplyOutcome(
                    "incomplete",
                    "Signed in, but no safe Workday application method was selected",
                )

        step = 0
        resume_uploaded = False
        max_steps = 20
        while step < max_steps:
            step += 1
            print(f"  [step {step}] auto-filling...")
            try:
                page.locator("label, [data-automation-id]").first.wait_for(
                    state="attached", timeout=5000
                )
            except PlaywrightTimeout:
                pass
            if has_required_cover_letter(page):
                return ApplyOutcome(
                    "incomplete", "Required Cover Letter needs manual handling"
                )
            resume_uploaded = (
                upload_resume(page, config.get("resume_path")) or resume_uploaded
            )
            result = auto_fill_current_page(
                page,
                config,
                current_company=current_company,
                upload_resume_enabled=False,
            )
            unmatched = result["unmatched"]
            print(
                f"  [step {step}] filled {result['filled']}, skipped {result['skipped']} "
                f"(already correct); {len(unmatched)} unmatched required-looking labels"
            )

            assisted = assist_current_page(
                self,
                page,
                config,
                self.runtime.provider,
                deterministic_applied=result["applied"],
                current_company=current_company,
            )
            if assisted.mapping_error:
                print(
                    f"  [step {step}] LLM mapping unavailable; required-field audit remains active"
                )
            else:
                print(
                    f"  [step {step}] semantic mappings {assisted.mapped}; "
                    f"filled {assisted.filled}; already correct {assisted.skipped}"
                )
            audit = assisted.audit
            if not audit.safe_to_advance:
                preview = "; ".join(audit.blockers[:6])
                if auto:
                    return ApplyOutcome(
                        "incomplete",
                        f"Required fields blocked automatic advance: {preview}",
                    )
                self.runtime.pause(
                    f"Required fields must be completed before this page can advance: {preview}\n"
                    f"  Fill them in the browser, then return here."
                )
                audit = self.audit_fields(self.extract_fields(page))
                if not audit.safe_to_advance:
                    preview = "; ".join(audit.blockers[:6])
                    return ApplyOutcome(
                        "incomplete", f"Required fields remain incomplete: {preview}"
                    )

            if is_review_step(page):
                shot = self.runtime.screenshot_dir / f"review-{int(time.time())}.png"
                try:
                    page.screenshot(path=str(shot), full_page=True)
                except Exception:
                    pass
                resume_reminder = "" if resume_uploaded else (
                    "\n  Verify that the current resume is attached; no unique Resume/CV input "
                    "was available for verified upload."
                )
                if has_validation_errors(page):
                    return ApplyOutcome(
                        "incomplete", "Validation errors remain on the Review page"
                    )
                print(
                    f"  review summary: job={job_title}; "
                    f"company={current_company or '(unknown)'}"
                )
                resume_name = Path(config.get("resume_path") or "").name or "(not configured)"
                print(
                    f"  review summary: resume={resume_name}; "
                    f"verified_upload_this_run={'yes' if resume_uploaded else 'no'}"
                )
                print(f"  review summary: required_blockers={len(audit.blockers)}")
                if not submit:
                    self.runtime.pause(
                        f"REVIEW step reached. Screenshot: {shot}\n"
                        f"  Inspect the application in the browser. It will NOT be submitted."
                        f"{resume_reminder}"
                    )
                    return ApplyOutcome(
                        "review", "Review reached; submission not authorized"
                    )

                answer = input(
                    f"REVIEW step reached. Screenshot: {shot}\n"
                    f"Verify everything in the browser.{resume_reminder}\n"
                    "Submit this application? [y/N] "
                ).strip().casefold()
                if answer != "y":
                    return ApplyOutcome(
                        "review", "Review reached; user declined submission"
                    )
                if not submit_application(page):
                    return ApplyOutcome(
                        "incomplete", "Submit control could not be activated"
                    )
                submission_result = wait_for_submission_result(page)
                if submission_result == "confirmed":
                    return ApplyOutcome(
                        "submitted", "Workday confirmed application submission"
                    )
                if submission_result == "validation_error":
                    return ApplyOutcome(
                        "incomplete",
                        "Submit returned validation errors; manual review required",
                    )
                return ApplyOutcome(
                    "incomplete",
                    f"{SUBMIT_UNVERIFIED_PREFIX}: check email and Workday Candidate Home; "
                    "do not automatically resubmit",
                )

            signature = page_signature(page)
            advanced = self.click_next_if_safe(page, audit)
            changed = advanced and wait_for_page_change(page, signature)
            if not changed:
                preview = "; ".join(unmatched[:6]) or "(check the page for required fields)"
                if auto:
                    return ApplyOutcome(
                        "incomplete", "Verified next-page transition did not occur"
                    )
                self.runtime.pause(
                    "This page didn't advance — complete the required fields in the browser, "
                    f"then return here. Likely culprits: {preview}"
                )

        print(f"  ! Reached MAX_STEPS ({max_steps}) without reaching Review.")
        return ApplyOutcome(
            "incomplete", f"Reached maximum of {max_steps} form steps"
        )
