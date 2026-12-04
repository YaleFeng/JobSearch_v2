"""Offline full-JD extraction tests using sanitized LinkedIn-shaped fixtures."""

from pathlib import Path

from jobapply.linkedin_jd import (
    description_is_complete,
    extract_job_from_html,
    fetch_linkedin_jd,
)


FIXTURES = Path(__file__).parent / "fixtures"
URL = "https://www.linkedin.com/jobs/view/123456"


def extract(name):
    return extract_job_from_html((FIXTURES / name).read_text(), URL)


def test_extracts_complete_json_ld_job():
    result = extract("linkedin_jd_jsonld.html")
    assert result.status == "fetched"
    assert result.can_score is True
    assert result.extraction_source == "json_ld"
    assert result.title == "Senior Data Scientist"
    assert result.company == "Example Bank"
    assert result.location == "Toronto, ON, CA"
    assert result.employment_type == "FULL_TIME, CONTRACTOR"
    assert "Five years" in result.description


def test_falls_back_to_visible_dom_description():
    result = extract("linkedin_jd_dom.html")
    assert result.status == "fetched"
    assert result.extraction_source == "visible_dom"
    assert result.title == "Machine Learning Engineer"
    assert result.company == "Sample Health"
    assert "Qualifications" in result.description


def test_job_location_field_in_description_fills_missing_page_metadata():
    html = (FIXTURES / "linkedin_jd_dom.html").read_text()
    html = html.replace(
        '<span class="job-details-jobs-unified-top-card__bullet">Toronto, Ontario, Canada</span>',
        "",
    ).replace(
        "</section>",
        "<p>Job Location</p><p>Toronto-141 Bay, 22nd Floor</p></section>",
    )
    result = extract_job_from_html(html, URL)
    assert result.status == "fetched"
    assert result.location == "Toronto-141 Bay, 22nd Floor"


def test_randomized_css_layout_uses_semantic_heading_and_document_title():
    result = extract("linkedin_jd_randomized.html")
    assert result.status == "fetched"
    assert result.extraction_source == "visible_dom"
    assert result.title == "Data Scientist – Machine Learning"
    assert result.company == "Randomized Corp"
    assert "Five years" in result.description


def test_authwall_is_not_treated_as_jd():
    result = extract("linkedin_jd_authwall.html")
    assert result.status == "auth_required"
    assert result.reason_code == "linkedin_authwall"
    assert result.description is None


def test_challenge_is_blocked():
    result = extract("linkedin_jd_challenge.html")
    assert result.status == "blocked"
    assert result.reason_code == "linkedin_challenge"


def test_security_language_inside_complete_jd_is_not_a_linkedin_challenge():
    html = (FIXTURES / "linkedin_jd_jsonld.html").read_text().replace(
        "Five years", "Automated access security verification. Five years"
    )

    result = extract_job_from_html(html, URL)

    assert result.status == "fetched"
    assert "Automated access security verification" in result.description


def test_expired_notice_is_terminal():
    html = (FIXTURES / "linkedin_job_expired.html").read_text()
    result = extract_job_from_html(html, URL)
    assert result.status == "expired"


def test_short_page_is_incomplete_even_when_description_selector_exists():
    result = extract("linkedin_jd_incomplete.html")
    assert result.status == "incomplete"
    assert result.can_score is False


def test_completeness_requires_length_and_structure_for_dom():
    long_but_unstructured = "word " * 200
    assert description_is_complete(long_but_unstructured, structured=False) is False
    assert description_is_complete("Responsibilities " + long_but_unstructured, structured=False)


class _HiddenControl:
    @property
    def first(self):
        return self

    def is_visible(self, timeout):
        return False


class _RecoveringPage:
    def __init__(self):
        self.url = URL
        self.waits = 0
        self.closed = False

    def goto(self, url, **kwargs):
        self.url = url

    def get_by_role(self, *args, **kwargs):
        return _HiddenControl()

    def content(self):
        fixture = "linkedin_jd_challenge.html" if self.waits == 0 else "linkedin_jd_jsonld.html"
        return (FIXTURES / fixture).read_text()

    def wait_for_timeout(self, milliseconds):
        self.waits += 1

    def close(self):
        self.closed = True


class _OnePageContext:
    def __init__(self, page):
        self.page = page

    def new_page(self):
        return self.page


def test_headed_fetch_waits_on_challenge_then_continues_with_same_page():
    page = _RecoveringPage()

    result = fetch_linkedin_jd(
        _OnePageContext(page), URL, interactive_wait_ms=2_000
    )

    assert result.status == "fetched"
    assert result.title == "Senior Data Scientist"
    assert page.waits == 1
    assert page.closed is True
