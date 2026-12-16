"""Workflow sanitization, security/retention invariant validation, and local rendering."""

from __future__ import annotations

import copy
import json
import re
from typing import Any

from jsonschema import Draft7Validator

_TEMPLATE_TOKENS = (
    "__OWNER_TELEGRAM_ID_NUM__",
    "__OWNER_TELEGRAM_ID__",
    "__TELEGRAM_WEBHOOK_UUID__",
    "__GCP_PROJECT_ID__",
    "__BQ_DATASET__",
    "__GOOGLE_SHEET_ID__",
    "__TELEGRAM_CRED_ID__",
    "__TELEGRAM_CRED_NAME__",
    "__GCP_SA_CRED_ID__",
    "__GCP_SA_CRED_NAME__",
    "__LLM_CRED_ID__",
    "__LLM_CRED_NAME__",
    "__SUBWORKFLOW_ID__",
)

_GENERIC_SECRET_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("Telegram bot token", re.compile(r"\b\d{8,12}:AA[A-Za-z0-9_-]{30,}\b")),
    ("FreeLLMAPI key", re.compile(r"freellmapi-[A-Za-z0-9_-]{12,}", re.IGNORECASE)),
    ("OpenAI-style secret key", re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b")),
    ("Google API key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("ntfy bearer token", re.compile(r"\btk_[A-Za-z0-9]{20,}\b")),
    ("Private key material", re.compile(r"-----BEGIN (?:[A-Z ]+ )?PRIVATE KEY-----")),
    (
        "Google Service Account email",
        re.compile(r"\b[a-z0-9-]+@[a-z0-9-]+\.iam\.gserviceaccount\.com\b", re.IGNORECASE),
    ),
    (
        "Google Spreadsheet literal ID URL",
        re.compile(r"docs\.google\.com/spreadsheets/d/[A-Za-z0-9_-]{20,}"),
    ),
    (
        "Public IPv4 literal",
        re.compile(
            r"(?<![.\d])(?!(?:127\.0\.0\.1|0\.0\.0\.0|10\.\d{1,3}\.\d{1,3}\.\d{1,3}|"
            r"192\.168\.\d{1,3}\.\d{1,3}|172\.(?:1[6-9]|2\d|3[0-1])\.\d{1,3}\.\d{1,3}))"
            r"(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)(?:\.(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)){3}(?![.\d])"
        ),
    ),
]

_PERSONAL_EMAIL_RE = re.compile(
    r"\b[A-Za-z0-9._%+-]+@(?!example\.(?:com|org|net)\b)[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"
)

_REQUIRED_RENDER_KEYS = {
    "OWNER_TELEGRAM_ID": re.compile(r"^\d{5,15}$"),
    "TELEGRAM_WEBHOOK_UUID": re.compile(r"^[0-9a-fA-F-]{16,64}$"),
    "GCP_PROJECT_ID": re.compile(r"^[a-z][a-z0-9-]{4,48}$"),
    "BQ_DATASET": re.compile(r"^[A-Za-z_][A-Za-z0-9_]{1,64}$"),
    "GOOGLE_SHEET_ID": re.compile(r"^[A-Za-z0-9_-]{20,80}$"),
}

_OPTIONAL_RENDER_DEFAULTS = {
    "TELEGRAM_CRED_ID": "telegramBotCred01",
    "TELEGRAM_CRED_NAME": "Telegram JioFiber Bot",
    "GCP_SA_CRED_ID": "gcpServiceAcct01",
    "GCP_SA_CRED_NAME": "GCP Service Account",
    "LLM_CRED_ID": "llmOpenAICred01",
    "LLM_CRED_NAME": "OpenAI-Compatible LLM",
    "SUBWORKFLOW_ID": "subworkflowId001",
}

_KEEP_TOP_KEYS = (
    "id",
    "name",
    "nodes",
    "connections",
    "pinData",
    "settings",
    "nodeGroups",
    "tags",
    "meta",
)


def sanitize_workflow_payload(
    raw_workflow: dict[str, Any],
    *,
    workflow_role: str,
    private_replacements: list[tuple[str, str]] | None = None,
) -> dict[str, Any]:
    """Strip runtime metadata, pinData, OAuth remnants, and private IDs into a public template."""
    wf = copy.deepcopy(raw_workflow)
    cleaned: dict[str, Any] = {}
    for key in _KEEP_TOP_KEYS:
        if key in wf:
            cleaned[key] = wf[key]

    cleaned["id"] = "__MAIN_WORKFLOW_ID__" if workflow_role == "bot" else "__SUBWORKFLOW_ID__"
    cleaned["pinData"] = {}

    # Normalize node credentials & remove stale OAuth entries on serviceAccount nodes
    for node in cleaned.get("nodes", []):
        params = node.get("parameters", {})
        creds = node.get("credentials")
        if isinstance(creds, dict):
            if params.get("authentication") == "serviceAccount":
                creds.pop("googleSheetsOAuth2Api", None)
            if "telegramApi" in creds:
                creds["telegramApi"] = {
                    "id": "__TELEGRAM_CRED_ID__",
                    "name": "__TELEGRAM_CRED_NAME__",
                }
            if "googleApi" in creds:
                creds["googleApi"] = {
                    "id": "__GCP_SA_CRED_ID__",
                    "name": "__GCP_SA_CRED_NAME__",
                }
            if "openAiApi" in creds:
                creds["openAiApi"] = {
                    "id": "__LLM_CRED_ID__",
                    "name": "__LLM_CRED_NAME__",
                }

        # Scrub hardcoded Sheet cached metadata & subworkflow URL references
        if node.get("type") == "n8n-nodes-base.googleSheets":
            doc_id = params.get("documentId")
            if isinstance(doc_id, dict):
                doc_id.pop("cachedResultUrl", None)
                doc_id["cachedResultName"] = "JioFiber Usage Workbook"
                doc_id["value"] = "__GOOGLE_SHEET_ID__"

        if node.get("type") == "n8n-nodes-base.executeWorkflow":
            wf_id_cfg = params.get("workflowId")
            if isinstance(wf_id_cfg, dict):
                wf_id_cfg["value"] = "__SUBWORKFLOW_ID__"
                wf_id_cfg.pop("cachedResultUrl", None)
                wf_id_cfg["cachedResultName"] = "JioFiber PDF to Complete JSON"

        if node.get("type") == "n8n-nodes-base.telegramTrigger":
            node["webhookId"] = "__TELEGRAM_WEBHOOK_UUID__"

        # Replace numeric owner Telegram ID explicitly inside Verify Owner conditions
        if node.get("name") == "Verify Owner & Private Chat":
            for cond in params.get("conditions", {}).get("conditions", []):
                if isinstance(cond.get("rightValue"), int):
                    cond["rightValue"] = "__OWNER_TELEGRAM_ID_NUM__"

        # Scrub example plan code comment inside Validate & Redact if present
        if node.get("name") == "Validate & Redact" and "jsCode" in params:
            params["jsCode"] = params["jsCode"].replace(
                '("399+200(13 OTT) 1M: ...")',
                '("<plan_code>: ...")',
            )

    serialized = json.dumps(cleaned, indent=2, ensure_ascii=False)
    for src, dst in private_replacements or []:
        serialized = serialized.replace(src, dst)

    return json.loads(serialized)


def _check_template_placeholders(wf: dict[str, Any], is_bot: bool) -> list[str]:
    """Verify every sensitive ID, credential, and SQL reference in a public template is parameterized."""
    errors: list[str] = []
    expected_wf_id = "__MAIN_WORKFLOW_ID__" if is_bot else "__SUBWORKFLOW_ID__"
    if wf.get("id") != expected_wf_id:
        errors.append(f"Template workflow id must be {expected_wf_id!r}, got {wf.get('id')!r}")

    expected_creds = {
        "telegramApi": ("__TELEGRAM_CRED_ID__", "__TELEGRAM_CRED_NAME__"),
        "googleApi": ("__GCP_SA_CRED_ID__", "__GCP_SA_CRED_NAME__"),
        "openAiApi": ("__LLM_CRED_ID__", "__LLM_CRED_NAME__"),
    }

    for node in wf.get("nodes", []):
        name = node.get("name", "<unnamed>")
        params = node.get("parameters", {})
        creds = node.get("credentials") or {}

        if params.get("authentication") == "serviceAccount" and "googleSheetsOAuth2Api" in creds:
            errors.append(f"Node '{name}' retains stale googleSheetsOAuth2Api credential")

        for cred_key, (id_tok, name_tok) in expected_creds.items():
            if cred_key in creds:
                cfg = creds[cred_key] or {}
                if cfg.get("id") != id_tok or cfg.get("name") != name_tok:
                    errors.append(
                        f"Node '{name}' credential '{cred_key}' must use template placeholders {id_tok}/{name_tok}"
                    )

        ntype = node.get("type")
        if ntype == "n8n-nodes-base.telegramTrigger":
            if node.get("webhookId") != "__TELEGRAM_WEBHOOK_UUID__":
                errors.append("Telegram Trigger webhookId must be '__TELEGRAM_WEBHOOK_UUID__'")
            add = params.get("additionalFields", {})
            if add.get("chatIds") != "__OWNER_TELEGRAM_ID__" or add.get("userIds") != "__OWNER_TELEGRAM_ID__":
                errors.append("Telegram Trigger chatIds and userIds must use '__OWNER_TELEGRAM_ID__'")

        if name == "Verify Owner & Private Chat":
            conds = params.get("conditions", {}).get("conditions", [])
            num_vals = [
                c.get("rightValue")
                for c in conds
                if c.get("operator", {}).get("type") == "number"
            ]
            if not num_vals or any(v != "__OWNER_TELEGRAM_ID_NUM__" for v in num_vals):
                errors.append("Verify Owner numeric rightValue must be '__OWNER_TELEGRAM_ID_NUM__'")

        if name == "Ask Confirm Overwrite" and params.get("approverIds") != "__OWNER_TELEGRAM_ID__":
            errors.append("Ask Confirm Overwrite approverIds must be '__OWNER_TELEGRAM_ID__'")

        if name == "Notify Owner on Error" and params.get("chatId") != "__OWNER_TELEGRAM_ID__":
            errors.append("Notify Owner on Error chatId must be '__OWNER_TELEGRAM_ID__'")

        if ntype == "n8n-nodes-base.googleSheets":
            doc = params.get("documentId", {})
            if doc.get("value") != "__GOOGLE_SHEET_ID__" or "cachedResultUrl" in doc:
                errors.append(f"Node '{name}' documentId must be parameterized and free of URL")

        if ntype == "n8n-nodes-base.executeWorkflow":
            wf_cfg = params.get("workflowId", {})
            if wf_cfg.get("value") != "__SUBWORKFLOW_ID__" or "cachedResultUrl" in wf_cfg:
                errors.append(f"Node '{name}' workflowId must be '__SUBWORKFLOW_ID__' without URL")

        if ntype == "n8n-nodes-base.googleBigQuery":
            proj_val = (params.get("projectId") or {}).get("value")
            if proj_val != "__GCP_PROJECT_ID__":
                errors.append(f"Node '{name}' projectId must be '__GCP_PROJECT_ID__'")
            sql = str(params.get("sqlQuery", ""))
            if "jiofiber_" in sql and "__GCP_PROJECT_ID__.__BQ_DATASET__" not in sql:
                errors.append(f"Node '{name}' sqlQuery must parameterize <project>.<dataset>")

        if name == "Transform & Build SQL":
            js_code = str(params.get("jsCode", ""))
            if "`__GCP_PROJECT_ID__.__BQ_DATASET__.jiofiber_bills`" not in js_code:
                errors.append("Transform & Build SQL must parameterize BigQuery project/dataset placeholders")

    if is_bot:
        raw_desc = json.dumps(wf.get("nodeGroups", []))
        if re.search(r"sender ID \d{5,}", raw_desc):
            errors.append("nodeGroups description contains hardcoded numeric sender ID")

    return errors


def validate_workflow_invariants(
    wf: dict[str, Any],
    *,
    require_templated: bool = False,
    forbidden_literals: list[str] | None = None,
) -> list[str]:
    """Return a list of security, retention, or reliability violations (empty = valid)."""
    errors: list[str] = []
    raw_text = json.dumps(wf)

    for label, pattern in _GENERIC_SECRET_PATTERNS:
        match = pattern.search(raw_text)
        if match:
            errors.append(f"Found {label} matching {match.group(0)!r}")

    email_match = _PERSONAL_EMAIL_RE.search(raw_text)
    if email_match:
        errors.append(f"Found email address literal {email_match.group(0)!r}")

    for literal in forbidden_literals or []:
        if literal and literal in raw_text:
            errors.append("Found forbidden deployment-specific literal")

    if wf.get("pinData") != {}:
        errors.append("pinData must be empty {} to prevent bill/PII persistence in templates")

    settings = wf.get("settings") or {}
    if settings.get("saveDataSuccessExecution") != "none":
        errors.append("settings.saveDataSuccessExecution must be 'none' for zero-PDF retention")
    if settings.get("saveDataErrorExecution") != "none":
        errors.append("settings.saveDataErrorExecution must be 'none' for zero-PDF retention")
    if settings.get("saveManualExecutions") is not False:
        errors.append("settings.saveManualExecutions must be false for zero-PDF retention")

    nodes_by_name = {n["name"]: n for n in wf.get("nodes", [])}
    node_types = {n.get("type") for n in wf.get("nodes", [])}

    is_bot = "n8n-nodes-base.telegramTrigger" in node_types
    is_sub = "n8n-nodes-base.executeWorkflowTrigger" in node_types

    if is_bot:
        tg = nodes_by_name.get("Telegram Trigger")
        if not tg or tg.get("parameters", {}).get("additionalFields", {}).get("download") is not False:
            errors.append("Telegram Trigger must keep additionalFields.download = false")

        gate = nodes_by_name.get("Verify Owner & Private Chat")
        if not gate:
            errors.append("Missing 'Verify Owner & Private Chat' gate node")
        else:
            conds = gate.get("parameters", {}).get("conditions", {}).get("conditions", [])
            lefts = " ".join(str(c.get("leftValue", "")) for c in conds)
            if "chat?.type" not in lefts or "is_bot" not in lefts:
                errors.append("Owner gate must enforce private chat and !from.is_bot")

        if "On Bot Error" not in nodes_by_name or "Notify Owner on Error" not in nodes_by_name:
            errors.append("Missing Error Trigger -> Notify Owner on Error alerting chain")

        for must_output in (
            "Upsert BigQuery Bill",
            "Upsert BigQuery Daily Usage",
            "Ensure Bills Tab",
            "Ensure Daily Tab",
        ):
            node = nodes_by_name.get(must_output)
            if not node or node.get("alwaysOutputData") is not True:
                errors.append(f"Node '{must_output}' must set alwaysOutputData: true")

        receipt = nodes_by_name.get("Edit Success Receipt")
        if not receipt or receipt.get("executeOnce") is not True:
            errors.append("Node 'Edit Success Receipt' must set executeOnce: true")

    if is_sub:
        if "n8n-nodes-base.webhook" in node_types or "n8n-nodes-base.telegramTrigger" in node_types:
            errors.append("Sub-workflow must expose zero HTTP webhooks or external triggers")
        if settings.get("callerPolicy") != "workflowsFromSameOwner":
            errors.append("Sub-workflow callerPolicy must be 'workflowsFromSameOwner'")

        parser = nodes_by_name.get("Structured Output Parser")
        if not parser:
            errors.append("Missing 'Structured Output Parser' node")
        else:
            schema_str = parser.get("parameters", {}).get("inputSchema", "")
            try:
                schema = json.loads(schema_str)
                Draft7Validator.check_schema(schema)
            except Exception as exc:
                errors.append(f"Structured Output Parser inputSchema invalid: {exc}")

        val_node = nodes_by_name.get("Validate & Redact")
        if not val_node or "[Aadhaar Redacted]" not in val_node.get("parameters", {}).get(
            "jsCode", ""
        ):
            errors.append("Validate & Redact must mask aadhaar_number")

    if not is_bot and not is_sub:
        errors.append("Workflow has neither Telegram Trigger nor Execute Workflow Trigger")

    if require_templated:
        errors.extend(_check_template_placeholders(wf, is_bot))

    return errors


def render_workflow_template(template_text: str, env: dict[str, str]) -> dict[str, Any]:
    """Substitute local deployment placeholders into an import-ready n8n workflow payload."""
    merged = {**_OPTIONAL_RENDER_DEFAULTS, **env}
    for key, pattern in _REQUIRED_RENDER_KEYS.items():
        val = merged.get(key, "").strip()
        if not pattern.match(val):
            raise ValueError(f"Invalid or missing required render variable: {key}")

    rendered = template_text
    rendered = rendered.replace('"__OWNER_TELEGRAM_ID_NUM__"', str(int(merged["OWNER_TELEGRAM_ID"])))
    replacements = {
        "__OWNER_TELEGRAM_ID__": merged["OWNER_TELEGRAM_ID"].strip(),
        "__TELEGRAM_WEBHOOK_UUID__": merged["TELEGRAM_WEBHOOK_UUID"].strip(),
        "__GCP_PROJECT_ID__": merged["GCP_PROJECT_ID"].strip(),
        "__BQ_DATASET__": merged["BQ_DATASET"].strip(),
        "__GOOGLE_SHEET_ID__": merged["GOOGLE_SHEET_ID"].strip(),
        "__TELEGRAM_CRED_ID__": merged["TELEGRAM_CRED_ID"].strip(),
        "__TELEGRAM_CRED_NAME__": merged["TELEGRAM_CRED_NAME"].strip(),
        "__GCP_SA_CRED_ID__": merged["GCP_SA_CRED_ID"].strip(),
        "__GCP_SA_CRED_NAME__": merged["GCP_SA_CRED_NAME"].strip(),
        "__LLM_CRED_ID__": merged["LLM_CRED_ID"].strip(),
        "__LLM_CRED_NAME__": merged["LLM_CRED_NAME"].strip(),
        "__SUBWORKFLOW_ID__": merged["SUBWORKFLOW_ID"].strip(),
    }
    for token, value in replacements.items():
        rendered = rendered.replace(token, value)

    # Clear template-only placeholder main workflow ID so n8n assigns/matches cleanly on import
    parsed = json.loads(rendered)
    if parsed.get("id") == "__MAIN_WORKFLOW_ID__":
        parsed.pop("id", None)

    for leftover in _TEMPLATE_TOKENS:
        if leftover != "__MAIN_WORKFLOW_ID__" and leftover in json.dumps(parsed):
            raise ValueError(f"Unresolved placeholder remained after render: {leftover}")

    return parsed
