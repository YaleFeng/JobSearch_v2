"""Workday-specific form controls and deterministic fast-path filling.

Uses resilient, user-facing locators (get_by_label / get_by_role) and Playwright's
auto-waiting — no brittle XPath. Pure decision logic lives in jobapply.matching.
"""

import re
from pathlib import Path

from playwright.sync_api import TimeoutError as PlaywrightTimeout

from ...diff_engine import needs_update
from ...matching import (
    matches_previous_employer,
    resolve_field_value,
)


_HONEYPOT_LABEL = re.compile(
    r"robots? only|do not (?:enter|fill)|leave (?:this )?(?:field )?blank|honeypot",
    re.I,
)


def _file_input_description(file_input):
    """Return safe structural text used to distinguish Resume from Cover Letter inputs."""
    try:
        return file_input.evaluate(
            """el => [
                el.getAttribute('aria-label') || '',
                el.getAttribute('name') || '',
                el.getAttribute('data-automation-id') || '',
                el.id || '',
                ...Array.from(el.labels || []).map(label => label.innerText || ''),
                (el.closest('section,fieldset,[role=group],div') || {}).innerText || ''
            ].join(' ').slice(0, 1000)"""
        )
    except Exception:
        return ""


def _is_resume_input(file_input):
    text = _file_input_description(file_input)
    if re.search(r"cover\s*letter|supporting\s+document", text, re.I):
        return False
    return bool(re.search(r"\bresume\b|curriculum\s+vitae|(?:^|\W)cv(?:\W|$)", text, re.I))


def uploaded_filename(file_input):
    try:
        return file_input.evaluate(
            "el => el.files && el.files.length === 1 ? el.files[0].name : ''"
        )
    except Exception:
        return ""


def upload_resume(page, resume_path):
    """Attach a resume only when exactly one explicit Resume/CV file input is present."""
    if not resume_path or not Path(resume_path).exists():
        return False
    inputs = page.locator('input[type="file"]')
    candidates = []
    for i in range(inputs.count()):
        candidate = inputs.nth(i)
        try:
            if _is_resume_input(candidate):
                candidates.append(candidate)
        except Exception:
            continue
    if len(candidates) != 1:
        return False
    target = candidates[0]
    expected = Path(resume_path).name
    if uploaded_filename(target) == expected:
        return True
    try:
        target.set_input_files(resume_path, timeout=3000)
    except Exception:
        return False
    if uploaded_filename(target) != expected:
        return False
    print("    uploaded configured resume to the verified Resume/CV field")
    return True


def has_required_cover_letter(page):
    """Return True only for a visibly required Cover Letter input."""
    for label in page.locator("label").all():
        try:
            text = (label.inner_text() or "").strip()
            # Reject unrelated labels before resolving an associated control. Workday pages
            # contain many decorative/unassociated labels; get_by_label() can otherwise spend
            # the full default timeout on every one of them.
            if not re.search(r"cover\s*letter", text, re.I):
                continue
            if "*" in text or "required" in text.lower():
                return True
            controls = page.get_by_label(text, exact=False)
            if controls.count() != 1:
                continue
            control = controls.first
            aria_required = control.get_attribute("aria-required", timeout=500) == "true"
            required = control.get_attribute("required", timeout=500) is not None
            if aria_required or required:
                return True
        except Exception:
            continue
    return False


def _question_scope(label):
    """Return the nearest container that owns the labelled question, when identifiable."""
    try:
        scope = label.locator(
            "xpath=ancestor::*[self::fieldset or @role='group' or "
            ".//input[@type='radio'] or .//*[@role='radio']][1]"
        )
        if scope.count() == 1:
            return scope
    except Exception:
        pass
    return None


def _field_completion_state(page, label, text):
    """Return True/False for verifiable completion, or None when structure is ambiguous."""
    try:
        controls = page.get_by_label(text, exact=False)
        if controls.count() == 1:
            control = controls.first
            if not control.is_visible():
                return None
            role = (control.get_attribute("role", timeout=300) or "").lower()
            input_type = (control.get_attribute("type", timeout=300) or "").lower()
            if role in {"radio", "checkbox"} or input_type in {"radio", "checkbox"}:
                return control.is_checked()
            try:
                return bool(control.input_value(timeout=300).strip())
            except Exception:
                pass
            selected = control.get_attribute("aria-valuetext", timeout=300)
            if selected:
                return True
            visible_text = (control.inner_text(timeout=300) or "").strip()
            if visible_text and not re.search(r"select (?:one|an option)", visible_text, re.I):
                return True

        scope = _question_scope(label)
        if scope is not None:
            if scope.locator(
                'input:checked, [role="radio"][aria-checked="true"], '
                '[role="checkbox"][aria-checked="true"]'
            ).count() > 0:
                return True
            visible_controls = scope.locator("input:visible, textarea:visible, select:visible")
            if visible_controls.count() > 0:
                values = []
                for index in range(visible_controls.count()):
                    try:
                        values.append(
                            visible_controls.nth(index).input_value(timeout=300).strip()
                        )
                    except Exception:
                        return None
                return all(values)
    except Exception:
        return None
    return None


def try_choice(page, value, *, label=None):
    """For Yes/No (radio or button) questions, click the option matching `value`.

    Prefer the current question's fieldset/group.  If no reliable scope exists, only click
    when exactly one matching option exists on the entire page.  This prevents one question's
    Yes/No answer from being applied to another question.
    """
    scope = _question_scope(label) if label is not None else None
    for role in ("radio", "button"):
        try:
            root = scope or page
            opt = root.get_by_role(
                role, name=re.compile(rf"^{re.escape(str(value))}$", re.I)
            )
            if opt.count() == 1:
                opt.first.click(timeout=2000)
                return True
        except Exception:
            continue
    return False


def fill_input_for_label(page, label_text, value):
    try:
        el = page.get_by_label(label_text, exact=False).first
        el.fill(str(value), timeout=2500)
        return True
    except Exception:
        return False


def fill_if_changed(page, label_text, value):
    """Fill the labelled input only when its current value differs from `value`.

    Returns "filled" (we typed it), "skipped" (already correct — no .fill()), or
    "failed" (not a simple text input, e.g. a custom dropdown — caller may try_dropdown).
    """
    try:
        el = page.get_by_label(label_text, exact=False).first
        current = el.input_value(timeout=2000)
    except Exception:
        return "failed"
    if not needs_update(current, value):
        return "skipped"
    try:
        el.fill(str(value), timeout=2500)
        return "filled"
    except Exception:
        return "failed"


def try_dropdown(page, label_text, value):
    try:
        btn = page.get_by_role("button", name=re.compile(re.escape(label_text[:30]), re.I)).first
        btn.click(timeout=2500)
        page.wait_for_selector('[role="listbox"], [role="option"]', timeout=2500)
        page.get_by_role("option", name=re.compile(re.escape(str(value)), re.I)).first.click(timeout=2500)
        print(f"    selected configured option for '{label_text[:50]}'")
        return True
    except Exception:
        return False


def auto_fill_current_page(
    page, config, *, current_company=None, upload_resume_enabled=True
):
    """Walk visible labels and fill from the identity/Q&A maps, only where values differ.

    Returns a dict: {
        "filled":    count of fields actually (re)typed,
        "skipped":   count already showing the desired value (no .fill() issued),
        "unmatched": list of required-looking labels with no known value,
        "applied":   {label: value} for every field we have a value for (for the cache),
    }
    """
    login = config.get("login", {})
    qa = config.get("qa", {})
    prev_employers = config.get("previous_employers", []) or []
    is_prev = matches_previous_employer(current_company, prev_employers)

    # Respect the explicit early-upload policy. A later attachment/review step can still be
    # completed manually when this is disabled.
    if upload_resume_enabled:
        upload_resume(page, config.get("resume_path"))

    filled = 0
    skipped = 0
    unmatched = []
    applied = {}

    labels = page.locator("label").all()
    for label in labels:
        try:
            if not label.is_visible():
                continue
            text = (label.inner_text() or "").strip()
        except Exception:
            continue
        if not text or len(text) > 200:
            continue
        if _HONEYPOT_LABEL.search(text):
            continue

        value = resolve_field_value(text, login, qa, is_previous_employer=is_prev)

        if value is None:
            looks_required = "*" in text or "required" in text.lower()
            if not looks_required:
                try:
                    controls = page.get_by_label(text, exact=False)
                    if controls.count() == 1:
                        control = controls.first
                        looks_required = (
                            control.get_attribute("aria-required", timeout=500) == "true"
                            or control.get_attribute("required", timeout=500) is not None
                        )
                except Exception:
                    pass
            if looks_required and _field_completion_state(page, label, text) is False:
                unmatched.append(text)
            continue

        applied[text] = str(value)
        outcome = fill_if_changed(page, text[:80], value)
        if outcome == "filled":
            filled += 1
            print(f"    filled configured value for '{text[:60]}'")
        elif outcome == "skipped":
            skipped += 1
            print(f"    skipped (already correct) '{text[:60]}'")
        elif try_dropdown(page, text, value):
            filled += 1
        elif try_choice(page, value, label=label):  # scoped Yes/No radio or button
            filled += 1
            print(f"    chose configured answer for '{text[:50]}'")

    return {"filled": filled, "skipped": skipped, "unmatched": unmatched, "applied": applied}


def click_next(page):
    """Click a Save / Continue / Next button. Returns True if one was clicked."""
    for pattern in ["Save and Continue", "Save & Continue", "Continue", "Next"]:
        try:
            btn = page.get_by_role("button", name=re.compile(rf"^{pattern}$", re.I)).first
            if btn.is_visible(timeout=1200):
                btn.click(timeout=3000)
                return True
        except Exception:
            continue
    return False


def is_review_step(page):
    """True when the current step is the final Review page."""
    try:
        if page.locator('[data-automation-id*="reviewModule"], [data-automation-id*="review-"]').count() > 0:
            return True
        if page.get_by_role("heading", name=re.compile(r"^Review$", re.I)).count() > 0:
            return True
    except Exception:
        pass
    return False


def submit_application(page):
    """Click the Submit button. Returns True if one was clicked."""
    for pattern in ["Submit Application", "Submit"]:
        try:
            btn = page.get_by_role("button", name=re.compile(rf"^{pattern}$", re.I)).first
            if btn.is_visible(timeout=1500):
                btn.click(timeout=4000)
                return True
        except Exception:
            continue
    return False


_SUBMISSION_SUCCESS = re.compile(
    r"application (?:has been )?submitted|thank you for applying|"
    r"application (?:has been )?received|we received your application",
    re.I,
)
_VALIDATION_ERROR = re.compile(
    r"please (?:fix|correct|complete)|required field|there (?:is|are) .* error|"
    r"something went wrong|unable to submit",
    re.I,
)


def has_validation_errors(page):
    try:
        if page.locator('[role="alert"], [aria-invalid="true"]').count() > 0:
            return True
        text = page.locator("body").inner_text(timeout=1500)
        return bool(_VALIDATION_ERROR.search(text))
    except Exception:
        return False


def is_submission_confirmed(page):
    """Return True only when the page contains an explicit application success signal."""
    try:
        text = page.locator("body").inner_text(timeout=1500)
        return bool(_SUBMISSION_SUCCESS.search(text))
    except Exception:
        return False


def wait_for_submission_result(page, *, timeout=15000):
    """Return ``confirmed``, ``validation_error``, or ``unknown`` after Submit."""
    try:
        page.wait_for_function(
            """() => {
                const text = document.body?.innerText || '';
                return /application (has been )?submitted|thank you for applying|application (has been )?received|we received your application|please (fix|correct|complete)|required field|something went wrong|unable to submit/i.test(text)
                    || document.querySelector('[role="alert"], [aria-invalid="true"]');
            }""",
            timeout=timeout,
        )
    except PlaywrightTimeout:
        pass
    if is_submission_confirmed(page):
        return "confirmed"
    if has_validation_errors(page):
        return "validation_error"
    return "unknown"
