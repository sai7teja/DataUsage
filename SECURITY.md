# Security & Privacy Architecture

This project handles sensitive utility invoices containing subscriber names, addresses, mobile numbers, emails, payment history, and potentially Aadhaar/GST identifiers. Security and zero binary retention are enforced in code, templates, Kubernetes runtime configuration, and CI.

---

## 1. Defense-in-Depth Control Matrix

| Threat Vector | Control Implemented | Enforcement Location |
| :--- | :--- | :--- |
| **Unauthorized Telegram Bot Discovery / Spam** | Pre-download identity gate (`from.id`, `chat.id`, `chat.type == "private"`, `!from.is_bot`), `download: false` on trigger, silent drop (zero reply to non-owners), BotFather `/setjoingroups Disable` & `/setprivacy Enable` | `Telegram Trigger`, `Verify Owner & Private Chat` |
| **Unbounded PDF / File Bomb** | Reject files lacking PDF MIME/extension, zero-byte files, or attachments `> 15 MB` (`15728640` bytes) prior to binary download | `Validate PDF Size & Type` |
| **Exposed Extractor Webhook** | Sub-workflow uses `Execute Workflow Trigger` (no HTTP webhook) and `callerPolicy: workflowsFromSameOwner` | Sub-workflow settings & trigger |
| **Aadhaar / PII Over-Retention** | Immediate `[Aadhaar Redacted]` overwrite inside `Validate & Redact` before returning to parent workflow; BigQuery & Google Sheets store only billing/bandwidth metrics (no subscriber name, mobile, email, or home address columns) | `Validate & Redact`, `sql/01_create_tables.sql` |
| **Persistent PDF / Binary Bloat in n8n** | Disabled execution payload saving (`none`), `pinData: {}` enforced, `HARD_DELETE_BUFFER=0`, hourly SQLite prune, bounded `64 KB` `/tmp/n8nEventLog.log` | Workflow settings & `k8s/n8n.yaml` |
| **SQL Injection in Dynamic BigQuery `MERGE`** | Strict regex whitelist on `statement_number` (`^[A-Za-z0-9_-]{3,40}$`), custom string escaping (`escSqlStr`), typed date/numeric formatters (`sqlDate`, `sqlFloat`, `sqlInt`), and single-dataset target | `Transform & Build SQL` |
| **Secret Leakage in Public Git** | `.gitignore`, `.gitleaks.toml`, placeholder-enforced `workflows/*.template.json`, `tests/test_security_hygiene.py`, and CI invariant validation | `.github/workflows/ci.yml`, `src/datausage/workflows.py` |

---

## 2. Why `Telegram Trigger` Sets `download: false`

In n8n, enabling `Download Images/Files` directly inside `Telegram Trigger` fetches binary attachments for **every** incoming Telegram update *before* any `If` filter node executes. Setting `additionalFields.download: false` guarantees n8n never fetches or allocates memory for files sent by unauthorized users or bots. Only after `Verify Owner & Private Chat` and `Validate PDF Size & Type` pass does the dedicated `Download PDF File` node download the attachment.

---

## 3. Verifying Zero PDF Retention on a Live Deployment

To confirm that processed PDF binaries are not accumulating on the n8n PVC or in SQLite:

1. Check execution tables and event logs inside the running pod (`kubectl exec deploy/n8n -- ...`):
   - Inspect `/tmp/n8nEventLog.log` size (`<= 64 KB`).
   - Confirm no `.pdf` files exist inside `/home/node/.n8n`.
   - Confirm `execution_entity` and `execution_data` remain near zero rows when inspected via SQLite or n8n Execution history.
2. Run the local invariant check against your exported workflow templates before committing any workflow update:
   ```bash
   datausage-workflows validate --workflows-dir workflows
   pytest -v tests/test_security_hygiene.py tests/test_workflows.py
   ```

---

## 4. Incident & Secret Rotation Checklist

If any deployment secret is ever suspected exposed:

1. **Telegram Bot Token:** Open [@BotFather](https://t.me/BotFather) -> `/revoke` -> select bot -> update the `telegramApi` credential inside n8n.
2. **Webhook Path UUID:** Generate a fresh UUID v4 (`uuidgen`), update `TELEGRAM_WEBHOOK_UUID` in `.env`, re-render, re-import, and republish the bot workflow.
3. **GCP Service Account Key:** Delete the compromised key revision in GCP IAM & Admin, generate a new JSON key, update the `googleApi` credential in n8n, and revoke old key revisions.
4. **LLM API Key:** Rotate the key on your LLM provider dashboard and update the `openAiApi` credential in n8n.
5. **n8n Encryption Key:** Avoid rotating without re-saving credentials, or back up workflows cleanly, update `N8N_ENCRYPTION_KEY` in `n8n-secrets`, and re-enter credentials in n8n.
