"""Shared test setup.

This WSL host reports an OS version Playwright 1.60 doesn't have an official build for,
so point the driver at the compatible Ubuntu 24.04 build before any browser launches.
"""
import os
from pathlib import Path

os.environ.setdefault("PLAYWRIGHT_HOST_PLATFORM_OVERRIDE", "ubuntu24.04-x64")

import pytest

FIXTURES = Path(__file__).parent / "fixtures"


def _load(page, name):
    page.set_content((FIXTURES / name).read_text())
    return page


@pytest.fixture
def form_page(page):
    """A Workday-shaped application form step."""
    return _load(page, "workday_form.html")


@pytest.fixture
def review_page(page):
    """A Workday-shaped Review step with a Submit button."""
    return _load(page, "workday_review.html")


@pytest.fixture
def linkedin_offsite_page(page):
    """A logged-in LinkedIn job page with an off-site 'Apply on company website' link."""
    return _load(page, "linkedin_job_offsite.html")


@pytest.fixture
def linkedin_easyapply_page(page):
    """A logged-in LinkedIn job page with only an in-platform 'Easy Apply' button."""
    return _load(page, "linkedin_job_easyapply.html")


@pytest.fixture
def linkedin_expired_page(page):
    """A logged-in LinkedIn job page for an expired posting (no apply control)."""
    return _load(page, "linkedin_job_expired.html")


@pytest.fixture
def linkedin_unknown_page(page):
    """A job page with no apply control AND no expiry notice (e.g. slow render)."""
    return _load(page, "linkedin_job_unknown.html")
