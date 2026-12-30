# JioFiberUsage — Zero-Retention Broadband Bill & Bandwidth Pipeline

An industrialized, privacy-first telemetry and billing automation platform for **JioFiber** PDF statements built with **n8n**, **Telegram Bot (HITL)**, **OpenAI-compatible LLM extraction**, **deterministic PDF parsing**, **Google BigQuery**, **Google Sheets**, and **Grafana Cloud**.

> [!IMPORTANT]
> **Public-Repository Privacy Model:** All n8n workflows, Kubernetes manifests, SQL DDL scripts, and configuration examples in this repository are strictly parameterized with placeholder tokens (`__...__`, `<PROJECT_ID>.<DATASET>`, `n8n.example.com`). No API tokens, Telegram IDs, service account keys, PDFs, or subscriber billing identifiers are tracked in Git.

---

## Architecture Overview

```mermaid
flowchart LR
    U["Owner Private Telegram Chat"] -->|"PDF Bill or /latest /help"| T["Telegram Trigger (download: false)"]
    T --> G{"Owner + Chat + Non-Bot Gate"}
    G -->|"Unauthorized / Group / Bot"| D["Silent Drop"]
    G -->|"/help or /start"| H["Send Usage Guide"]
    G -->|"/latest /stats /summary"| Q["Query Recent 6 Bills (BigQuery)"] --> S["Send Stats Reply"]
    G -->|"PDF <= 15 MB"| DL["Download PDF In-Memory Only"]
    DL --> SUB["Internal Sub-Workflow: Extract & Redact"]
    SUB --> EVAL["Deterministic SQL + Math & Duplicate Checks"]
    EVAL -->|"Duplicate or Math Variance"| HITL["Telegram Inline Approval (30m Timeout)"]
    EVAL -->|"Clean New Bill"| SYNC["BigQuery MERGE + Google Sheets Upsert"]
    HITL -->|"Approved"| SYNC
    HITL -->|"Cancelled"| CANCEL["Edit Status Cancelled"]
    SYNC --> DONE["Edit Single Success Receipt"]
    ERR["Error Trigger"] --> ALERT["Notify Owner on Error"]
```

---

## Telegram Bot Response (Demo)

<p align="center">
  <img src="docs/assets/telegram-bot-demo.jpg" width="320" alt="JioFiberUsage Telegram bot synced bill receipt" />
</p>

*Sample private-chat sync receipt after uploading a JioFiber PDF statement (subscriber ID, statement number, and internal dataset name redacted; EXIF metadata stripped).*

- **Google Sheet Workbook:** [Open JioFiber Usage Workbook](https://docs.google.com/spreadsheets/d/1kne66ypBsVpllk6EjPAedB6wbqdpKk2xUS9VA6gKmJU/edit?gid=603657857#gid=603657857) *(owner-only access — restricted to private viewing).*

---

## Key Engineering Guarantees

| Pillar | Implementation |
| :--- | :--- |
| **Owner-Only Telegram Gate** | `Telegram Trigger` sets `download: false`, `chatIds`, and `userIds`. `Verify Owner & Private Chat` enforces numeric `from.id`, numeric `chat.id`, `chat.type == "private"`, and `from.is_bot == false`. Unauthorized senders receive zero acknowledgement. |
| **Zero-PDF & Zero-PII Retention** | Workflows set `saveDataSuccessExecution: "none"`, `saveDataErrorExecution: "none"`, and `saveManualExecutions: false`. Kubernetes adds `EXECUTIONS_DATA_HARD_DELETE_BUFFER="0"`, hourly pruning/vacuuming, and bounds `n8nEventLog` to `64 KB` inside ephemeral `/tmp`. |
| **Hybrid LLM + Deterministic Extraction** | An internal-only sub-workflow (`callerPolicy: workflowsFromSameOwner`, zero webhooks) extracts complete structured JSON with Draft-07 validation, masks `aadhaar_number` (`[Aadhaar Redacted]`), and runs a deterministic regex parser across all multi-page weekly `Date`/`Volume` rows so long statements never truncate daily usage. |
| **Math Guards & HITL Confirmation** | Verifies `Connectivity + Platform == Combined` payable (`<= INR 1.00` tolerance) and daily breakdown sum vs headline monthly GB (`max(10 GB, 3%)` cycle-boundary tolerance). Duplicate statements or math discrepancies pause for Telegram inline button approval. |
| **Idempotent Storage & Fan-Out Control** | BigQuery writes use atomic `MERGE` statements on `statement_number` and `(statement_number, usage_date)`. Google Sheets uses `appendOrUpdate` on `statement_number` and `row_key`. `Edit Success Receipt` enforces `executeOnce: true` so N daily rows trigger only 1 Telegram receipt edit. |
| **Automated Security & Workflow CI** | GitHub Actions runs `gitleaks`, `ruff`, `pytest`, `datausage-workflows validate`, and synthetic template rendering checks on every push and pull request. |

---

## Repository Structure

```text
DataUsage/
├── .github/workflows/ci.yml              # Gitleaks + Ruff + Pytest + template validation CI
├── .gitleaks.toml                        # Custom Telegram/FreeLLMAPI/ntfy/Sheet regex guards
├── .gitignore                            # Blocks .env, dist/, rendered JSONs, keys, PDFs
├── ARCHITECTURE.md                       # Node-level design, hybrid parser, and K8s memory model
├── SECURITY.md                           # Threat model, SQL injection guards, zero-retention controls
├── docs/
│   ├── assets/
│   │   └── telegram-bot-demo.jpg         # Redacted Telegram sync receipt screenshot
│   ├── GRAFANA_ANALYTICS.md              # Grafana Cloud BigQuery wiring & dashboard panel blueprint
│   ├── SCHEMAS.md                        # BigQuery (31+8 cols) & Google Sheets (24+9 cols) specs
│   └── TROUBLESHOOTING.md                # Production postmortems & debugging runbook
├── k8s/
│   ├── n8n-secrets.env.example           # Kubernetes Secret template (never commit populated file)
│   └── n8n.yaml                          # Production Deployment, PVC, Service & Traefik Ingress
├── sql/
│   ├── 01_create_tables.sql              # Idempotent BigQuery schema DDL (partitioned & clustered)
│   └── 02_grafana_analytics_queries.sql  # 7 production Grafana BigQuery analytical queries
├── src/datausage/
│   ├── bill_parser.py                    # Deterministic PDF parser & math check Python mirror
│   ├── cli.py                            # `datausage-workflows` CLI (validate / render)
│   └── workflows.py                      # Workflow sanitizer, invariant validator & renderer
├── tests/
│   ├── test_bill_parser.py               # Weekly table extraction, date, math & redaction tests
│   ├── test_security_hygiene.py          # Repo-wide secret, IP, key & PDF leak assertions
│   └── test_workflows.py                 # Template invariant, render round-trip, K8s & SQL tests
└── workflows/
    ├── jiofiber-pdf-to-complete-json.template.json
    ├── jiofiber-smart-telegram-bot.template.json
    └── workflow.env.example              # Local rendering variables template
```

---

## Quickstart & Production Deployment

### 1. Prerequisites
1. **Google Cloud Platform:** BigQuery API + Google Sheets API enabled, plus a dedicated Service Account JSON key. Grant the Service Account BigQuery write access (`roles/bigquery.dataEditor`, `roles/bigquery.jobUser`) on your dataset, and share the target Google Sheet with the Service Account email as **Editor**.
2. **Telegram Bot:** Create a private bot with [@BotFather](https://t.me/BotFather) and apply recommended hardening:
   - `/setjoingroups` -> `Disable`
   - `/setprivacy` -> `Enable`
   - `/setcommands` -> `latest`, `compare`, `month`, `top`, `year`, `plan`, `spark`, `health`, `help`
3. **LLM Endpoint:** An OpenAI-compatible chat endpoint + API key supporting long context JSON extraction (configured in n8n as an `openAiApi` credential).
4. **Kubernetes / Container Host:** A running Kubernetes cluster (e.g., K3s behind Traefik TLS Ingress) or Docker host exposing HTTPS webhooks for Telegram.

### 2. Bootstrap BigQuery Tables
Replace `<PROJECT_ID>.<DATASET>` in [`sql/01_create_tables.sql`](sql/01_create_tables.sql) and execute it in BigQuery Studio or via CLI:

```bash
sed 's/<PROJECT_ID>/my-gcp-project/g; s/<DATASET>/broadband_analytics/g' \
  sql/01_create_tables.sql | bq query --use_legacy_sql=false
```

### 3. Deploy `n8n` on Kubernetes
Create an untracked `n8n-secrets.env` from [`k8s/n8n-secrets.env.example`](k8s/n8n-secrets.env.example) with a fresh 32-byte encryption key (`openssl rand -hex 32`), update the Ingress host in [`k8s/n8n.yaml`](k8s/n8n.yaml), and apply:

```bash
kubectl create secret generic n8n-secrets \
  --from-env-file=n8n-secrets.env \
  --dry-run=client -o yaml | kubectl apply -f -

kubectl apply -f k8s/n8n.yaml
kubectl rollout status deployment/n8n
```

### 4. Configure n8n Credentials
Inside the n8n UI, create three credentials and record their IDs/names:
1. **Telegram API** (`telegramApi`) -> Your BotFather token.
2. **Google Service Account** (`googleApi`) -> Your GCP Service Account email + private key (with Sheets & BigQuery scopes).
3. **OpenAI API** (`openAiApi`) -> Base URL + API key for your LLM provider.

### 5. Validate & Render Workflows Locally
Install the Python toolkit in a virtual environment, copy [`workflows/workflow.env.example`](workflows/workflow.env.example) to gitignored `.env`, and render deployable JSON artifacts into gitignored `dist/`:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
pip install -e .

cp workflows/workflow.env.example .env
chmod 600 .env
# Edit .env with your numeric Telegram ID, UUID v4 webhook ID, GCP project/dataset, and Sheet ID

datausage-workflows validate --workflows-dir workflows
datausage-workflows render --workflows-dir workflows --env-file .env --out-dir dist
```

Import order into n8n:
1. Import `dist/jiofiber-pdf-to-complete-json.rendered.json` first and publish/save it. Note its generated n8n workflow ID.
2. Put that ID in `.env` as `SUBWORKFLOW_ID=...` and re-run `datausage-workflows render`.
3. Import `dist/jiofiber-smart-telegram-bot.rendered.json`, open it, verify the `Execute Workflow` link points to the sub-workflow, and **Publish** the bot workflow.

### 6. Daily Usage
In a private Telegram chat with your bot:
- Send `/help` to verify connectivity and command menu.
- Upload any **JioFiber PDF statement** (sent as a File/Document, `<= 15 MB`). The bot replies with a status message, extracts billing + daily tables in ~25s, checks math & duplicates, asks for confirmation if needed, syncs BigQuery + Google Sheets, and edits the status message into a concise summary receipt.
- Send `/latest` (or `/stats`) at any time to view your 6 most recently stored billing cycles from BigQuery — complete with inline drill-down buttons (`Latest`, `Compare`, `Peaks`, `Year`, `Plan Fit`, `Sparkline`, `Health`). Synced receipts also include `Daily Sparkline` and `Compare` buttons.
- Additional zero-LLM instant commands (`<1s` BigQuery `SELECT`-only, regex-validated):
  - `/compare` (or `/diff`) — Latest 2 cycles side-by-side (`GB +/-%`, `₹ +/-`, `cost/GB`, `peak day`).
  - `/month <MMM-YYYY>` (e.g., `/month DEC-2026` or `/month 2026-12`) — Single-cycle breakdown with connectivity/platform tax split.
  - `/top` (or `/peaks`) — Top 5 heaviest usage days ever + weekday vs weekend average.
  - `/year` — Yearly TB, total spend, avg cost/GB & max FUP%.
  - `/plan` — Plan-fit check against the `3,300 GB` FUP cap over the last 6 cycles.
  - `/spark [stmt]` — Daily usage Unicode sparkline + top 5 days for a cycle.
  - `/health` — Row counts, latest cycle age, last sync timestamp & unresolved math warnings.

---

## Development & Local Testing

```bash
ruff check src tests
pytest -v
datausage-workflows validate --workflows-dir workflows
```

See [ARCHITECTURE.md](ARCHITECTURE.md), [SECURITY.md](SECURITY.md), [`docs/SCHEMAS.md`](docs/SCHEMAS.md), [`docs/TROUBLESHOOTING.md`](docs/TROUBLESHOOTING.md), and [`docs/GRAFANA_ANALYTICS.md`](docs/GRAFANA_ANALYTICS.md) for deep technical details.
