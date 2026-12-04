"""Read-only classification of the apply control on a LinkedIn job page."""

import re

from .matching import unwrap_linkedin_safety_url


def find_offsite_apply_href(page):
    """Return the unwrapped external apply URL, or None."""
    for anchor in page.locator('a[href*="/safety/go"]').all():
        try:
            name = (
                anchor.get_attribute("aria-label") or anchor.inner_text() or ""
            ).lower()
        except Exception:
            continue
        if "apply" in name:
            return unwrap_linkedin_safety_url(anchor.get_attribute("href") or "")
    try:
        link = page.get_by_role(
            "link", name=re.compile(r"apply on (the )?company", re.I)
        ).first
        if link.count() > 0:
            return unwrap_linkedin_safety_url(link.get_attribute("href") or "")
    except Exception:
        pass
    return None


def is_easy_apply(page):
    try:
        return page.get_by_role(
            "button", name=re.compile(r"easy apply", re.I)
        ).count() > 0
    except Exception:
        return False


def is_expired(page):
    try:
        return page.get_by_text(
            re.compile(
                r"no longer accepting applications|"
                r"job(?: you(?:'re| are) looking for)? is no longer available|"
                r"position (?:has been|is) filled|job posting (?:has )?expired",
                re.I,
            )
        ).count() > 0
    except Exception:
        return False


def classify_apply_page(page):
    url = find_offsite_apply_href(page)
    if url:
        return {"url": url, "state": "offsite"}
    if is_easy_apply(page):
        return {"url": None, "state": "easy_apply"}
    if is_expired(page):
        return {"url": None, "state": "expired"}
    return {"url": None, "state": "unknown"}
