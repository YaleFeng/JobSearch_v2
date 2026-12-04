"""Archive all active job records in the configured Notion database."""

from __future__ import annotations

import argparse
import os

from dotenv import load_dotenv
from notion_client import Client as NotionClient

from jobapply.notion_io import archive_page, fetch_all_job_page_ids
from jobapply.settings import SettingsError


def required_environment(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise SettingsError(f"Missing required environment variable: {name}")
    return value


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Move all active job records in the configured Notion database to trash"
    )
    parser.add_argument(
        "--confirm",
        action="store_true",
        help="Required confirmation for archiving every active record",
    )
    args = parser.parse_args(argv)
    if not args.confirm:
        parser.error("refusing to archive records without --confirm")

    # Per user policy, this is the only interaction with .env: load it into the process.
    load_dotenv()
    try:
        notion = NotionClient(auth=required_environment("NOTION_TOKEN"))
        database_id = required_environment("NOTION_DATABASE_ID")
        page_ids = fetch_all_job_page_ids(notion, database_id)
        print(f"Archiving {len(page_ids)} active Notion job record(s)...")
        for index, page_id in enumerate(page_ids, 1):
            archive_page(notion, page_id)
            print(f"  archived {index}/{len(page_ids)}")
        print(f"Done. Archived {len(page_ids)} record(s); they remain recoverable from trash.")
    except SettingsError as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
