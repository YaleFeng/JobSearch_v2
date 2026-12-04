"""Strict Workday URL recognition and safe persistence."""

import re
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse


def is_workday_url(url: str | None) -> bool:
    """True only for a safe HTTPS Workday application host."""
    if not url:
        return False
    try:
        parsed = urlparse(url)
        host = (parsed.hostname or "").rstrip(".").lower()
        return (
            parsed.scheme.lower() == "https"
            and parsed.username is None
            and parsed.password is None
            and parsed.port in (None, 443)
            and (host == "myworkdayjobs.com" or host.endswith(".myworkdayjobs.com"))
        )
    except (TypeError, ValueError):
        return False


_SENSITIVE_URL_KEY = re.compile(
    r"(?:^|_)(?:access_?token|auth|authorization|code|credential|jwt|session|signature|sig)(?:$|_)",
    re.I,
)


def stable_workday_url(url: str | None) -> str | None:
    """Return a validated Workday URL without credential/session query material."""
    if not is_workday_url(url):
        return None
    parsed = urlparse(url)
    safe_query = urlencode(
        [
            (key, value)
            for key, value in parse_qsl(parsed.query, keep_blank_values=True)
            if not _SENSITIVE_URL_KEY.search(key)
        ],
        doseq=True,
    )
    return urlunparse(parsed._replace(query=safe_query, fragment=""))
