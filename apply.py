"""apply.py — process score-qualified Apply/Priority Apply jobs from Notion.

Usage:
    .venv/bin/python apply.py [--dry-run] [--limit N] [--auto] [--submit]
    .venv/bin/python apply.py --resume --match TEXT [--auto]

Flow:
    1. Query Notion for Apply/Priority Apply rows scoring at least 9 that are new/Pending
       or cooled-down Retry
    2. For each, open the LinkedIn URL in Playwright and grab the external "Apply" link
    3. If the final URL host is not myworkdayjobs.com -> mark "Skipped-NotWorkday"
    4. Before opening Workday, persist Incomplete + recovery metadata in Notion
    5. Drive the application and stop at Review by default. Submission requires both the
       explicit --submit flag and a final y confirmation, and Applied requires visible success.

The implementation now lives in the tested `jobapply` package; this stays as the entrypoint.
"""

from jobapply.runner import main

if __name__ == "__main__":
    main()
