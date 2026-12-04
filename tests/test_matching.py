"""Unit tests for pure decision logic in jobapply.matching."""
import pytest

from jobapply.adapters.workday.urls import (
    is_workday_url as is_workday,
    stable_workday_url,
)
from jobapply.matching import (
    is_linkedin_authwall,
    unwrap_linkedin_safety_url,
    matches_previous_employer,
    find_qa_match,
    resolve_field_value,
)


# ----------------- is_workday -----------------

def test_is_workday_true_for_myworkdayjobs_host():
    assert is_workday("https://rbc.wd3.myworkdayjobs.com/en-US/job/123") is True


def test_is_workday_case_insensitive():
    assert is_workday("https://RBC.WD3.MyWorkdayJobs.COM/job") is True


def test_is_workday_false_for_linkedin():
    assert is_workday("https://www.linkedin.com/jobs/view/123") is False


def test_is_workday_false_for_none():
    assert is_workday(None) is False


@pytest.mark.parametrize(
    "url",
    [
        "http://rbc.wd3.myworkdayjobs.com/job/123",
        "https://evilmyworkdayjobs.com/job/123",
        "https://evil.example/?next=https://rbc.wd3.myworkdayjobs.com/job/123",
        "https://myworkdayjobs.com.evil.example/job/123",
        "https://user@rbc.wd3.myworkdayjobs.com/job/123",
        "https://rbc.wd3.myworkdayjobs.com:444/job/123",
    ],
)
def test_is_workday_rejects_unsafe_or_lookalike_urls(url):
    assert is_workday(url) is False


def test_is_workday_accepts_default_https_port_and_trailing_dot():
    assert is_workday("https://RBC.WD3.MyWorkdayJobs.com.:443/job/123") is True


def test_stable_workday_url_removes_session_material_and_fragment():
    url = (
        "https://rbc.wd3.myworkdayjobs.com/job/123?source=LinkedIn"
        "&session_token=secret&code=temporary#apply"
    )
    assert stable_workday_url(url) == (
        "https://rbc.wd3.myworkdayjobs.com/job/123?source=LinkedIn"
    )


def test_stable_workday_url_rejects_untrusted_host():
    assert stable_workday_url("https://evil.example/?next=myworkdayjobs.com") is None


# ----------------- is_linkedin_authwall -----------------

def test_authwall_true_for_signup_cold_join():
    url = "https://www.linkedin.com/signup/cold-join?source=jobs_registration"
    assert is_linkedin_authwall(url) is True


def test_authwall_true_for_login_and_authwall_and_checkpoint():
    assert is_linkedin_authwall("https://www.linkedin.com/login") is True
    assert is_linkedin_authwall("https://www.linkedin.com/authwall?trk=x") is True
    assert is_linkedin_authwall("https://ca.linkedin.com/checkpoint/lg/login") is True


def test_authwall_false_for_feed():
    assert is_linkedin_authwall("https://www.linkedin.com/feed/") is False


def test_authwall_false_for_none():
    assert is_linkedin_authwall(None) is False


def test_authwall_rejects_linkedin_lookalike_host():
    assert is_linkedin_authwall("https://linkedin.com.evil.example/login") is False


# ----------------- unwrap_linkedin_safety_url -----------------

def test_unwrap_decodes_real_url_from_safety_redirect():
    href = (
        "https://www.linkedin.com/safety/go/?url="
        "https%3A%2F%2Fbmo.wd3.myworkdayjobs.com%2Fen-US%2Fjob%2F123"
        "&trk=public_jobs"
    )
    assert unwrap_linkedin_safety_url(href) == "https://bmo.wd3.myworkdayjobs.com/en-US/job/123"


def test_unwrap_returns_plain_url_unchanged():
    url = "https://bmo.wd3.myworkdayjobs.com/en-US/job/123"
    assert unwrap_linkedin_safety_url(url) == url


def test_unwrap_does_not_trust_linkedin_lookalike_host():
    url = (
        "https://linkedin.com.evil.example/safety/go/?url="
        "https%3A%2F%2Frbc.wd3.myworkdayjobs.com%2Fjob%2F123"
    )
    assert unwrap_linkedin_safety_url(url) == url


def test_unwrap_handles_empty():
    assert unwrap_linkedin_safety_url("") == ""
    assert unwrap_linkedin_safety_url(None) is None


# ----------------- matches_previous_employer -----------------

def test_matches_previous_employer_substring_company_contains_entry():
    assert matches_previous_employer("RBC Capital Markets", ["RBC"]) is True


def test_matches_previous_employer_substring_entry_contains_company():
    assert matches_previous_employer("RBC", ["Royal Bank of Canada", "RBC"]) is True


def test_matches_previous_employer_case_insensitive():
    assert matches_previous_employer("example retail inc", ["Example Retail"]) is True


def test_matches_previous_employer_false_when_no_overlap():
    assert matches_previous_employer("Shopify", ["RBC", "Example Retail"]) is False


def test_matches_previous_employer_false_for_empty_inputs():
    assert matches_previous_employer("", ["RBC"]) is False
    assert matches_previous_employer("RBC", []) is False
    assert matches_previous_employer(None, None) is False


# ----------------- find_qa_match -----------------

QA = {
    "have you previously worked": "No",
    "are you legally authorized to work": "Yes",
    "do you require sponsorship": "No",
}


def test_find_qa_match_first_match_wins_case_insensitive():
    assert find_qa_match("Are You Legally Authorized To Work In Canada?", QA) == "Yes"


def test_find_qa_match_returns_none_when_no_substring_matches():
    assert find_qa_match("What is your favorite color?", QA) is None


def test_find_qa_match_previous_employer_override_to_yes():
    label = "Have you previously worked at this company?"
    assert find_qa_match(label, QA, is_previous_employer=True) == "Yes"


def test_find_qa_match_previous_employer_default_no_when_not_match():
    label = "Have you previously worked at this company?"
    assert find_qa_match(label, QA, is_previous_employer=False) == "No"


# ----------------- resolve_field_value -----------------

LOGIN = {"first_name": "Alex", "last_name": "Example", "email": "alex@example.com"}


def test_resolve_field_value_identity_label():
    assert resolve_field_value("Email Address", LOGIN, QA) == "alex@example.com"


def test_resolve_field_value_identity_first_name():
    assert resolve_field_value("First Name *", LOGIN, QA) == "Alex"


def test_resolve_field_value_falls_back_to_qa():
    assert resolve_field_value("Do you require sponsorship?", LOGIN, QA) == "No"


def test_resolve_field_value_none_when_unknown():
    assert resolve_field_value("Favorite color", LOGIN, QA) is None


# ----------------- phone-field mapping (regression: don't put the number everywhere) -----------------

PHONE_LOGIN = {"phone_country_code": "+1", "phone_number": "4165550100"}


def test_country_phone_code_maps_to_country_code_not_number():
    assert resolve_field_value("Country Phone Code*", PHONE_LOGIN, {}) == "+1"


def test_phone_number_maps_to_number():
    assert resolve_field_value("Phone Number*", PHONE_LOGIN, {}) == "4165550100"


def test_phone_extension_left_blank_not_filled_with_number():
    # No extension configured -> must NOT be filled with the phone number.
    assert resolve_field_value("Phone Extension", PHONE_LOGIN, {}) is None


def test_plain_phone_label_maps_to_number():
    assert resolve_field_value("Phone*", PHONE_LOGIN, {}) == "4165550100"


PREV_LOGIN = {"first_name": "Alex"}


def test_previous_employer_question_defaults_to_no():
    q = "Have you ever been employed previously by TD Bank or any of its affiliates?*"
    assert resolve_field_value(q, PREV_LOGIN, {}, is_previous_employer=False) == "No"


def test_previous_employer_question_yes_when_company_matches():
    q = "Have you worked with us before, including any company acquired by BMO?*"
    assert resolve_field_value(q, PREV_LOGIN, {}, is_previous_employer=True) == "Yes"


def test_previous_employer_question_variants_default_no():
    for q in [
        "Have you previously worked at this company?",
        "Have you previously been employed by us?",
        "Are you a former employee of the company?",
    ]:
        assert resolve_field_value(q, PREV_LOGIN, {}, is_previous_employer=False) == "No"


def test_non_previous_employer_field_is_not_forced():
    # A normal identity field must not be hijacked by the prev-employer rule.
    assert resolve_field_value("First Name*", PREV_LOGIN, {}, is_previous_employer=True) == "Alex"


def test_resolve_field_value_falls_back_to_qa_when_identity_value_absent():
    # Label matches identity key "country", but login has no country -> fall back to Q&A.
    login_without_country = {"first_name": "Alex"}
    qa = {"country": "Canada"}
    assert resolve_field_value("Country", login_without_country, qa) == "Canada"
