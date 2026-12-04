"""Notion query construction, page parsing, and thin read/write glue.

The filter builder and page parser are pure (unit-tested). `fetch_pending_apply_jobs`
and `update_status` are thin wrappers over the Notion client and exercised live, not in tests.
"""

import datetime
from dataclasses import dataclass


DISCOVERY_SCHEMA = {
    "Title": "title",
    "Company": "rich_text",
    "Fit Score": "number",
    "Fit Breakdown": "rich_text",
    "Recommendation": "select",
    "Hard Gate": "select",
    "Confidence": "select",
    "Needs Review": "checkbox",
    "Rubric Version": "rich_text",
    "Why Fit": "rich_text",
    "Risk Flags": "rich_text",
    "Date": "date",
    "Url": "url",
}

APPLY_SCHEMA = {
    "Application Status": "select",
    "Applied Date": "date",
    "Apply URL": "url",
    "Last Apply Attempt": "date",
    "Apply Notes": "rich_text",
}

RETRY_COOLDOWN = datetime.timedelta(hours=6)
MIN_APPLY_SCORE = 9
APPLY_RECOMMENDATIONS = ("Priority Apply", "Apply")


@dataclass(frozen=True)
class ApplyJob:
    page_id: str
    url: str
    title: str
    company: str
    status: str | None = None
    apply_url: str | None = None
    last_attempt: datetime.datetime | None = None
    notes: str = ""


def _eligible_recommendation_filter():
    return {
        "or": [
            {"property": "Recommendation", "select": {"equals": recommendation}}
            for recommendation in APPLY_RECOMMENDATIONS
        ]
    }


def build_pending_jobs_filter(*, retry_failed=False):
    """Build the score-qualified Priority Apply/Apply queue filter.

    Failed applications are opt-in retries so a transient failure is recoverable without
    silently retrying forever.
    """
    status_options = [
        {"property": "Application Status", "select": {"is_empty": True}},
        {"property": "Application Status", "select": {"equals": "Pending"}},
        {"property": "Application Status", "select": {"equals": "Retry"}},
    ]
    if retry_failed:
        status_options.append(
            {"property": "Application Status", "select": {"equals": "Failed"}}
        )
    return {
        "and": [
            _eligible_recommendation_filter(),
            {
                "property": "Fit Score",
                "number": {"greater_than_or_equal_to": MIN_APPLY_SCORE},
            },
            {"or": status_options},
        ]
    }


def build_recoverable_jobs_filter():
    """Score-qualified jobs that require an explicit, one-at-a-time resume command."""
    return {
        "and": [
            _eligible_recommendation_filter(),
            {
                "property": "Fit Score",
                "number": {"greater_than_or_equal_to": MIN_APPLY_SCORE},
            },
            {
                "or": [
                    {
                        "property": "Application Status",
                        "select": {"equals": "Incomplete"},
                    },
                    {
                        "property": "Application Status",
                        "select": {"equals": "Ready for Review"},
                    },
                ]
            },
        ]
    }


def parse_notion_page(page):
    """Extract (page_id, url, title, company) from a Notion page payload.

    Returns None when the page has no Url (nothing to apply to).
    """
    props = page["properties"]
    url = props.get("Url", {}).get("url")
    if not url:
        return None
    title_arr = props.get("Title", {}).get("title", [])
    title = title_arr[0]["plain_text"] if title_arr else "(no title)"
    company_arr = props.get("Company", {}).get("rich_text", [])
    company = company_arr[0]["plain_text"] if company_arr else "(no company)"
    return page["id"], url, title, company


def _plain_text(prop):
    return "".join(item.get("plain_text", "") for item in prop.get("rich_text", []))


def _parse_notion_datetime(value):
    if not value:
        return None
    try:
        parsed = datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=datetime.timezone.utc)
        return parsed
    except (TypeError, ValueError):
        return None


def parse_apply_job_page(page):
    """Parse the Notion fields needed by the recoverable apply workflow."""
    basic = parse_notion_page(page)
    if basic is None:
        return None
    page_id, url, title, company = basic
    props = page["properties"]
    return ApplyJob(
        page_id=page_id,
        url=url,
        title=title,
        company=company,
        status=(props.get("Application Status", {}).get("select") or {}).get("name"),
        apply_url=props.get("Apply URL", {}).get("url"),
        last_attempt=_parse_notion_datetime(
            (props.get("Last Apply Attempt", {}).get("date") or {}).get("start")
        ),
        notes=_plain_text(props.get("Apply Notes", {})),
    )


def retry_is_ready(job, *, now=None, cooldown=RETRY_COOLDOWN):
    """Return True unless a Retry row is still inside its cooldown window."""
    if job.status != "Retry" or job.last_attempt is None:
        return True
    now = now or datetime.datetime.now(datetime.timezone.utc)
    return now - job.last_attempt.astimezone(datetime.timezone.utc) >= cooldown


def pick_data_source_id(database):
    """Pick the first data source id from a `databases.retrieve` response.

    Notion's 2025-09-03 API (notion-client 3.x) splits a database into one or more
    data sources; queries target a data source, not the database directly.
    """
    sources = database.get("data_sources") or []
    if not sources:
        raise ValueError(
            "Notion database has no data sources — cannot query. "
            "Check NOTION_DATABASE_ID and the integration's access."
        )
    return sources[0]["id"]


def fetch_job_schema(notion, database_id):
    """Return ``{property name: Notion type}`` for the database's first data source."""
    data_source_id = pick_data_source_id(notion.databases.retrieve(database_id=database_id))
    data_source = notion.data_sources.retrieve(data_source_id=data_source_id)
    return {
        name: definition.get("type")
        for name, definition in (data_source.get("properties") or {}).items()
    }


def validate_job_schema(notion, database_id, *, include_apply=False):
    """Fail before processing when the manually managed Notion schema is incomplete."""
    expected = dict(DISCOVERY_SCHEMA)
    if include_apply:
        expected.update(APPLY_SCHEMA)
    actual = fetch_job_schema(notion, database_id)
    missing = [name for name in expected if name not in actual]
    wrong = [
        f"{name} (expected {kind}, found {actual[name]})"
        for name, kind in expected.items()
        if name in actual and actual[name] != kind
    ]
    if missing or wrong:
        details = []
        if missing:
            details.append("missing: " + ", ".join(missing))
        if wrong:
            details.append("wrong type: " + ", ".join(wrong))
        raise ValueError("Notion schema is not ready for the current rubric — " + "; ".join(details))
    return actual


def fetch_pending_apply_jobs(notion, database_id, *, retry_failed=False, now=None):
    """Return pending score-qualified rows, excluding Retry rows still cooling down."""
    data_source_id = pick_data_source_id(notion.databases.retrieve(database_id=database_id))
    results = []
    cursor = None
    while True:
        kwargs = {
            "data_source_id": data_source_id,
            "filter": build_pending_jobs_filter(retry_failed=retry_failed),
        }
        if cursor:
            kwargs["start_cursor"] = cursor
        data = notion.data_sources.query(**kwargs)
        for page in data["results"]:
            parsed = parse_apply_job_page(page)
            if parsed and retry_is_ready(parsed, now=now):
                results.append(parsed)
        if not data.get("has_more"):
            break
        cursor = data["next_cursor"]
    return results


def fetch_recoverable_apply_jobs(notion, database_id):
    """Return eligible Incomplete/Ready for Review jobs for explicit recovery."""
    data_source_id = pick_data_source_id(notion.databases.retrieve(database_id=database_id))
    results = []
    cursor = None
    while True:
        kwargs = {
            "data_source_id": data_source_id,
            "filter": build_recoverable_jobs_filter(),
        }
        if cursor:
            kwargs["start_cursor"] = cursor
        data = notion.data_sources.query(**kwargs)
        for page in data["results"]:
            parsed = parse_apply_job_page(page)
            if parsed:
                results.append(parsed)
        if not data.get("has_more"):
            return results
        cursor = data["next_cursor"]


def fetch_all_job_urls(notion, database_id):
    """Return every non-empty URL in the Notion job data source."""
    data_source_id = pick_data_source_id(notion.databases.retrieve(database_id=database_id))
    urls = []
    cursor = None
    while True:
        kwargs = {"data_source_id": data_source_id, "page_size": 100}
        if cursor:
            kwargs["start_cursor"] = cursor
        data = notion.data_sources.query(**kwargs)
        for page in data.get("results", []):
            url = page.get("properties", {}).get("Url", {}).get("url")
            if url:
                urls.append(url)
        if not data.get("has_more"):
            return urls
        cursor = data.get("next_cursor")


def fetch_all_job_page_ids(notion, database_id):
    """Return every active page id in the job data source."""
    data_source_id = pick_data_source_id(notion.databases.retrieve(database_id=database_id))
    page_ids = []
    cursor = None
    while True:
        kwargs = {"data_source_id": data_source_id, "page_size": 100}
        if cursor:
            kwargs["start_cursor"] = cursor
        data = notion.data_sources.query(**kwargs)
        page_ids.extend(page["id"] for page in data.get("results", []))
        if not data.get("has_more"):
            return page_ids
        cursor = data.get("next_cursor")


def create_job(notion, database_id, job):
    """Create a validated screening result in the existing Notion schema."""
    risk_flags = job.get("Risk Flags", [])
    if isinstance(risk_flags, list):
        risk_flags = "\n".join(f"• {flag}" for flag in risk_flags)

    def rich_text(value):
        # Notion rich-text content is limited to 2,000 characters per text object.
        return {"rich_text": [{"text": {"content": str(value)[:2000]}}]}

    notion.pages.create(
        parent={"database_id": database_id},
        properties={
            "Title": {"title": [{"text": {"content": str(job["Title"])[:2000]}}]},
            "Company": rich_text(job["Company"]),
            "Fit Score": {"number": job["Fit Score"]},
            "Fit Breakdown": rich_text(job["Fit Breakdown"]),
            "Recommendation": {"select": {"name": job["Recommendation"]}},
            "Hard Gate": {"select": {"name": str(job["Hard Gate"]).capitalize()}},
            "Confidence": {"select": {"name": str(job["Confidence"]).capitalize()}},
            "Needs Review": {"checkbox": bool(job["Needs Review"])},
            "Rubric Version": rich_text(job["Rubric Version"]),
            "Why Fit": rich_text(job["Why Fit"]),
            "Risk Flags": rich_text(risk_flags),
            "Date": {"date": {"start": datetime.date.today().isoformat()}},
            "Url": {"url": job["Url"]},
        },
    )


def archive_page(notion, page_id):
    """Archive (soft-delete) a Notion page — recoverable from Notion's trash.

    Used by the explicit reset/maintenance command. The apply workflow keeps expired rows and
    marks them ``Expired`` instead of archiving them.
    """
    notion.pages.update(page_id=page_id, archived=True)


def update_status(notion, page_id, status, applied=False):
    """Write Application Status (and Applied Date when applied) back to a Notion page."""
    props = {"Application Status": {"select": {"name": status}}}
    if applied:
        props["Applied Date"] = {"date": {"start": datetime.date.today().isoformat()}}
    notion.pages.update(page_id=page_id, properties=props)


def update_apply_record(
    notion,
    page_id,
    *,
    status=None,
    apply_url=None,
    notes=None,
    attempted_at=None,
    applied=False,
):
    """Atomically update the recoverable application state on one Notion page."""
    props = {}
    if status is not None:
        props["Application Status"] = {"select": {"name": status}}
    if apply_url is not None:
        props["Apply URL"] = {"url": apply_url or None}
    if notes is not None:
        content = str(notes)[:2000]
        props["Apply Notes"] = {
            "rich_text": ([{"text": {"content": content}}] if content else [])
        }
    if attempted_at is not None:
        if attempted_at.tzinfo is None:
            attempted_at = attempted_at.replace(tzinfo=datetime.timezone.utc)
        props["Last Apply Attempt"] = {
            "date": {"start": attempted_at.astimezone(datetime.timezone.utc).isoformat()}
        }
    if applied:
        props["Applied Date"] = {"date": {"start": datetime.date.today().isoformat()}}
    if not props:
        return
    notion.pages.update(page_id=page_id, properties=props)
