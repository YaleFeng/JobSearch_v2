"""Playwright tests for form-filling logic, run against local Workday-shaped fixtures.

Real Chromium, real DOM, resilient locators (get_by_label / get_by_role) — no mocks.
"""
from jobapply.adapters.workday.forms import (
    auto_fill_current_page,
    click_next,
    has_required_cover_letter,
    has_validation_errors,
    is_review_step,
    is_submission_confirmed,
    submit_application,
    upload_resume,
    wait_for_submission_result,
)
from jobapply.linkedin_apply import classify_apply_page, find_offsite_apply_href


def make_config():
    return {
        "login": {
            "first_name": "Alex",
            "last_name": "Example",
            "email": "alex@example.com",
        },
        "qa": {},
        "previous_employers": [],
        "resume_path": None,
    }


# ----------------- auto_fill_current_page -----------------

def test_auto_fill_fills_known_identity_fields(form_page):
    result = auto_fill_current_page(form_page, make_config())
    assert result["filled"] == 3
    assert form_page.locator("#fn").input_value() == "Alex"
    assert form_page.locator("#ln").input_value() == "Example"
    assert form_page.locator("#em").input_value() == "alex@example.com"


def test_auto_fill_reports_required_unmatched_label(form_page):
    result = auto_fill_current_page(form_page, make_config())
    assert any("Favorite color" in label for label in result["unmatched"])


def test_auto_fill_leaves_unknown_field_blank(form_page):
    auto_fill_current_page(form_page, make_config())
    assert form_page.locator("#color").input_value() == ""


def test_auto_fill_skips_field_already_correct(form_page):
    # Pre-fill First Name with the desired value; auto-fill should skip it, not re-type.
    form_page.locator("#fn").fill("Alex")
    result = auto_fill_current_page(form_page, make_config())
    assert result["skipped"] >= 1
    assert result["filled"] == 2  # only Last Name + Email still needed filling
    assert form_page.locator("#fn").input_value() == "Alex"


def test_auto_fill_returns_applied_values_for_cache(form_page):
    result = auto_fill_current_page(form_page, make_config())
    assert result["applied"]["First Name *"] == "Alex"
    assert result["applied"]["Email *"] == "alex@example.com"


# ----------------- click_next -----------------

def test_click_next_finds_save_and_continue(form_page):
    assert click_next(form_page) is True


def test_click_next_false_when_no_nav_button(review_page):
    # Review step has only Submit, no Save/Continue/Next.
    assert click_next(review_page) is False


# ----------------- is_review_step -----------------

def test_is_review_step_true_on_review_page(review_page):
    assert is_review_step(review_page) is True


def test_is_review_step_false_on_form_page(form_page):
    assert is_review_step(form_page) is False


# ----------------- submit_application -----------------

def test_submit_application_clicks_submit(review_page):
    assert submit_application(review_page) is True


def test_submit_application_false_when_no_submit(form_page):
    assert submit_application(form_page) is False


def test_submission_confirmation_requires_explicit_success(page):
    page.set_content("<main><h1>Thank you for applying</h1></main>")
    assert is_submission_confirmed(page) is True
    assert wait_for_submission_result(page, timeout=50) == "confirmed"


def test_submission_validation_error_is_not_success(page):
    page.set_content("<main><div role='alert'>Please correct the required field.</div></main>")
    assert is_submission_confirmed(page) is False
    assert has_validation_errors(page) is True
    assert wait_for_submission_result(page, timeout=50) == "validation_error"


def test_submission_without_signal_remains_unknown(page):
    page.set_content("<main><p>Review your information.</p></main>")
    assert wait_for_submission_result(page, timeout=50) == "unknown"


# ----------------- upload_resume -----------------

def test_upload_resume_sets_file_input(form_page, tmp_path):
    resume = tmp_path / "resume.pdf"
    resume.write_bytes(b"%PDF-1.4 fake")
    assert upload_resume(form_page, str(resume)) is True
    # The file input now holds one file.
    count = form_page.evaluate("document.querySelector('#resume').files.length")
    assert count == 1


def test_upload_resume_false_for_missing_path(form_page):
    assert upload_resume(form_page, "/no/such/file.pdf") is False


def test_upload_resume_uses_resume_field_and_leaves_cover_letter_empty(page, tmp_path):
    page.set_content(
        """
        <label for='cover'>Cover Letter</label><input id='cover' type='file'>
        <label for='resume'>Resume/CV</label><input id='resume' type='file'>
        """
    )
    resume = tmp_path / "resume.pdf"
    resume.write_bytes(b"%PDF-1.4 fake")
    assert upload_resume(page, str(resume)) is True
    assert page.evaluate("document.querySelector('#resume').files[0].name") == "resume.pdf"
    assert page.evaluate("document.querySelector('#cover').files.length") == 0


def test_upload_resume_refuses_ambiguous_resume_fields(page, tmp_path):
    page.set_content(
        """
        <label for='resume1'>Resume</label><input id='resume1' type='file'>
        <label for='resume2'>CV</label><input id='resume2' type='file'>
        """
    )
    resume = tmp_path / "resume.pdf"
    resume.write_bytes(b"%PDF-1.4 fake")
    assert upload_resume(page, str(resume)) is False
    assert page.locator('input[type="file"]').evaluate_all(
        "els => els.every(el => el.files.length === 0)"
    )


def test_required_cover_letter_detected_but_optional_is_not(page):
    page.set_content(
        "<label for='cover'>Cover Letter *</label><input id='cover' type='file' required>"
    )
    assert has_required_cover_letter(page) is True
    page.set_content(
        "<label for='cover'>Cover Letter (Optional)</label><input id='cover' type='file'>"
    )
    assert has_required_cover_letter(page) is False


def test_cover_letter_check_ignores_unassociated_decorative_labels(page):
    page.set_content(
        """
        <label>Decorative Workday heading</label>
        <label for='name'>Name</label><input id='name'>
        <label for='cover'>Cover Letter (Optional)</label><input id='cover' type='file'>
        """
    )
    assert has_required_cover_letter(page) is False


def test_prefilled_unknown_required_field_is_not_reported_unmatched(page):
    page.set_content(
        "<label for='company'>Company*</label><input id='company' value='Existing employer'>"
    )
    result = auto_fill_current_page(page, make_config())
    assert result["unmatched"] == []


def test_unknown_required_empty_field_is_reported_unmatched(page):
    page.set_content("<label for='company'>Company*</label><input id='company' value=''>")
    result = auto_fill_current_page(page, make_config())
    assert result["unmatched"] == ["Company*"]


def test_honeypot_field_is_never_touched_or_reported(page):
    page.set_content(
        """
        <label for='trap'>Enter website. This input is for robots only, do not enter it.</label>
        <input id='trap' required value=''>
        """
    )
    config = make_config()
    config["login"]["website_url"] = "https://example.com"
    result = auto_fill_current_page(page, config)
    assert page.locator("#trap").input_value() == ""
    assert result["filled"] == 0
    assert result["unmatched"] == []


def test_auto_fill_respects_disabled_resume_upload(form_page, tmp_path):
    resume = tmp_path / "resume.pdf"
    resume.write_bytes(b"%PDF-1.4 fake")
    config = make_config()
    config["resume_path"] = str(resume)
    auto_fill_current_page(form_page, config, upload_resume_enabled=False)
    count = form_page.evaluate("document.querySelector('#resume').files.length")
    assert count == 0


def test_auto_fill_scopes_repeated_yes_no_options_to_each_question(page):
    page.set_content(
        """
        <div role="group" aria-labelledby="authorized-question">
          <label id="authorized-question">Are you legally authorized to work? *</label>
          <label><input type="radio" name="authorized" value="yes">Yes</label>
          <label><input type="radio" name="authorized" value="no">No</label>
        </div>
        <div role="group" aria-labelledby="sponsorship-question">
          <label id="sponsorship-question">Do you require sponsorship? *</label>
          <label><input type="radio" name="sponsorship" value="yes">Yes</label>
          <label><input type="radio" name="sponsorship" value="no">No</label>
        </div>
        """
    )
    config = make_config()
    config["qa"] = {
        "legally authorized": "Yes",
        "require sponsorship": "No",
    }
    result = auto_fill_current_page(page, config)
    assert result["filled"] == 2
    assert page.locator('input[name="authorized"][value="yes"]').is_checked()
    assert page.locator('input[name="sponsorship"][value="no"]').is_checked()
    assert not page.locator('input[name="authorized"][value="no"]').is_checked()
    assert not page.locator('input[name="sponsorship"][value="yes"]').is_checked()


# ----------------- find_offsite_apply_href (logged-in LinkedIn) -----------------

def test_find_offsite_apply_href_returns_unwrapped_workday_url(linkedin_offsite_page):
    href = find_offsite_apply_href(linkedin_offsite_page)
    assert href == (
        "https://bmo.wd3.myworkdayjobs.com/en-US/External/job/"
        "Toronto-ON-CAN/Manager_R000000001?source=Social_Linkedin"
    )


def test_find_offsite_apply_href_none_for_easy_apply(linkedin_easyapply_page):
    assert find_offsite_apply_href(linkedin_easyapply_page) is None


# ----------------- classify_apply_page (offsite / easy_apply / expired) -----------------

def test_classify_offsite_returns_url(linkedin_offsite_page):
    result = classify_apply_page(linkedin_offsite_page)
    assert result["state"] == "offsite"
    assert "bmo.wd3.myworkdayjobs.com" in result["url"]


def test_classify_easy_apply(linkedin_easyapply_page):
    result = classify_apply_page(linkedin_easyapply_page)
    assert result["state"] == "easy_apply"
    assert result["url"] is None


def test_classify_expired_requires_positive_notice(linkedin_expired_page):
    # Expired only when LinkedIn shows the "no longer accepting applications" notice.
    result = classify_apply_page(linkedin_expired_page)
    assert result["state"] == "expired"
    assert result["url"] is None


def test_classify_expired_recognizes_no_longer_available(page):
    page.set_content("<main><p>This job is no longer available.</p></main>")
    assert classify_apply_page(page)["state"] == "expired"


def test_classify_expired_recognizes_position_filled(page):
    page.set_content("<main><p>The position has been filled.</p></main>")
    assert classify_apply_page(page)["state"] == "expired"


def test_classify_unknown_when_no_signals(linkedin_unknown_page):
    # No link, no Easy Apply, no expiry notice -> unknown (never archive; retry later).
    result = classify_apply_page(linkedin_unknown_page)
    assert result["state"] == "unknown"
    assert result["url"] is None
