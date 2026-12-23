"""Unit tests for n8n workflow templates, rendering, K8s manifests, and SQL schemas."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import yaml

from datausage.workflows import (
    render_workflow_template,
    sanitize_workflow_payload,
    validate_workflow_invariants,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS_DIR = REPO_ROOT / "workflows"
K8S_MANIFEST = REPO_ROOT / "k8s" / "n8n.yaml"
SQL_DDL = REPO_ROOT / "sql" / "01_create_tables.sql"
SQL_GRAFANA = REPO_ROOT / "sql" / "02_grafana_analytics_queries.sql"

BOT_TEMPLATE = WORKFLOWS_DIR / "jiofiber-smart-telegram-bot.template.json"
SUB_TEMPLATE = WORKFLOWS_DIR / "jiofiber-pdf-to-complete-json.template.json"

SYNTHETIC_ENV = {
    "OWNER_TELEGRAM_ID": "999888777",
    "TELEGRAM_WEBHOOK_UUID": "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee",
    "GCP_PROJECT_ID": "example-analytics-proj",
    "BQ_DATASET": "broadband_prod",
    "GOOGLE_SHEET_ID": "1ExampleSpreadsheetIdForCiValidationOnly987654",
    "SUBWORKFLOW_ID": "subwfCiValidation01",
}


def test_workflow_templates_pass_all_invariants() -> None:
    bot = json.loads(BOT_TEMPLATE.read_text(encoding="utf-8"))
    sub = json.loads(SUB_TEMPLATE.read_text(encoding="utf-8"))

    assert validate_workflow_invariants(bot, require_templated=True) == []
    assert validate_workflow_invariants(sub, require_templated=True) == []
    assert len(bot["nodes"]) == 34
    assert len(sub["nodes"]) == 9

    sub_nodes = {n["name"]: n for n in sub["nodes"]}
    assert sub_nodes["Structure Bill JSON"].get("onError") == "continueRegularOutput"
    llm_opts = sub_nodes["FreeLLMAPI Chat Model"]["parameters"]["options"]
    assert llm_opts["maxTokens"] == 4096
    assert llm_opts["timeout"] == 45000
    parser_schema = sub_nodes["Structured Output Parser"]["parameters"]["inputSchema"]
    assert len(parser_schema) < 4000
    assert "itemised_data_sessions" not in parser_schema


def test_bot_template_render_round_trip() -> None:
    for path, expect_id in ((BOT_TEMPLATE, None), (SUB_TEMPLATE, SYNTHETIC_ENV["SUBWORKFLOW_ID"])):
        rendered = render_workflow_template(path.read_text(encoding="utf-8"), SYNTHETIC_ENV)
        assert rendered.get("id") == expect_id
        assert validate_workflow_invariants(rendered, require_templated=False) == []

    bot_rendered = render_workflow_template(BOT_TEMPLATE.read_text(encoding="utf-8"), SYNTHETIC_ENV)
    nodes = {n["name"]: n for n in bot_rendered["nodes"]}
    gate_conds = nodes["Verify Owner & Private Chat"]["parameters"]["conditions"]["conditions"]
    numeric_targets = [c.get("rightValue") for c in gate_conds if type(c.get("rightValue")) is int]
    assert numeric_targets == [999888777, 999888777]
    assert "`example-analytics-proj.broadband_prod.jiofiber_bills`" in (
        nodes["Transform & Build SQL"]["parameters"]["jsCode"]
    )


def test_invariants_catch_retention_or_security_regressions() -> None:
    bot = json.loads(BOT_TEMPLATE.read_text(encoding="utf-8"))

    broken_retention = copy.deepcopy(bot)
    broken_retention["settings"]["saveDataSuccessExecution"] = "all"
    errs = validate_workflow_invariants(broken_retention)
    assert any("saveDataSuccessExecution" in e for e in errs)

    broken_download = copy.deepcopy(bot)
    for n in broken_download["nodes"]:
        if n["name"] == "Telegram Trigger":
            n["parameters"]["additionalFields"]["download"] = True
    errs = validate_workflow_invariants(broken_download)
    assert any("download = false" in e for e in errs)

    broken_pindata = copy.deepcopy(bot)
    broken_pindata["pinData"] = {"Telegram Trigger": [{"json": {"sample": 1}}]}
    errs = validate_workflow_invariants(broken_pindata)
    assert any("pinData" in e for e in errs)


def test_sanitize_workflow_payload_strips_runtime_fields() -> None:
    sample_sub = {
        "id": "oldWorkflowId123",
        "name": "Sample Extractor",
        "pinData": {"Trigger": [{"json": {"secret": "value"}}]},
        "activeVersion": {"id": "stale"},
        "scopes": ["workflow:read"],
        "settings": {
            "callerPolicy": "workflowsFromSameOwner",
            "saveDataErrorExecution": "none",
            "saveDataSuccessExecution": "none",
            "saveManualExecutions": False,
        },
        "nodes": [
            {
                "name": "Sub-workflow Trigger",
                "type": "n8n-nodes-base.executeWorkflowTrigger",
                "parameters": {"inputSource": "passthrough"},
            },
            {
                "name": "Structured Output Parser",
                "type": "@n8n/n8n-nodes-langchain.outputParserStructured",
                "parameters": {"inputSchema": '{"type":"object"}'},
            },
            {
                "name": "Validate & Redact",
                "type": "n8n-nodes-base.code",
                "parameters": {"jsCode": 'parsed.subscriber_details.aadhaar_number = "[Aadhaar Redacted]";'},
            },
        ],
        "connections": {},
    }
    cleaned = sanitize_workflow_payload(sample_sub, workflow_role="subworkflow")
    assert "activeVersion" not in cleaned
    assert "scopes" not in cleaned
    assert cleaned["pinData"] == {}
    assert cleaned["id"] == "__SUBWORKFLOW_ID__"
    assert validate_workflow_invariants(cleaned, require_templated=False) == []


def test_kubernetes_manifest_zero_retention_and_limits() -> None:
    docs = list(yaml.safe_load_all(K8S_MANIFEST.read_text(encoding="utf-8")))
    assert [d["kind"] for d in docs] == ["PersistentVolumeClaim", "Deployment", "Service", "Ingress"]

    dep = docs[1]
    assert dep["spec"]["strategy"]["type"] == "Recreate"
    container = dep["spec"]["template"]["spec"]["containers"][0]
    assert container["resources"]["limits"]["memory"] == "2048Mi"

    env_map = {e["name"]: e.get("value") for e in container["env"]}
    assert env_map["EXECUTIONS_DATA_SAVE_ON_ERROR"] == "none"
    assert env_map["EXECUTIONS_DATA_SAVE_ON_SUCCESS"] == "none"
    assert env_map["EXECUTIONS_DATA_SAVE_MANUAL_EXECUTIONS"] == "false"
    assert env_map["EXECUTIONS_DATA_HARD_DELETE_BUFFER"] == "0"
    assert env_map["N8N_EVENTBUS_LOGWRITER_LOGFULLPATH"] == "/tmp/n8nEventLog.log"
    assert env_map["NODE_OPTIONS"] == "--max-old-space-size=1280"

    ingress = docs[3]
    assert ingress["spec"]["rules"][0]["host"] == "n8n.example.com"


def test_sql_scripts_define_required_tables_and_placeholders() -> None:
    ddl = SQL_DDL.read_text(encoding="utf-8")
    analytics = SQL_GRAFANA.read_text(encoding="utf-8")

    assert "<PROJECT_ID>.<DATASET>.jiofiber_bills" in ddl
    assert "<PROJECT_ID>.<DATASET>.jiofiber_daily_usage" in ddl
    assert "PARTITION BY usage_date" in ddl
    assert analytics.count("<PROJECT_ID>.<DATASET>.") >= 7
