# Job discovery and Workday application assistant

This project has five explicit CLIs. Two form the normal workflow:

1. `discover.py` reads LinkedIn alert emails from Gmail, opens each job URL locally with
   Playwright, extracts and validates the complete JD, asks a configured LLM for a validated
   six-dimension score, deduplicates URLs, and writes non-Skip jobs to Notion.
2. `apply.py` reads pending `Priority Apply` or `Apply` jobs scoring at least 9 from Notion,
   resolves the LinkedIn application URL, and assists with Workday forms.

Three are manual evaluation or maintenance tools:

3. `compare_llms.py` compares supported LLMs on one supplied JD.
4. `validate_scores.py` blindly re-scores the latest alert with Gemini and DeepSeek,
   then adjudicates the current OpenAI/Notion scores.
5. `reset_notion.py` moves every active job record to Notion trash after explicit
   confirmation.

## Current project map

| Layer | Files | Purpose |
|---|---|---|
| Daily discovery | `discover.py`, `jobapply/discovery.py` | Gmail alert → URL extraction → complete JD fetch → LLM score → Notion |
| LinkedIn JD retrieval | `jobapply/linkedin_jd.py`, `jobapply/browser.py` | Persistent local session, JSON-LD/DOM extraction, auth/block/expiry detection |
| Discovery state | `jobapply/discovery_state.py` | URL-level terminal/retry outcomes with atomic local writes |
| Application orchestration | `apply.py`, `jobapply/runner.py`, `jobapply/linkedin_apply.py` | Notion queue → LinkedIn resolution → ATS adapter selection → Notion outcome |
| ATS adapters | `jobapply/adapters/` | Platform URL trust, authentication, DOM filling, safety gate, Review, and submission confirmation |
| Workday adapter | `jobapply/adapters/workday/` | Current complete ATS implementation; preserves the tested Workday draft-safety behavior |
| Semantic form safety | `jobapply/application_*.py` | Privacy-safe field snapshot → LLM inventory mapping → local answer resolution → required-field gate |
| Shared scoring | `jobapply/scoring.py`, `jobapply/models.py` | V2 six-dimension fit, structured requirements, deterministic gate/recommendation |
| LLM providers | `jobapply/providers.py`, `jobapply/settings.py` | OpenAI, Gemini, and DeepSeek API adapters and environment-backed configuration |
| Notion | `jobapply/notion_io.py` | Query, create, update, and recoverable archive operations |
| Apply helpers | `jobapply/config.py`, `jobapply/matching.py` | YAML validation and platform-neutral deterministic field matching |
| Search preferences | `jobapply/preferences.py`, `job_preferences.yaml` | Employer-specific recommendation caps shared by discovery and apply |
| Model comparison | `compare_llms.py`, `jobapply/comparison.py` | Same standalone JD/profile/rubric sent to selected providers |
| Score validation | `validate_scores.py`, `jobapply/validation.py` | Blinded Gemini/DeepSeek review of the latest Notion-scored alert |
| Maintenance | `reset_notion.py` | Recoverably clear active Notion records; never part of scheduled discovery |
| Tests | `tests/` | Pure scoring/config tests plus Playwright form fixtures/tests |

### Runtime data and configuration

- `.env`: API keys/tokens/passwords; loaded by CLI entrypoints and never committed.
- `apply_config.yaml`: identity, structured employment/education, Workday answers, and
  the active resume path; never committed.
- `job_preferences.yaml`: optional non-secret employer recommendation caps; never committed.
  Start from `job_preferences.example.yaml`. Caps change the final Recommendation without
  changing the six-dimension Fit Score.
- `profile.txt`: concise, contact-free candidate context sent to scoring models; never committed.
- Your resume PDF is a local setup file.
- `.discovery_state.json`: versioned URL-level discovery outcomes and retry counts; generated
  locally and never committed. Old message-level state is migrated non-destructively.
- `.pw-profile/`: local browser session containing live cookies; generated locally and never
  committed.
- `.last_submission_state.json`: retired PII-bearing cache from the old apply flow. Current code
  does not read or write it; an existing file is left untouched for the user to remove manually.
- `llm-comparison*.json`: optional local comparison reports, not runtime inputs.

### Historical or non-runtime files

- `job_apply.txt`: legacy manual application snapshot; `apply.py` uses `apply_config.yaml` instead.
  Python application do not use it.
- `*:Zone.Identifier`: Windows download metadata; never used by Python.
- `apply_config.example.yaml` and `.env.example`: setup templates, not live configuration.

## Setup

Create a fresh virtual environment and install the development dependencies:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/playwright install chromium
```

For a browser window that is directly visible on Windows, create a separate Windows environment
from an Ubuntu/WSL terminal. Windows Python can run the project through its UNC path and uses the
installed Google Chrome plus a Windows-local browser profile:

```bash
python.exe -m venv .venv-win
.venv-win/Scripts/python.exe -m pip install -r requirements_apply.txt
.venv-win/Scripts/python.exe apply.py --resume --match "Job title" --auto
```

The Windows and WSL browser profiles are intentionally separate. Resume paths beginning with
`/mnt/<drive>/...` or `/home/...` are translated at runtime; the populated config and `.env` are
not copied or printed.

Copy `.env.example` to `.env` and fill in your credentials. Create `utils/` for your Gmail OAuth files. Create a local `profile.txt` with your job-relevant skills and experience. Keep identity, resume,
employment history, and application answers in `apply_config.yaml`; keep API keys,
tokens, and passwords in `.env`. Gmail OAuth JSON and the LinkedIn browser profile are
also credentials and must remain ignored by Git.

Optionally copy `job_preferences.example.yaml` to `job_preferences.yaml` for local employer
caps. This file contains search policy rather than credentials. A cap of `Low Priority` keeps a
matching job visible in Notion while preventing it from entering the automatic application queue.

Older populated `apply_config.yaml` files may still contain `login.email` and
`login.password`. The application ignores both values and overwrites them from the
environment. After adding `WORKDAY_EMAIL` and `WORKDAY_PASSWORD` to `.env`, remove those
two legacy YAML entries manually so the dormant password no longer remains on disk.

Supported LLM providers are `openai`, `gemini`, and `deepseek`. Their default models are
`gpt-5.6-luna`, `gemini-3.1-flash-lite`, and `deepseek-v4-flash`, respectively.

The same selected provider is a standard dependency of non-dry-run `apply.py`; there is no
`--llm-assist` switch. The provider receives only field labels/options/state plus inventory keys
and descriptions. Candidate answers, passwords, tokens, cookies, current field values, selectors,
and complete HTML remain local. Python rejects invented inventory keys and low-confidence mappings,
resolves the answer from local config, re-audits the page, and blocks navigation while any visible,
enabled, explicitly required field is empty or invalid.

## Notion database schema

The jobs database is managed manually in Notion. Property names and types must match this table
exactly (capitalization and spaces included):

| Property | Notion type | Expected values / purpose |
|---|---|---|
| `Title` | Title | Job title |
| `Company` | Text | Employer |
| `Fit Score` | Number | Six-dimension total, 0–12 |
| `Fit Breakdown` | Text | All six named dimension scores |
| `Recommendation` | Select | `Priority Apply`, `Apply`, `Low Priority`, `Skip` |
| `Hard Gate` | Select | `Pass`, `Review`, `Fail` |
| `Confidence` | Select | `High`, `Medium`, `Low` |
| `Needs Review` | Checkbox | Manual review required before auto-apply |
| `Rubric Version` | Text | Scoring rubric used for that row, currently `v2.14`; future rows can use `v3` |
| `Why Fit` | Text | Evidence-based fit explanation |
| `Risk Flags` | Text | Missing or uncertain requirements |
| `Date` | Date | Discovery date |
| `Url` | URL | Canonical job URL |
| `Application Status` | Select | Empty/`Pending`, `Retry`, `Incomplete`, `Ready for Review`, `Applied`, `Expired`, `Easy Apply`, `Skipped-NotWorkday`, or legacy `Failed` |
| `Applied Date` | Date | Filled after a successful submission |
| `Apply URL` | URL | Validated Workday link; credential/session query parameters are removed |
| `Last Apply Attempt` | Date | Timezone-aware timestamp of the latest apply attempt |
| `Apply Notes` | Text | Short, non-sensitive recovery state or blocker |

If the existing database has a `Score` number property, rename that property to `Fit Score`
instead of deleting and recreating it; Notion will retain existing values. Newly added properties
can remain blank on historical rows. Discovery validates the required discovery properties before
processing an email and exits with code `2` before any write if a name or type is wrong.

`Recommendation` and `Fit Score` form the discovery-to-application queue contract. The default
apply queue selects `Priority Apply` or `Apply` rows scoring at least 9 whose status is empty,
`Pending`, or a `Retry` older than the six-hour cooldown. `Incomplete` and `Ready for Review`
require an explicit one-job recovery. Gate, confidence, and review columns remain visible for
auditing but are not additional queue filters.

Employer access constraints are a separate deterministic layer. For example, a company can be
capped at `Low Priority` in `job_preferences.yaml` when its application account is inaccessible.
The technical Fit Score remains unchanged, the policy is added to Risk Flags, and `apply.py`
also excludes older Priority rows for that employer. This prevents an operational account problem
from distorting the reusable role-fit assessment.

## Discover jobs

Discovery does not ask an LLM provider to browse LinkedIn. It opens each URL with the local
Playwright profile and sends only a verified complete JD to the selected model. If retrieval is
incomplete, expired, blocked, or unauthenticated, that URL is never scored.

Scoring uses rubric V2.14. The six dimensions use 0.5-point increments to produce a
0–12 role-fit score, while structured
mandatory/preferred requirements produce a deterministic `pass`, `review`, or `fail` hard gate.
`Priority Apply` requires a total of at least 10, every dimension at least 1, a passing hard
gate, and at least medium confidence. Blocking uncertainty or an explicit major conflict prevents
priority, while a known blocking conflict forces `Skip`. Ordinary major partial/not-evidenced gaps
remain visible in Risk Flags and the dimension scores without acting as a blanket veto. Python
also normalizes explicit mandatory education, licence, clearance, work-authorization, relocation,
and student-status constraints to blocking severity, so an LLM cannot accidentally soften an
eligibility conflict.

Set CANDIDATE_AUTHORIZED_TO_WORK_IN_CANADA=true in .env only when the candidate confirms general Canadian work authorization. Specific citizenship, immigration, and clearance requirements need separate evidence.

The scorer compares the job with fictional examples covering applied AI, data engineering,
screening models, retail forecasting, risk reporting engineering, and credit scorecards.
These examples guide scope classification. The six scores and required qualifications are
evaluated using the job description and the candidate profile.

Each dimension accepts 0, 0.5, 1, 1.5, or 2. The total remains out of 12 and the
recommendation thresholds remain at 4, 7, and 10.

Workflow-automation solution design is a distinct primary work type. Reusable Python,
Excel/xlwings, and SharePoint orchestration can support the production-engineering dimension
even when the JD names Power Automate or Alteryx; direct platform gaps stay visible in technical
capability and requirements. The six-dimensional total remains 0–12 for historical comparison.
The LinkedIn extractor also reads an explicit `Job Location` field in the JD, and a verified
CIBC 141 Bay Street address resolves to Toronto for the location policy.

Stable near-full-time contract and fixed-term roles remain eligible. A deterministic role-policy
gate filters contingent roles with an explicit variable weekly-hours range whose lower bound is
below 30 hours (for example, `10–40 hours/week`). This leaves the technical Fit Score intact but
forces `Skip`, preventing unstable hourly/on-demand work from entering the application queue.

On the first run, or whenever the LinkedIn session expires, refresh the session in a visible
browser and test extraction without calling an LLM or writing Notion/state:

```bash
.venv/bin/python discover.py --headed --fetch-only
```

If LinkedIn redirects to login, complete login in the browser and press Enter in the terminal.
The session is stored under `.pw-profile/`. It contains live cookies and must never be committed.

Preview complete-JD scores without writing Notion or local URL state:

```bash
.venv/bin/python discover.py --dry-run
```

Persist screened jobs:

```bash
.venv/bin/python discover.py
```

Use `--reprocess` to ignore terminal outcomes in the local URL state and `--max-emails N` to
change the Gmail batch size. `--retry-failed-fetches` overrides the normal three-attempt limit
for transient URL failures. `--match TEXT` filters by the fetched title, company, or URL.

When a job is found manually on LinkedIn, check whether an alert covered it and whether it was
already scored before spending another LLM call:

```bash
.venv/bin/python check_job.py "https://www.linkedin.com/jobs/view/123"
```

The read-only lookup checks the labeled Gmail alerts, local URL-level discovery state, and the
active Notion database. It reports one explicit outcome such as `NOT_COVERED_BY_EMAIL`,
`SCORED_SKIP`, `SCORED_NOT_PRIORITY`, or `PRIORITY_APPLY`. It never opens LinkedIn, calls an LLM,
or changes Gmail, Notion, or local state. When scoring is still needed, its output includes the
exact `discover.py --url` command to run.

For one-at-a-time visual review, launch the local URL UI:

```bash
./run_review_ui.sh
```

Open `http://127.0.0.1:8765` in the Windows browser. The UI checks Notion first and displays an
existing assessment without an LLM call. For a new URL it retrieves the complete LinkedIn JD with
same WSL `.venv`, headless browser, and `.pw-profile` as scheduled discovery. The LinkedIn browser
is not shown; only the final result is rendered in the Windows browser at localhost. It then
applies the same candidate profile, rubric, provider, and deterministic policies, creates the
Notion record, and displays the six scores and application recommendation. `apply.py` remains on
the separate Windows runtime because its application flow must be visible. Manual review
intentionally stores every recommendation, including `Skip`, so one-at-a-time ranking decisions
remain auditable. The server binds only to localhost and does not perform an application or
submission.

Useful staged checks:

```bash
# Verify retrieval only: no LLM, Notion write, or state write
.venv/bin/python discover.py --headed --fetch-only --match "Data Scientist"

# Verify retrieval and scoring: no Notion or state write
.venv/bin/python discover.py --headed --dry-run --match "Data Scientist"

# Explicitly print the verified JD and six-dimension analysis during a manual dry-run
.venv/bin/python discover.py --dry-run --show-details --match "Data Scientist"

# Reproducibly test one exact posting without depending on the latest Gmail alert
.venv/bin/python discover.py --dry-run --show-details --url "https://www.linkedin.com/jobs/view/123"
```

Normal discovery is non-interactive and headless:

```bash
.venv/bin/python discover.py
```

Every discovery invocation prints a complete coverage summary and appends one row to
`logs/discovery-run-stats.xlsx`. The workbook records email link occurrences, unique jobs,
cross-alert duplicates, jobs already in Notion, previously processed jobs, candidates, expired
or failed fetches, successful scores, Skip decisions, successful Notion writes, scoring failures,
Notion write failures, and the process exit code. `Scored Successfully` includes `Skip`; `Skip`
is a subset rather than an additional score. Scheduled daily runs therefore produce one new row
per day, while manual and dry runs remain identifiable through the `Mode` column.

An auth wall or LinkedIn challenge exits non-zero instead of scoring an email summary. Run the
headed fetch-only command to restore the session before retrying.

### Windows Task Scheduler

`run_discovery_scheduled.sh` is the unattended wrapper. It resolves the project path from the script location,
prevents overlapping runs, and writes unbuffered real-time progress logs under `logs/`. The first
run after a rubric-version upgrade can take longer because old terminal scores become eligible for
reprocessing; later runs normally handle only new URLs. Check prerequisites without making network
calls:

```bash
bash run_discovery_scheduled.sh --check
```

For Windows Task Scheduler use `wsl.exe` as the program and the following arguments:

```text
-d Ubuntu -- bash "/path/to/job-search/run_discovery_scheduled.sh"
```

For a one-time scheduler test, append `--dry-run`; remove it after checking the log so the
scheduled task can write new results to Notion. Exit code `3` means LinkedIn login/challenge
requires user action; refresh the session with a headed manual run. Keep Task Scheduler disabled
until the headed fetch-only test, headed dry-run, and repeated unattended wrapper tests succeed.

## Compare LLM scoring

`compare_llms.py` sends exactly the same JD, candidate profile, rubric, and output schema
to OpenAI, Gemini, and DeepSeek. It compares the six dimension scores, deterministic total,
recommendation, explanation, risk flags, response time, and repeat consistency.

The command requires an explicit data-transfer acknowledgement:

```bash
.venv/bin/python compare_llms.py \
  --jd-file path/to/job_description.txt \
  --providers openai gemini deepseek \
  --repeat 3 \
  --confirm-send \
  --output llm-comparison.json
```

`OPENAI_MODEL`, `GEMINI_MODEL`, and `DEEPSEEK_MODEL` are optional per-provider overrides.
The JSON report stores model results but never stores the raw JD or candidate profile.

Validate the latest LinkedIn alert's current Notion scores with blinded Gemini and
DeepSeek re-scoring followed by a second-pass adjudication:

```bash
.venv/bin/python validate_scores.py --confirm-send --output llm-validation.json
```

The saved report contains job assessments and reviewer output, but not the raw email or
candidate profile.

## Assist with Workday applications

Before running apply, create the three recovery properties and status options listed in the
Notion schema above. The CLI validates the schema before it opens an application. It supports
Workday only; unsupported ATS links are marked `Skipped-NotWorkday` without persisting their
possibly temporary off-site URL.

Classify links without changing Notion or opening Workday applications:

```bash
.venv/bin/python apply.py --dry-run
```

Fill an application and stop at Review without submitting:

```bash
.venv/bin/python apply.py --limit 1
```

Immediately before opening a Workday form, the CLI atomically writes `Incomplete`, the sanitized
`Apply URL`, `Last Apply Attempt`, and `Apply Notes`. A crash therefore cannot leave the row in the
automatic Pending queue. Only a visible Workday success confirmation produces `Applied`; clicking
Submit without a success signal leaves `Incomplete` with a `SUBMIT_CLICKED_UNVERIFIED` safety
marker and automatic resubmission remains disabled.

Select one specific Notion job by title, company, or URL substring:

```bash
.venv/bin/python apply.py --auto --match "Artificial Intelligence & Data Architect" --limit 1
```

Auto-sign-in/advance, still stopping at Review:

```bash
.venv/bin/python apply.py --auto --limit 1
```

Only this explicit command permits submission, and it still pauses for confirmation:

```bash
.venv/bin/python apply.py --auto --submit --limit 1
```

Without `--submit`, the runner never activates the final Submit control. This is a hard safety
gate in `submission_is_allowed()` and applies even when the browser reaches Review successfully.
`--auto` alone means auto-fill/auto-advance to Review, not auto-submit.

At Review the command prints a non-sensitive summary and asks
`Submit this application? [y/N]`; only `y` clicks Submit. Resume/CV is uploaded only to one
unambiguous Resume/CV control. Cover Letter remains empty, and a required Cover Letter stops the
row as `Incomplete`.

Recover exactly one `Incomplete` or `Ready for Review` application by matching its title, company,
LinkedIn URL, or saved Workday URL:

```bash
.venv/bin/python apply.py --resume --match "Artificial Intelligence & Data Architect" --auto
```

Recovery is always review-only, even if `--submit` is also supplied. After checking the recovered
draft, run a fresh non-recovery command only when a new submission is genuinely required. If the
note begins with `SUBMIT_CLICKED_UNVERIFIED`, first inspect Workday Candidate Home and any
confirmation email; absence of email does not prove failure.

Use `--retry-failed` to opt into legacy rows whose status is `Failed`. Normal `Retry` rows become
eligible automatically after six hours. The current deterministic adapter fills identity and
configured Q&A fields and scopes repeated radio/button choices to their own question containers.
`Use My Last Application` is still preferred because Work Experience, Education, and Skills do
not yet have validated cross-tenant adapters. Hybrid LLM mapping remains off until the user
explicitly authorizes sending a real form's unknown, non-sensitive labels/options to a provider.
