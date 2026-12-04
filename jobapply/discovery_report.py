"""Append one auditable discovery-run summary to an Excel workbook."""

from __future__ import annotations

import os
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path


REPORT_HEADERS = (
    "Started At",
    "Finished At",
    "Mode",
    "Provider",
    "Model",
    "Emails Read",
    "Email Job Links",
    "Unique Email Jobs",
    "Duplicate Email Links",
    "Existing In Notion",
    "Previously Processed",
    "Candidate URLs",
    "Expired",
    "Fetch Failed",
    "Scored Successfully",
    "Skip",
    "Saved To Notion",
    "Scoring Failed",
    "Notion Write Failed",
    "Exit Code",
)


@dataclass
class DiscoveryRunStats:
    """Counters for one CLI invocation; all counts are per run."""

    mode: str
    started_at: datetime = field(default_factory=lambda: datetime.now().astimezone())
    finished_at: datetime | None = None
    provider: str = ""
    model: str = ""
    emails_read: int = 0
    email_job_links: int = 0
    unique_email_jobs: int = 0
    duplicate_email_links: int = 0
    existing_in_notion: int = 0
    previously_processed: int = 0
    candidate_urls: int = 0
    expired: int = 0
    fetch_failed: int = 0
    scored_successfully: int = 0
    skipped: int = 0
    saved_to_notion: int = 0
    scoring_failed: int = 0
    notion_write_failed: int = 0
    exit_code: int | None = None

    def finish(self, exit_code: int) -> None:
        self.finished_at = datetime.now().astimezone()
        self.exit_code = exit_code

    def row(self) -> tuple[object, ...]:
        finished = self.finished_at or datetime.now().astimezone()
        return (
            self.started_at.isoformat(timespec="seconds"),
            finished.isoformat(timespec="seconds"),
            self.mode,
            self.provider,
            self.model,
            self.emails_read,
            self.email_job_links,
            self.unique_email_jobs,
            self.duplicate_email_links,
            self.existing_in_notion,
            self.previously_processed,
            self.candidate_urls,
            self.expired,
            self.fetch_failed,
            self.scored_successfully,
            self.skipped,
            self.saved_to_notion,
            self.scoring_failed,
            self.notion_write_failed,
            self.exit_code,
        )


def format_run_stats(stats: DiscoveryRunStats) -> str:
    """Return the requested compact console summary."""
    values = asdict(stats)
    keys = (
        "emails_read",
        "email_job_links",
        "unique_email_jobs",
        "duplicate_email_links",
        "existing_in_notion",
        "previously_processed",
        "candidate_urls",
        "expired",
        "fetch_failed",
        "scored_successfully",
        "skipped",
        "saved_to_notion",
        "scoring_failed",
        "notion_write_failed",
        "exit_code",
    )
    return "Discovery statistics: " + "; ".join(f"{key}={values[key]}" for key in keys)


def append_discovery_stats(path: Path, stats: DiscoveryRunStats) -> None:
    """Append a row and atomically replace the workbook when possible."""
    from openpyxl import Workbook, load_workbook
    from openpyxl.styles import Font, PatternFill

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        workbook = load_workbook(path)
        sheet = workbook["Discovery Runs"]
        actual_headers = tuple(cell.value for cell in sheet[1])
        if actual_headers != REPORT_HEADERS:
            raise ValueError("Discovery statistics workbook has an incompatible header schema")
    else:
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "Discovery Runs"
        sheet.append(REPORT_HEADERS)
        for cell in sheet[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="1F4E78")
        sheet.freeze_panes = "A2"
        widths = (26, 26, 14, 14, 24) + (20,) * (len(REPORT_HEADERS) - 5)
        for column, width in zip(sheet.columns, widths):
            sheet.column_dimensions[column[0].column_letter].width = width

    sheet.append(stats.row())
    sheet.auto_filter.ref = sheet.dimensions

    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.stem}-", suffix=".xlsx", dir=path.parent
    )
    os.close(descriptor)
    temporary = Path(temporary_name)
    try:
        workbook.save(temporary)
        temporary.replace(path)
    finally:
        workbook.close()
        temporary.unlink(missing_ok=True)
