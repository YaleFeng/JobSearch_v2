"""Versioned URL-level discovery state with atomic local writes."""

from __future__ import annotations

import json
import os
import tempfile
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path

from .models import RUBRIC_VERSION
from .scoring import canonicalize_linkedin_url


STATE_VERSION = 2
TERMINAL_STATUSES = frozenset({"saved", "skipped", "expired"})
RETRYABLE_STATUSES = frozenset({"timeout", "incomplete", "error", "auth_required", "blocked"})
DEFAULT_MAX_ATTEMPTS = 3
CURRENT_RUBRIC_VERSION = RUBRIC_VERSION


def empty_state() -> dict:
    return {"version": STATE_VERSION, "legacy_processed_email_ids": [], "jobs": {}}


def load_state(path: Path) -> dict:
    """Load v2 state or non-destructively preserve IDs from the old message-level shape."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, OSError, TypeError, ValueError):
        return empty_state()
    if not isinstance(raw, dict):
        return empty_state()
    if raw.get("version") == STATE_VERSION and isinstance(raw.get("jobs"), dict):
        state = empty_state()
        state["legacy_processed_email_ids"] = [
            str(value) for value in raw.get("legacy_processed_email_ids", [])
        ]
        for job_id, record in raw["jobs"].items():
            if isinstance(record, dict) and str(job_id).isdigit():
                state["jobs"][str(job_id)] = deepcopy(record)
        return state
    return {
        **empty_state(),
        "legacy_processed_email_ids": [
            str(value) for value in raw.get("processed_email_ids", [])
        ],
    }


def save_state(state: dict, path: Path) -> None:
    """Atomically replace state so interruption cannot leave partial JSON."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(state, indent=2, sort_keys=True) + "\n"
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        temporary.chmod(0o600)
        temporary.replace(path)
        path.chmod(0o600)
    except Exception:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass
        raise


def job_id_from_url(url: str) -> str:
    canonical = canonicalize_linkedin_url(url)
    if not canonical:
        raise ValueError("LinkedIn job URL is required")
    value = canonical.rsplit("/", 1)[-1]
    if not value.isdigit():
        raise ValueError("LinkedIn job URL must end in a numeric job id")
    return value


def record_outcome(
    state: dict,
    url: str,
    status: str,
    *,
    reason_code: str | None = None,
    source_message_id: str | None = None,
) -> dict:
    """Update one URL outcome without retaining raw email or JD content."""
    canonical = canonicalize_linkedin_url(url)
    job_id = job_id_from_url(url)
    previous = state.setdefault("jobs", {}).get(job_id, {})
    state["version"] = STATE_VERSION
    state["jobs"][job_id] = {
        "url": canonical,
        "status": status,
        "attempts": int(previous.get("attempts", 0)) + 1,
        "last_attempt": datetime.now(timezone.utc).isoformat(),
        "reason_code": reason_code,
        "source_message_id": source_message_id or previous.get("source_message_id"),
        "rubric_version": (
            CURRENT_RUBRIC_VERSION
            if status in {"saved", "skipped"}
            else previous.get("rubric_version")
        ),
    }
    return state["jobs"][job_id]


def should_process(
    state: dict,
    url: str,
    *,
    reprocess: bool = False,
    retry_failed: bool = False,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
) -> bool:
    if reprocess:
        return True
    record = state.get("jobs", {}).get(job_id_from_url(url))
    if not record:
        return True
    status = record.get("status")
    if status in TERMINAL_STATUSES:
        if status in {"saved", "skipped"} and record.get("rubric_version") != CURRENT_RUBRIC_VERSION:
            return True
        return False
    if status not in RETRYABLE_STATUSES:
        return True
    return retry_failed or int(record.get("attempts", 0)) < max_attempts


def retryable_urls(state: dict, *, retry_failed: bool = False) -> list[str]:
    urls = []
    for record in state.get("jobs", {}).values():
        url = record.get("url")
        if url and should_process(state, url, retry_failed=retry_failed):
            if record.get("status") in RETRYABLE_STATUSES:
                urls.append(url)
    return urls
