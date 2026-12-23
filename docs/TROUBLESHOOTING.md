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

## 10. Free-Tier LLM Truncation, `413` ITPM Caps & `300s` Hangs

- **Symptoms Observed Across Free Routes:**
  1. Thinking models (e.g., `gemini-3-flash-preview`) consumed the `16384` `maxTokens` budget on internal reasoning tokens and cut off mid-JSON at only `652` visible completion tokens (`finish_reason: length` -> `Model output doesn't fit required format`).
  2. High-speed free-tier routes (e.g., Groq `gpt-oss-120b` / `qwen3.8-27b`) rejected full 9–10 page bills + `26.7 KB` schemas with HTTP `413` (`ITPM: Limit 7000, Requested 11155`).
  3. Queued free NIM endpoints (e.g., `glm-5.3-flash`) stalled for the full `300s` workflow timeout (`AbortError`).
- **Fix:**
  - Shrunk `Structured Output Parser` from `26.7 KB` -> `2.6 KB` (`-90%`, dropping unused `itemised_data_sessions` and unnecessary subscriber PII), stripped `Itemised Usage` row bodies from the LLM prompt (keeping `Data Total <count>`), and lowered `maxTokens` to `4096` with `timeout: 45000`.
  - Set `onError: continueRegularOutput` (`retryOnFail: false`) on `Structure Bill JSON` and added a full deterministic JioFiber PDF regex fallback inside `Validate & Redact`.

## 11. Page-1 Summary Header & Column-Interleaved PDF Stream Bugs (`data_volume_gb = 0`)

- **Symptom:** When the LLM hit a rate-limit cooldown and the deterministic fallback parser ran, `statement_number`, dates, payables, and `30` daily rows (`632.649 GB`) were extracted, yet `data_volume_gb` stayed `0 GB`, triggering the *"Confirmation Required (Math Check)"* prompt on a brand-new bill.
- **Root Causes (Three Compounding Bugs):**
  1. **Page-1 header trap:** Anchoring on `Connectivity Services` / `Platform Services` matched side-by-side labels inside Page 1's summary table header (leaving `connText` ~25 chars long), and Page 3's `2. Usage Charges` section also prints a leading `Data 0.000 GB` line.
  2. **Column-interleaved `pdf-parse` stream order:** Even after slicing Pages 3 and 7, JioFiber's PDF content stream emits table cells **column-by-column** rather than row-by-row (`Data VAS 00:00:00 379.967 GB ... 0.000 GB`, `SGST(9%) CGST(9%) 9.45 9.45`, and unspaced cell boundaries like `20-Jan-2026105.00Total` or `582.92123.90`). Any regex expecting `Data` immediately before `<val> GB` failed silently and returned `0`.
  3. **`Fibr?e` typo on Page 7:** `Your Jio Fibr?e Bill from` matched `"Fibre"` (Page 3) but **not** `"Fiber"` (Page 7), leaving Platform Services merged into Connectivity Services.
- **Why It Was Missed Initially:** Early checks inspected visual/coordinate-sorted (`(y, x)`) layout where `Data 379.967 GB` appears adjacent on a row, and the earlier test run did not isolate `pdf-parse`'s raw stream ordering under a real `429` LLM fallback.
- **Fix:**
  - Switched section splitting to `Your\s+Jio\s+Fib(?:re|er)\s+Bill\s+from`.
  - Updated `data_volume_gb` extraction to accept any positive decimal `([\d,]+\.\d{1,3})\s*GB` inside the `Total Usage Summary` block (skipping `0.000 GB` and integer FUP limits like `3300 GB`), with row-ordered and pre-weekly fallbacks.
  - Added column-interleaved `SGST`/`CGST` tax-pair matching, positive-only taxable-row filtering, date-anchored Platform Plan Charges fallback, `a + b ≈ c` payable guards, `240`-char `Base Monthly Rental` lookup, and `Payment in the Billing Period` fallbacks for `payment_received` and unspaced `transaction_mode`.
  - Verified live under an actual FreeLLMAPI rate-limit cooldown (`exec=74`/`exec=73`: `Validate & Redact` finished in `0.11s`, full Telegram -> BigQuery -> Sheets auto-save succeeded in `28.2s` with zero math warnings and `0` leftover files in `/home/node/.n8n/storage`).

## 12. Pre-LLM PII Exposure, `Itemised Usage` Glued Totals & Edge-Case Audit

- **Issues Found During Deep Audit:**
  1. **Unspaced `Data Total<count>` bypassed stripping:** `Structure Bill JSON` used `(?=Data\s+Total\s+\d+)`, leaving all itemised session rows inside the prompt when `pdf-parse` emitted `Data Total32` without a space.
  2. **Pre-LLM header PII & schema exposure:** Subscriber name, email, phone/Jio number, Account Number, and masked/full Aadhaar appeared in `Bill Text:` before calling FreeLLMAPI (Aadhaar was only scrubbed *after* the LLM returned), and `aadhaar_number` remained in `Structured Output Parser`.
  3. **Secondary parser/SQL/HTML edge cases:** Glued GST pairs (`9.459.45`), interstate `IGST`, glued `Data Total32`, daily usage rows with `MB` units / thousands commas / single-digit days, `check_bill_math` skipping warnings when `summary_data_gb == 0` in `bill_parser.py`, unescaped CR/LF in BigQuery `escSqlStr`, and unescaped `&`/`<`/`>` in Telegram HTML messages (`file_name`, `plan_code`, `error.message`).
- **Fix:**
  - Updated `Structure Bill JSON` to strip up to `Data\s+Total\s*\d+` and scrub email, phone/Jio numbers (without eating `Statement No.`), Account Number, masked/full Aadhaar, and salutation/name lines before calling FreeLLMAPI; dropped `aadhaar_number` from `Structured Output Parser` while keeping `[Aadhaar Redacted]` defense-in-depth inside `Validate & Redact`.
  - Updated `Validate & Redact` and [`src/datausage/bill_parser.py`](../src/datausage/bill_parser.py) for glued GST, `IGST`, `Data Total\s*`, `MB -> GB` conversion, commas, single-digit dates, and `summary_data_gb == 0` math warnings.
  - Hardened `escSqlStr` against CR/LF in `Transform & Build SQL` and HTML-escaped dynamic strings in `Send Processing Status`, `Reply Invalid Attachment`, `Edit Success Receipt`, and `Notify Owner on Error`.
