from datetime import datetime, timezone

from openpyxl import load_workbook

from jobapply.discovery_report import (
    REPORT_HEADERS,
    DiscoveryRunStats,
    append_discovery_stats,
    format_run_stats,
)


def sample_stats(*, links=9, unique=6):
    stats = DiscoveryRunStats(
        mode="live",
        started_at=datetime(2026, 10, 1, 21, 0, tzinfo=timezone.utc),
        provider="openai",
        model="test-model",
        emails_read=3,
        email_job_links=links,
        unique_email_jobs=unique,
        duplicate_email_links=links - unique,
        existing_in_notion=2,
        candidate_urls=4,
        expired=1,
        scored_successfully=3,
        skipped=1,
        saved_to_notion=2,
    )
    stats.finish(0)
    return stats


def test_append_discovery_stats_creates_and_appends_rows(tmp_path):
    path = tmp_path / "logs" / "discovery-run-stats.xlsx"

    append_discovery_stats(path, sample_stats())
    append_discovery_stats(path, sample_stats(links=10, unique=8))

    workbook = load_workbook(path, read_only=True)
    sheet = workbook["Discovery Runs"]
    rows = list(sheet.iter_rows(values_only=True))
    workbook.close()
    assert rows[0] == REPORT_HEADERS
    assert len(rows) == 3
    assert rows[1][6:9] == (9, 6, 3)
    assert rows[2][6:9] == (10, 8, 2)


def test_format_run_stats_contains_requested_counters():
    output = format_run_stats(sample_stats())
    assert "email_job_links=9" in output
    assert "unique_email_jobs=6" in output
    assert "duplicate_email_links=3" in output
    assert "expired=1" in output
    assert "scored_successfully=3" in output
    assert "skipped=1" in output
    assert "scoring_failed=0" in output
    assert "notion_write_failed=0" in output
