"""Pure decision logic for the auto-apply flow.

No browser / network / config-file imports here, so this module is fast to unit-test.
"""

import re
from urllib.parse import parse_qs, unquote, urlparse

# "Have you worked here before?" style questions — answered No by default, Yes only when the
# target company is a known previous employer. This avoids adding a qa key per company/phrasing.
_PREV_EMPLOYER_QUESTION = re.compile(
    r"previously worked"
    r"|worked .*\bbefore\b"
    r"|previously been employed"
    r"|been employed previously"
    r"|ever been employed"
    r"|currently or previously employ"
    r"|former employee",
    re.I,
)


def is_previous_employer_question(label_text):
    """True when a form label is a 'have you worked here before' style question."""
    return bool(label_text) and bool(_PREV_EMPLOYER_QUESTION.search(label_text))

# Identity-form labels (substring, case-insensitive) -> keys in config["login"].
# Order matters: the first key found inside a label wins.
IDENTITY_FIELD_MAP = {
    "first name": "first_name",
    "given name": "first_name",
    "last name": "last_name",
    "family name": "last_name",
    "surname": "last_name",
    # Specific phone rules MUST come before the generic "phone" (substring matching, first wins),
    # otherwise "Country Phone Code" / "Phone Extension" would grab the phone number.
    "country phone code": "phone_country_code",
    "phone country code": "phone_country_code",
    "phone code": "phone_country_code",
    "country code": "phone_country_code",
    "phone extension": "phone_extension",  # not in config -> resolves to None -> left blank
    "extension": "phone_extension",
    "phone device type": "phone_device_type",  # dropdown (Mobile/Home/Work) -> config phone_device_type
    "device type": "phone_device_type",
    "phone number": "phone_number",
    "mobile": "phone_number",
    "phone": "phone_number",
    "email": "email",
    "address line 1": "address_line_1",
    "street address": "address_line_1",
    "city": "city",
    "province": "province",
    "state": "province",
    "postal code": "postal_code",
    "zip code": "postal_code",
    "country": "country",
    "linkedin": "linkedin_url",
    "website": "website_url",
}


# LinkedIn auth-page path fragments — landing on any of these means we're not logged in.
_AUTHWALL_MARKERS = ("/login", "/signup", "/authwall", "/checkpoint", "/uas/login")


def is_linkedin_authwall(url):
    """True when the URL is a LinkedIn login/signup/auth wall (i.e. session not authenticated)."""
    if not url:
        return False
    try:
        parsed = urlparse(url)
        host = (parsed.hostname or "").rstrip(".").lower()
        path = parsed.path.lower()
        return (
            host == "linkedin.com" or host.endswith(".linkedin.com")
        ) and any(marker in path for marker in _AUTHWALL_MARKERS)
    except (TypeError, ValueError):
        return False


def unwrap_linkedin_safety_url(href):
    """Recover the real destination from a LinkedIn safety redirect.

    Logged-in LinkedIn wraps off-site apply links as
    `https://www.linkedin.com/safety/go/?url=<url-encoded real url>&trk=...`.
    Returns the decoded real URL; passes through anything that isn't a safety link.
    """
    if not href:
        return href
    try:
        parsed = urlparse(href)
    except (TypeError, ValueError):
        return href
    host = (parsed.hostname or "").rstrip(".").lower()
    if (
        parsed.scheme.lower() in {"http", "https"}
        and (host == "linkedin.com" or host.endswith(".linkedin.com"))
        and parsed.path.rstrip("/").lower() == "/safety/go"
    ):
        target = parse_qs(urlparse(href).query).get("url", [None])[0]
        if target:
            return unquote(target)
    return href


def matches_previous_employer(current_company, previous_employers):
    """True when the target company case-insensitively overlaps a known prior employer."""
    if not current_company or not previous_employers:
        return False
    cc = current_company.lower()
    for emp in previous_employers:
        if not emp:
            continue
        el = emp.lower()
        if el in cc or cc in el:
            return True
    return False


def find_qa_match(label_text, qa_map, *, is_previous_employer=False):
    """Return the configured answer whose key is a case-insensitive substring of the label.

    First match wins. "previously worked"/"previously been employed" questions are
    overridden to "Yes" when the target company is a known previous employer.
    """
    lt = label_text.lower().strip()
    for pattern, value in qa_map.items():
        if pattern.lower() in lt:
            pl = pattern.lower()
            if is_previous_employer and ("previously worked" in pl or "previously been employed" in pl):
                return "Yes"
            return value
    return None


def resolve_field_value(label_text, login, qa_map, *, is_previous_employer=False):
    """Resolve a form label to a value: identity fields first, then the Q&A map.

    Returns None when nothing matches.
    """
    # "Have you worked here before?" → No by default, Yes only for a known previous employer.
    if is_previous_employer_question(label_text):
        return "Yes" if is_previous_employer else "No"

    lt = label_text.lower()
    for key, login_key in IDENTITY_FIELD_MAP.items():
        if key in lt:
            value = login.get(login_key)
            if value is not None:
                return value
            break  # identity label matched but no value configured -> try Q&A
    return find_qa_match(label_text, qa_map, is_previous_employer=is_previous_employer)
