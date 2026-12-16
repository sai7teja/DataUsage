# System Architecture & Internals

This document details the two-workflow n8n orchestration design, hybrid LLM + deterministic parsing strategy, and Kubernetes resource/retention architecture in **DataUsage**.

---

## 1. Two-Workflow Separation

The automation is split into two distinct n8n workflows to enforce least privilege, retry isolation, and clean payload boundaries:

| Workflow Template | Role | Nodes | Trigger Surface | External Access |
| :--- | :--- | :--- | :--- | :--- |
| [`workflows/jiofiber-smart-telegram-bot.template.json`](workflows/jiofiber-smart-telegram-bot.template.json) | Orchestration, HITL, SQL & Sync | `34` | `Telegram Trigger` + `Error Trigger` | Telegram Bot API, BigQuery, Google Sheets |
| [`workflows/jiofiber-pdf-to-complete-json.template.json`](workflows/jiofiber-pdf-to-complete-json.template.json) | Pure PDF Extraction & Redaction | `9` | `Sub-workflow Trigger` (`workflowsFromSameOwner`) | OpenAI-compatible LLM endpoint only |

### Why Separate the Extractor?
1. **Zero Webhook Surface:** The PDF extractor exposes no HTTP webhook or public trigger; only workflows owned by the same n8n user can invoke it.
2. **Independent Retry Budget:** LLM requests on large multi-page PDFs use `retryOnFail: true`, `maxTries: 2`, `waitBetweenTries: 1500`, and `timeout: 180000` inside `FreeLLMAPI Chat Model` without re-triggering Telegram downloads or BigQuery probes.
3. **Reusable Contract:** The extractor outputs a canonical 8-section JSON object that can be consumed by future batch importers or CLI workflows without touching Telegram nodes.

---

## 2. Node-by-Node Inventory

### A. Main Bot Workflow (`34` Nodes)

1. **Security & Intent Routing (`5` nodes)**
   - `Telegram Trigger` (`n8n-nodes-base.telegramTrigger`): Listens to `message` updates with `download: false`, `chatIds`, and `userIds` locked to owner.
   - `Verify Owner & Private Chat` (`n8n-nodes-base.if`): Requires `from.id == OWNER`, `chat.id == OWNER`, `chat.type == "private"`, and `from.is_bot == false`. False branch terminates silently.
   - `Route Message Intent` (`n8n-nodes-base.switch`): Routes PDF documents, `/latest|/stats|/summary`, `/start|/help`, and unsupported fallback messages.
   - `Send Help Message`, `Reply Unsupported Input`: Immediate user guidance.

2. **PDF Validation, Download & Extraction (`8` nodes)**
   - `Validate PDF Size & Type`: Enforces `(application/pdf|.pdf$)` and `0 < file_size <= 15,728,640` bytes (`15 MB`).
   - `Reply Invalid Attachment`: Rejects oversized or non-PDF attachments with size/MIME diagnostics.
   - `Send Typing Action` (`onError: continueRegularOutput`) -> `Send Processing Status` (posts editable progress receipt and records `message_id`).
   - `Download PDF File` (`resource: file`, `operation: get`, `download: true`) -> `Attach PDF Metadata` (normalizes binary key to `data` and forwards `chatId`, `statusMessageId`, `telegramFileName`).
   - `Extract JioFiber Bill JSON`: Invokes the sub-workflow synchronously (`waitForSubWorkflow: true`).

3. **Deterministic SQL Construction, Math Checks & HITL Approval (`7` nodes)**
   - `Transform & Build SQL` (`Code`): Normalizes dates (`DD-MMM-YYYY` -> `YYYY-MM-DD`), derives `bill_month`, computes FUP % / cost per GB / peak day, checks payable math & daily usage drift, builds SQL-escaped `checkDupSql`, `mergeBillSql`, `mergeDailySql`, plus normalized `billSheetRow` and `dailySheetRows`.
   - `Check Duplicate in BigQuery` (`alwaysOutputData: true`): Queries `jiofiber_bills` for existing `statement_number`.
   - `Evaluate Duplicate or Warning`: Builds human-readable warning prompt if duplicate OR math anomaly detected.
   - `Needs User Confirmation?` -> `Ask Confirm Overwrite` (`sendAndWait`, double approval buttons, 30-minute wait timeout) -> `Was Overwrite Approved?`.
   - `Update Status Cancelled` edits the status receipt cleanly when declined; `Proceed to Sync` merges approved and auto-approved paths.

4. **Idempotent Dual Storage Sync (`9` nodes)**
   - `Upsert BigQuery Bill` (`alwaysOutputData: true`) -> `Upsert BigQuery Daily Usage` (`alwaysOutputData: true`).
   - `Ensure Bills Tab` (`alwaysOutputData: true`, `onError: continueRegularOutput`) -> `Prepare Bill Sheet Row` -> `Upsert Sheet Bills Tab` (key: `statement_number`).
   - `Ensure Daily Tab` (`alwaysOutputData: true`, `onError: continueRegularOutput`) -> `Prepare Daily Sheet Rows` (`N` items) -> `Upsert Sheet Daily Tab` (key: `row_key` = `<statement_number>_<usage_date>`).
   - `Edit Success Receipt` (`executeOnce: true`): Collapses the `N` daily-row items back to a single Telegram `editMessageText` call.

5. **Stats Query & Error Alerting (`5` nodes)**
   - `Query Recent Bills` (`alwaysOutputData: true`) -> `Format Stats Message` -> `Send Stats Reply`.
   - `On Bot Error` (`errorTrigger`) -> `Notify Owner on Error` (HTML alert with failed node name, error message, and execution ID).

### B. Extraction Sub-Workflow (`9` Nodes)

1. `Sub-workflow Trigger` (`executeWorkflowTrigger`, `inputSource: passthrough`).
2. `Normalize PDF Binary` (`Code`): Normalizes incoming binary key into `binary.data`.
3. `Extract From File (PDF)` (`extractFromFile`, `operation: pdf`, `joinPages: true`).
4. `Has Extracted Text?` (`If`) -> `Throw Empty PDF Error` on blank/scanned/encrypted PDFs.
5. `Structure Bill JSON` (`chainLlm` with `hasOutputParser: true`) wired to `FreeLLMAPI Chat Model` (`temperature: 0`, `maxTokens: 16384`, `timeout: 180000`) and `Structured Output Parser` (`Draft-07` manual JSON schema covering 8 top-level sections).
6. `Validate & Redact` (`Code`): Strips accidental markdown fences, validates all 8 required sections, masks `aadhaar_number`, recovers missing `plan_code`, and runs the deterministic multi-page `Date`/`Volume`/`Charges` table extractor.

---

## 3. Hybrid LLM + Deterministic PDF Strategy

Multi-page ISP PDFs frequently contain a full month (`28-31` days) of usage split across 4–5 weekly tables alongside itemised session logs. Pure LLM structured outputs risk stopping or omitting trailing weeks on long statements.

**How `Validate & Redact` solves this reliably:**
1. Let the LLM extract complex prose, nested billing tables, GST breakdowns, addresses, and plan descriptions into the strict 8-section JSON schema.
2. Concurrently scan the raw extracted PDF text with line-anchored regexes matching `Date ...` followed by `Volume ...` (and optional `Charges ...`) blocks — logic mirrored verbatim in [`src/datausage/bill_parser.py`](src/datausage/bill_parser.py).
3. Compare day counts (`detDays > existingDays`). Whenever deterministic extraction recovers more calendar days than the LLM JSON array, automatically replace `usage_summary.weekly_data_breakdown` with the deterministic parse.

---

## 4. Kubernetes Memory, Locking & Zero-Retention Architecture

Defined in [`k8s/n8n.yaml`](k8s/n8n.yaml):

- **Memory Sizing (`2048Mi` limit / `--max-old-space-size=1280`):** Parsing multi-megabyte PDFs inside V8 alongside LangChain Zod/AJV validation spikes memory past `1024Mi`. Setting V8's heap limit slightly below the container cgroup limit allows Node.js garbage collection to trigger before the kernel OOM-killer (`Exit 137`) terminates the pod.
- **`strategy: Recreate` on Single-Replica PVC:** SQLite (`database.sqlite`) on a `ReadWriteOnce` `PersistentVolumeClaim` encounters file lock / WAL contention if a second pod starts during `RollingUpdate`. `Recreate` terminates the old pod cleanly before starting the replacement.
- **Zero-PDF Retention Controls:**
  - `EXECUTIONS_DATA_SAVE_ON_ERROR=none`, `EXECUTIONS_DATA_SAVE_ON_SUCCESS=none`, `EXECUTIONS_DATA_SAVE_MANUAL_EXECUTIONS=false`
  - `EXECUTIONS_DATA_PRUNE=true`, `EXECUTIONS_DATA_MAX_AGE=1`, `EXECUTIONS_DATA_MAX_COUNT=10`, `EXECUTIONS_DATA_PRUNE_MAX_COUNT=10`, `EXECUTIONS_DATA_HARD_DELETE_BUFFER=0`, `EXECUTIONS_DATA_PRUNE_HARD_DELETE_INTERVAL=1`
  - `DB_SQLITE_VACUUM_ON_STARTUP=true`
  - `N8N_EVENTBUS_LOGWRITER_LOGFULLPATH=/tmp/n8nEventLog.log`, `KEEPFILES=1`, `MAXFILESIZEINKB=64` (keeps transient telemetry off persistent disk and caps growth to 64 KB).
