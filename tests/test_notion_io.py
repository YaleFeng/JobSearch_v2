"""Unit tests for Notion query construction and page parsing."""
import datetime

import pytest

from jobapply.notion_io import (
    archive_page,
    build_pending_jobs_filter,
    build_recoverable_jobs_filter,
    create_job,
    fetch_all_job_page_ids,
    parse_apply_job_page,
    parse_notion_page,
    pick_data_source_id,
    retry_is_ready,
    update_apply_record,
    validate_job_schema,
)


class _Pages:
    def __init__(self):
        self.calls = []

    def update(self, **kwargs):
        self.calls.append(kwargs)

    def create(self, **kwargs):
        self.calls.append(kwargs)


class FakeNotion:
    """Records pages.update calls without touching the network."""
    def __init__(self):
        self.pages = _Pages()


def _page(url="https://lnkd.in/x", title="Data Scientist", company="RBC", page_id="abc"):
    """Build a Notion page payload shaped like the real API response."""
    props = {}
    if url is not None:
        props["Url"] = {"url": url}
    if title is not None:
        props["Title"] = {"title": [{"plain_text": title}]}
    if company is not None:
        props["Company"] = {"rich_text": [{"plain_text": company}]}
    return {"id": page_id, "properties": props}


# ----------------- build_pending_jobs_filter -----------------

def test_filter_requires_apply_or_priority_and_score_at_least_nine():
    f = build_pending_jobs_filter()
    recommendation_values = [
        branch["select"]["equals"] for branch in f["and"][0]["or"]
    ]
    assert recommendation_values == ["Priority Apply", "Apply"]
    assert f["and"][1] == {
        "property": "Fit Score",
        "number": {"greater_than_or_equal_to": 9},
    }


def test_filter_allows_empty_or_pending_status():
    f = build_pending_jobs_filter()
    or_clause = f["and"][2]["or"]
    # one branch is is_empty True, the other equals "Pending"
    assert {"is_empty": True} in [c["select"] for c in or_clause]
    assert {"equals": "Pending"} in [c["select"] for c in or_clause]
    assert {"equals": "Retry"} in [c["select"] for c in or_clause]
    assert all(c["property"] == "Application Status" for c in or_clause)


def test_filter_retries_failed_only_when_requested():
    normal = build_pending_jobs_filter()
    retry = build_pending_jobs_filter(retry_failed=True)
    normal_values = [c["select"] for c in normal["and"][2]["or"]]
    retry_values = [c["select"] for c in retry["and"][2]["or"]]
    assert {"equals": "Failed"} not in normal_values
    assert {"equals": "Failed"} in retry_values


def test_recoverable_filter_only_allows_incomplete_and_ready_for_review():
    f = build_recoverable_jobs_filter()
    recommendations = f["and"][0]["or"]
    score = f["and"][1]
    statuses = f["and"][2]["or"]
    assert [branch["select"]["equals"] for branch in recommendations] == [
        "Priority Apply",
        "Apply",
    ]
    assert score["number"]["greater_than_or_equal_to"] == 9
    assert [branch["select"]["equals"] for branch in statuses] == [
        "Incomplete",
        "Ready for Review",
    ]


# ----------------- parse_notion_page -----------------

def test_parse_full_page_returns_tuple():
    assert parse_notion_page(_page()) == (
        "abc",
        "https://lnkd.in/x",
        "Data Scientist",
        "RBC",
    )


def test_parse_page_without_url_returns_none():
    assert parse_notion_page(_page(url=None)) is None


def test_parse_page_missing_title_and_company_uses_placeholders():
    page = _page(title=None, company=None)
    page_id, url, title, company = parse_notion_page(page)
    assert title == "(no title)"
    assert company == "(no company)"


def test_parse_apply_job_page_reads_recovery_fields():
    page = _page()
    page["properties"].update(
        {
            "Application Status": {"select": {"name": "Retry"}},
            "Apply URL": {"url": "https://rbc.wd3.myworkdayjobs.com/job/123"},
            "Last Apply Attempt": {"date": {"start": "2026-09-22T12:00:00+00:00"}},
            "Apply Notes": {"rich_text": [{"plain_text": "temporary timeout"}]},
        }
    )
    job = parse_apply_job_page(page)
    assert job.status == "Retry"
    assert job.apply_url.endswith("/job/123")
    assert job.last_attempt == datetime.datetime(
        2026, 9, 22, 12, 0, tzinfo=datetime.timezone.utc
    )
    assert job.notes == "temporary timeout"


def test_retry_cooldown_blocks_recent_attempt_but_allows_old_attempt():
    page = _page()
    page["properties"].update(
        {
            "Application Status": {"select": {"name": "Retry"}},
            "Last Apply Attempt": {"date": {"start": "2026-09-22T12:00:00+00:00"}},
        }
    )
    job = parse_apply_job_page(page)
    assert retry_is_ready(
        job, now=datetime.datetime(2026, 9, 22, 15, 0, tzinfo=datetime.timezone.utc)
    ) is False
    assert retry_is_ready(
        job, now=datetime.datetime(2026, 9, 22, 19, 0, tzinfo=datetime.timezone.utc)
    ) is True


# ----------------- pick_data_source_id (Notion 2025-09-03 data sources) -----------------

def test_pick_data_source_id_returns_first():
    database = {"data_sources": [{"id": "ds-1", "name": "Jobs"}, {"id": "ds-2"}]}
    assert pick_data_source_id(database) == "ds-1"


def test_pick_data_source_id_errors_when_none():
    with pytest.raises(ValueError):
        pick_data_source_id({"data_sources": []})


# ----------------- archive_page -----------------

def test_archive_page_sets_archived_true():
    notion = FakeNotion()
    archive_page(notion, "page-9")
    assert notion.pages.calls == [{"page_id": "page-9", "archived": True}]


def test_fetch_all_job_page_ids_paginates():
    class Databases:
        @staticmethod
        def retrieve(**kwargs):
            assert kwargs == {"database_id": "db-1"}
            return {"data_sources": [{"id": "ds-1"}]}

    class DataSources:
        def __init__(self):
            self.calls = []

        def query(self, **kwargs):
            self.calls.append(kwargs)
            if "start_cursor" not in kwargs:
                return {
                    "results": [{"id": "page-1"}],
                    "has_more": True,
                    "next_cursor": "cursor-2",
                }
            return {"results": [{"id": "page-2"}], "has_more": False}

    notion = type("Notion", (), {"databases": Databases(), "data_sources": DataSources()})()

    assert fetch_all_job_page_ids(notion, "db-1") == ["page-1", "page-2"]
    assert notion.data_sources.calls == [
        {"data_source_id": "ds-1", "page_size": 100},
        {"data_source_id": "ds-1", "page_size": 100, "start_cursor": "cursor-2"},
    ]


def _schema_client(properties):
    class Databases:
        @staticmethod
        def retrieve(**kwargs):
            return {"data_sources": [{"id": "ds-1"}]}

    class DataSources:
        @staticmethod
        def retrieve(**kwargs):
            assert kwargs == {"data_source_id": "ds-1"}
            return {
                "properties": {
                    name: {"type": kind} for name, kind in properties.items()
                }
            }

    return type("Notion", (), {"databases": Databases(), "data_sources": DataSources()})()


def test_v2_schema_preflight_accepts_expected_property_types():
    from jobapply.notion_io import APPLY_SCHEMA, DISCOVERY_SCHEMA

    notion = _schema_client({**DISCOVERY_SCHEMA, **APPLY_SCHEMA})
    actual = validate_job_schema(notion, "db-1", include_apply=True)
    assert actual["Fit Score"] == "number"
    assert actual["Hard Gate"] == "select"


def test_v2_schema_preflight_reports_missing_and_wrong_types():
    from jobapply.notion_io import DISCOVERY_SCHEMA

    broken = dict(DISCOVERY_SCHEMA)
    broken.pop("Hard Gate")
    broken["Fit Score"] = "rich_text"
    notion = _schema_client(broken)
    with pytest.raises(ValueError, match=r"missing: Hard Gate.*wrong type: Fit Score"):
        validate_job_schema(notion, "db-1")


def test_create_job_writes_v2_decision_properties():
    notion = FakeNotion()
    create_job(
        notion,
        "db-1",
        {
            "Title": "Data Scientist",
            "Company": "Example",
            "Fit Score": 10,
            "Fit Breakdown": "location_fit 2/2 | production_engineering 1/2",
            "Recommendation": "Apply",
            "Hard Gate": "review",
            "Confidence": "medium",
            "Needs Review": True,
            "Rubric Version": "v2.1",
            "Why Fit": "Strong fit with a production gap",
            "Risk Flags": ["Production deployment is not evidenced"],
            "Url": "https://www.linkedin.com/jobs/view/123",
        },
    )
    properties = notion.pages.calls[0]["properties"]
    assert properties["Fit Score"] == {"number": 10}
    assert properties["Hard Gate"] == {"select": {"name": "Review"}}
    assert properties["Confidence"] == {"select": {"name": "Medium"}}
    assert properties["Needs Review"] == {"checkbox": True}
    assert properties["Rubric Version"] == {
        "rich_text": [{"text": {"content": "v2.1"}}]
    }


def test_update_apply_record_writes_recovery_fields_atomically():
    notion = FakeNotion()
    attempted = datetime.datetime(2026, 9, 22, 12, 30, tzinfo=datetime.timezone.utc)
    update_apply_record(
        notion,
        "page-1",
        status="Incomplete",
        apply_url="https://rbc.wd3.myworkdayjobs.com/job/123",
        notes="manual field required",
        attempted_at=attempted,
    )
    assert len(notion.pages.calls) == 1
    props = notion.pages.calls[0]["properties"]
    assert props["Application Status"] == {"select": {"name": "Incomplete"}}
    assert props["Apply URL"] == {"url": "https://rbc.wd3.myworkdayjobs.com/job/123"}
    assert props["Last Apply Attempt"]["date"]["start"] == attempted.isoformat()
    assert props["Apply Notes"]["rich_text"][0]["text"]["content"] == "manual field required"
