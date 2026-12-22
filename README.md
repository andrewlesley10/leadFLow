# LeadFlow

[![CI](https://github.com/andrewlesley10/leadFLow/actions/workflows/ci.yml/badge.svg)](https://github.com/andrewlesley10/leadFLow/actions/workflows/ci.yml)

Conference exports often contain the same person several times, with different spellings, titles and contact details. LeadFlow turns CSV and XLSX files into a review queue and a proposed HubSpot contact update, with a history for each decision.

![Animated dry run using synthetic event contacts](docs/demo.gif)

## Try the offline demo

From this checkout with [uv](https://docs.astral.sh/uv/) and Python 3.12, run these commands in a POSIX shell.

```sh
uv sync --locked
LEADFLOW_EXISTING_CONTACTS=sample_data/existing.json uv run leadflow run sample_data/summit.csv "Colombo AI Summit"
```

Default settings keep HubSpot, Ollama and website access off. The demo reads a synthetic CRM fixture. With no fixture configured, offline planning assumes an empty CRM. The command prints a run ID and a directory under `.leadflow/runs/`. Inspect `ready.csv`, `review_queue.csv`, `rejected.csv`, `audit.jsonl` and `plan.json` there. Offline plans cannot be uploaded.

```mermaid
flowchart LR
    Agent[Local Ollama agent or MCP host] --> MCP[MCP server]
    MCP --> P[Python pipeline]
    CLI[CLI] --> P
    P --> A[Map and clean]
    A --> B[Match and merge]
    B --> C[Enrich and validate]
    C --> D[Review CSVs]
    D --> E[Plan and inspect diff]
    E -->|Confirmed live plan| F[HubSpot contacts]
    P <--> S[(SQLite and audit journal)]
    B -. optional .-> L[Local models and cache]
    C -. optional .-> L
    C -. optional .-> W[Public homepages]
```

## Review an import

Use `uv run leadflow start-run leads.xlsx "Event" --region LK` to inspect the mapping first. The first sheet or CSV header defines the columns. LeadFlow tries exact synonyms, then fuzzy matching. Optional model suggestions stay inactive until you supply a JSON file such as `{"Mailbox":"email","Attendee":"full_name"}` with `--mapping columns.json` on a new run. The default phone region is LK. Unknown cells remain in the source history.

Set `RUN` to the printed ID. Keep the same environment settings across commands, including the fixture path for offline replanning.

```sh
uv run leadflow resume "$RUN"
uv run leadflow report "$RUN"
uv run leadflow explain "$LEAD_ID" --run-id "$RUN"
```

Copy the review queue before editing. Enter `approve` or `reject` in `decision`, or put a surviving ID in `merge_with`. Blank decisions without a merge target leave the row pending. Editable columns are first name, last name, email, phone, company and job title. Import regenerates the CSVs, rechecks required fields and clears the plan. A leading apostrophe protects formula-like text and international phone numbers in spreadsheet exports.

```sh
uv run leadflow review-import "$RUN" reviewed.csv
uv run leadflow plan-upload "$RUN"
```

The stage commands mirror the MCP names below with hyphens. Completed processing stages reuse their results. Planning always refreshes the diff. To change the source file, mapping or model settings, start a fresh run.

## Optional local AI and enrichment

Use [.env.example](.env.example) as a reference. Keep your own settings in `.env` or environment variables.

- Start Ollama, pull `qwen2.5:3b`, then set `LEADFLOW_AI_ENABLED=true` for header suggestions, ambiguous matches, company casing and job classification. Model responses are cached under the data directory.
- Set `LEADFLOW_WEB_ENABLED=true` to fetch public HTTPS homepages for work domains. Enable AI as well for industry and size classification. Redirects, private addresses and pages over 500 KB are skipped. Missing evidence leaves fields blank.
- Set `LEADFLOW_INTERNAL_DOMAINS='["booth.example.com"]'` for staff filtering. Adjust `LEADFLOW_PERSONAL_DOMAINS` for providers in your market. Use a dedicated `LEADFLOW_INPUT_DIR` for MCP.

## MCP and local agent

Run `uv run leadflow-mcp` for stdio, or register it in an MCP host. For Claude Code from this directory use `claude mcp add leadflow -- uv run --directory "$PWD" leadflow-mcp`. The model can also drive the workflow locally with Ollama running.

```sh
uv run leadflow-agent "Clean sample_data/summit.csv for the Colombo AI Summit using region LK and show me the plan"
```

| MCP tool | Result |
|---|---|
| `start_run` | File mapping and run ID |
| `clean_leads` | Changes by field and rule |
| `find_duplicates` | Candidate counts and decisions |
| `merge_duplicates` | Rows combined and remaining |
| `enrich_leads` | Domain and classification counts |
| `validate_leads` | Ready, review and rejected counts with reasons |
| `plan_upload` | Creates, updates, skips and plan hash |
| `get_run_report` | Stage timings, counts and model usage |
| `upload_to_hubspot` | Confirmed writes and failure count |

The server also exposes `leadflow://runs/{run_id}/report` and the `clean_event_leads` prompt. The demo agent defaults to stopping after planning. Its optional `--upload` flag adds an interactive approval prompt for a live plan.

## HubSpot test portal

1. Create a [Service Key](https://developers.hubspot.com/changelog/service-keys) in a test portal with `crm.objects.contacts.read` and `crm.objects.contacts.write`. Set `HUBSPOT_SERVICE_KEY` in the ignored `.env`. Create single-line contact properties `leadflow_event`, `leadflow_run_id`, `leadflow_industry`, `leadflow_company_size` and `leadflow_seniority`. For dropdowns use the exact internal values in [models.py](src/leadflow/models.py).
2. Set `LEADFLOW_LIVE_HUBSPOT=true`. Verify a known test contact with `uv run python scripts/check_hubspot.py "$TEST_EMAIL"`. This performs a live read. Planning now sends ready email addresses and merged aliases to the [Contacts API](https://developers.hubspot.com/docs/api-reference/latest/crm/objects/contacts/guide).
3. Run `uv run leadflow plan-upload "$RUN"` and inspect the complete before/after diff in `plan.json`. Check that the target portal is correct. Set `HASH` to the returned plan hash.
4. To write directly, run `uv run leadflow upload "$RUN" "$HASH" --confirm`. For an MCP write, first run `uv run leadflow approve "$RUN" "$HASH"` yourself. The tool also requires the same hash and `confirm=true`. No MCP tool grants approval.

A changed diff blocks the upload. Writes use batches of up to 100 with a field allowlist, no blank overwrites and updates by record ID. Inspect `failures.json` after a partial result. If a request times out, check the portal, refresh the plan and review it again. The API cannot make a multi-batch import atomic.

**Privacy** — Treat SQLite, audit files, cached model responses, CSVs and plans as sensitive. They contain original contact details and are stored locally in plaintext. Log output excludes raw rows. Keep the data directory private and outside version control. Local models receive untrusted text, and homepage requests disclose the requested domain. Run only with data you are authorized to process.

## Evaluation

| Data | Method | Precision | Recall | F1 | Exact duplicate groups | Review | Seconds/1k | Calls | Tokens | Cache | Errors |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| summit | rules | 1.000 | 0.924 | 0.960 | 92.7% | 7.8% | 0.42 | 0 | 0 | 0.0% | 0 |
| nasty | rules | 0.957 | 0.468 | 0.629 | 64.5% | 56.4% | 0.39 | 0 | 0 | 0.0% | 0 |
| summit | qwen2.5:3b | 1.000 | 0.952 | 0.976 | 94.7% | 6.4% | 15.16 | 3 | 774 | 0.0% | 0 |
| nasty | qwen2.5:3b | 0.962 | 0.532 | 0.685 | 74.2% | 50.7% | 120.75 | 4 | 1013 | 0.0% | 0 |

The [full evaluation](evals/results.md) includes the threshold sweep and field breakdown. On the generated set, pre-merge field accuracy averaged 92.79%, below the 97% target. The hard set includes shared inboxes and people with similar names at different companies. Even with Qwen, about half of its records needed review. Both configurations flagged all four embedded instruction examples. The 8B model timed out locally and has no reported score.

The generator defaults to 600 people and seed 42. It duplicates 25% of people, injects invalid emails and phones at 2.5% each, uses a 1% role-address probability after the email check and adds 2% junk. A fifth of identities appear in the CRM fixture. The checked-in demo uses 40 people. Generated contacts, labels, homepage excerpts and challenge cases are synthetic.

```sh
uv run python scripts/generate_leads.py --output .leadflow/generated --count 600
uv run python -m evals.run_evals --smoke
uv run python -m evals.run_evals --models qwen2.5:3b
```

The full command rewrites the report. Omit `--models` for rules only, or append `llama3.1:8b` to compare a second installed model. Each benchmark uses a temporary store. Timings scale observed runtime to 1,000 input rows. The model comparison isolates duplicate decisions. The industry benchmark separately checks 50 hand-labelled excerpts.

## Development

```sh
uv run pre-commit install
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest --cov=leadflow --cov-fail-under=85
```

Tests use fake model replies, mocked HubSpot and an in-memory MCP client. CI also runs a small offline evaluation and secret scanning. See [design decisions](DECISIONS.md) for trade-offs and the [build brief](docs/BUILD_BRIEF.md) for the original scope.

## Limitations and next steps

The CRM lookup can only discover addresses present in the import. Ambiguous CRM identities stop the plan. The name rules can mishandle unfamiliar naming conventions, and email syntax checks cannot establish delivery. This local tool serializes writes and has no automatic rollback. Future work includes company associations, a review UI, more CRM adapters, optional paid enrichment and separate deliverability checks.
