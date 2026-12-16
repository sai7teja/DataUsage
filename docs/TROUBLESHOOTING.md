# Production Troubleshooting & Engineering Postmortems

Documented issues observed during development, deployment, and backfill testing of the JioFiberUsage pipeline, along with root causes and permanent safeguards.

---

## 1. LangChain `Structured Output Parser` Rejects OpenAPI `nullable` Keywords

- **Symptom:** `Model output doesn't fit required format` or schema compilation failure before LLM output even arrives.
- **Root Cause:** n8n `@n8n/n8n-nodes-langchain.outputParserStructured` validates against **JSON Schema Draft-07**, where OpenAPI `nullable: true` properties fail validation or confuse parser adapters.
- **Fix:** Rewrote all optional properties in `Structured Output Parser` using Draft-07 type unions (e.g., `"type": ["string", "null"]`, `"type": ["number", "null"]`) and enforced `Draft7Validator.check_schema(...)` in [`src/datausage/workflows.py`](../src/datausage/workflows.py).

## 2. Truncated Weekly Tables on 5+ Page Statements

- **Symptom:** Daily sum differed significantly from headline monthly `data_volume_gb` because only Week 1 (`7` rows) survived JSON extraction on long statements containing extensive itemised session logs.
- **Root Cause:** Long PDFs push token generation near model output limits even when the prompt asks for every table.
- **Fix:** Increased `FreeLLMAPI Chat Model` to `maxTokens: 16384` and `timeout: 180000`, and added a **deterministic line-by-line regex parser** inside `Validate & Redact` (mirrored in [`src/datausage/bill_parser.py`](../src/datausage/bill_parser.py)) that scans raw PDF text for all `Date` + `Volume` + `Charges` blocks and replaces `weekly_data_breakdown` whenever deterministic row count exceeds the LLM's extracted count.

## 3. Billing Cycle Rollover & Date Boundary Drift (`bill_month`)

- **Symptom:** Cycles spanning two calendar months (e.g., `21-Oct` to `20-Nov`) risk mislabeling if anchored purely to `usage_from` or ambiguous summary tables, and JioFiber's summary table sometimes diverges slightly from summed midnight-to-midnight daily counters around cycle rollover.
- **Fix:**
  - `bill_month` anchors cleanly via `usage_to || usage_from || statement_date`.
  - Monthly-vs-daily reconciliation allows a cycle-boundary tolerance of `max(10 GB, 3% of monthly GB)` before raising a `math_warning` HITL confirmation prompt in Telegram.

## 4. `Null` Plan Code Returned by LLM

- **Symptom:** `plan_details.plan_code` arrived `null` on certain bill layouts even though `plan_details.description` began with `<PLAN_CODE>: ...`.
- **Fix:** Added a regex fallback inside `Validate & Redact` (`^([^:]{3,60}):`) to recover `plan_code` automatically before building SQL or Sheet payloads.

## 5. Stale OAuth Credentials Blocking Service Account Google Sheets Nodes

- **Symptom:** Google Sheets nodes configured with `authentication: "serviceAccount"` still failed with OAuth errors or empty tabs after switching from user OAuth to a Service Account.
- **Root Cause:** Older node JSON retained a lingering `googleSheetsOAuth2Api` entry inside `credentials` alongside `googleApi`.
- **Fix:** Stripped `googleSheetsOAuth2Api` completely from all `serviceAccount` nodes and added an automated invariant assertion in `validate_workflow_invariants`.

## 6. N× Receipt Spams & Dead-Branch Halts in Multi-Item Pipelines

- **Symptom:**
  - Empty query result on `Query Recent Bills` (`/latest` on a fresh database) halted the branch before `Format Stats Message`.
  - Creating tabs (`Ensure Bills Tab`) threw an error on existing tabs, or sending `30` daily rows triggered `30` parallel `Edit Success Receipt` calls.
- **Fix:**
  - Set `alwaysOutputData: true` on `Check Duplicate in BigQuery`, `Upsert BigQuery Bill`, `Upsert BigQuery Daily Usage`, `Ensure Bills Tab`, `Ensure Daily Tab`, and `Query Recent Bills`.
  - Set `onError: continueRegularOutput` on tab creation nodes.
  - Set `executeOnce: true` on `Edit Success Receipt`.

## 7. Pod `OOMKilled` (`Exit 137`) & SQLite Lock Contention on Rollouts

- **Symptom:** Processing a large statement or rolling an update caused Kubernetes pod restarts (`Exit 137`) or SQLite `SQLITE_BUSY` lock errors against the `ReadWriteOnce` PVC.
- **Fix:** Updated [`k8s/n8n.yaml`](../k8s/n8n.yaml) to `memory: 2048Mi`, set `NODE_OPTIONS="--max-old-space-size=1280"` so V8 GC collects before kernel OOM, and switched deployment strategy to `Recreate`.

## 8. Persistent PDF & Execution Log Growth Inside PVC

- **Symptom:** n8n's SQLite database (`database.sqlite`) and event bus log (`n8nEventLog.log`) grew across test executions, defeating zero-PDF retention.
- **Fix:** Set workflow settings `saveDataSuccessExecution: "none"`, `saveDataErrorExecution: "none"`, `saveManualExecutions: false`, enabled Kubernetes aggressive pruning (`EXECUTIONS_DATA_HARD_DELETE_BUFFER=0`, `PRUNE_HARD_DELETE_INTERVAL=1`, `DB_SQLITE_VACUUM_ON_STARTUP=true`), and moved the event log to `/tmp/n8nEventLog.log` capped at `1 × 64 KB` file.

## 9. `"Unpublish to execute"` Notice on `Telegram Trigger`

- **Symptom:** Clicking **Execute workflow** inside the n8n editor fails with *"Because of limitations in Telegram Trigger, n8n can't listen for test executions at the same time as listening for production ones. Unpublish the workflow to execute."*
- **Root Cause:** Telegram Bot API allows only one active `setWebhook` endpoint per bot token. When the production workflow is **Published**, the production webhook owns the bot token.
- **Workaround:** Keep the workflow **Published** for live testing and upload a PDF or send `/latest` directly in Telegram (inspecting results via `/latest` or BigQuery), OR temporarily unpublish while debugging in the editor and re-publish immediately afterward.
