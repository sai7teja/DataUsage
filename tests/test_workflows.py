"""Unit tests for n8n workflow templates, rendering, K8s manifests, and SQL schemas."""

from __future__ import annotations

import copy
import json
import shutil
import subprocess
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


def test_validate_and_redact_interleaved_pdf_regression() -> None:
    sub = json.loads(SUB_TEMPLATE.read_text(encoding="utf-8"))
    sub_nodes = {n["name"]: n for n in sub["nodes"]}
    js_code = sub_nodes["Validate & Redact"]["parameters"]["jsCode"]

    # Guard key regex fixes against accidental regression regardless of runtime tooling.
    assert "Fib(?:re|er)" in js_code
    assert "mTusBlock" in js_code
    assert "mInterleavedGst" in js_code

    node_bin = shutil.which("node")
    if not node_bin:
        return

    harness = r"""
const assert = require('assert');
const code = process.env.JS_CODE;
const run = (llmJson, rawText) => {
  const fn = new Function('$input', '$', code);
  return fn(
    { first: () => ({ json: llmJson }) },
    (name) => {
      if (name === 'Extract From File (PDF)') {
        return { first: () => ({ json: { text: rawText, numpages: 9 } }) };
      }
      if (name === 'Normalize PDF Binary') {
        return { first: () => ({ binary: { data: { fileName: 'synthetic.pdf' } } }) };
      }
      throw new Error('unexpected node ' + name);
    }
  )[0].json;
};

const interleaved = [
  'Statement No. : 999888777666',
  'Statement Date : 22-Dec-2026',
  'Billing cycle date : 21-Dec-2026',
  'Due Date : 30-Dec-2026',
  '4. Current Month Payable (`) 582.92 123.90 706.82',
  'Total Amount payable (`) 582.92123.90 706.82',
  'Plan Details',
  'PLAN_TEST: Unlimited Data @ 30 Mbps',
  'Payment in the Billing Period',
  '1UPI Payments25-NOV-2026 706.82',
  'Total706.82',
  'Your Jio Fibre Bill From 21-Nov-2026 to 20-Dec-2026',
  '1 Monthly Taxable Plan Charges 494.00',
  '2 Usage Charges',
  'Data 0.000 GB 0.00',
  'Total Usage Summary',
  'Voice STD Voice Local Total Usage 0.00 Charged Amount',
  'ISD / Premium Calling Data VAS 00:00:00 512.345 GB 0 0.00 0.00',
  'Chargeable Usage 00:00:00 00:00:00 0 0.000 GB 00:00:00',
  'Original for Recipient',
  'CGST (9%) SGST (9%) 44.46 44.46',
  'Current Month Charges (7+8+9+10+11+12+13)582.92',
  'Base Monthly Rental',
  'Voice Call (Local/STD) Data ISD (minutes) Complimentary access to Jio Apps. Base Tariff Post Entitlement',
  'INR 599',
  'usage limit exceeds 3300 GB',
  'Date 21-Nov-2026 22-Nov-2026',
  'Volume 200.000 GB 312.345 GB',
  'Charges 0.00 0.00',
  'Data Total 19 524641.280 524641.280',
  'Your Jio Fiber Bill from 21-Nov-2026 to 20-Dec-2026',
  '5. Current Taxable Charges (1+2+3+4) 0.00 105.00 0.00 123.90',
  '123.90Total Charges',
  '9. Current Month Charges payable (5+6+7+8)',
  'SGST(9%)',
  'CGST(9%)9.45',
  '9.45',
  '1 Platform Services 21-Dec-2026 20-Jan-2026105.00Total',
].join('\n');

const res = run({ error: { message: 'OpenAI: Rate limit reached' } }, interleaved);
assert.strictEqual(res.usage_summary.summary_table.data_volume_gb, 512.345);
assert.strictEqual(res.statement_summary.account_payable.connectivity_services.current_month_payable, 582.92);
assert.strictEqual(res.statement_summary.account_payable.platform_services.current_month_payable, 123.9);
assert.strictEqual(res.statement_summary.account_payable.combined_total.total_amount_payable, 706.82);
assert.strictEqual(res.statement_summary.account_payable.combined_total.payment_received, 706.82);
assert.strictEqual(res.charges_and_taxes.connectivity_services.monthly_taxable_plan_charges, 494);
assert.strictEqual(res.charges_and_taxes.connectivity_services.total_taxes, 88.92);
assert.strictEqual(res.charges_and_taxes.platform_services.monthly_taxable_plan_charges, 105);
assert.strictEqual(res.charges_and_taxes.platform_services.total_taxes, 18.9);
assert.strictEqual(res.plan_details.base_monthly_rental_inr, 599);
assert.strictEqual(res.payment_and_bill_history.payment_in_billing_period.transaction_mode, 'UPI Payments');
assert.strictEqual(res.usage_summary.itemised_sessions_total_mb.session_count, 19);
assert.strictEqual(res.usage_summary.weekly_data_breakdown[0].week_total_gb, 512.345);
assert.strictEqual(res.corporate_and_tax_metadata.support_contacts.fup_threshold_gb, 3300);

const redacted = run(
  {
    output: {
      subscriber_details: { aadhaar_number: '1234-5678-9012' },
      statement_summary: { statement_number: '999888777666' },
      usage_summary: { summary_table: { data_volume_gb: 0 } },
    },
  },
  interleaved
);
assert.strictEqual(redacted.subscriber_details.aadhaar_number, '[Aadhaar Redacted]');
assert.strictEqual(redacted.usage_summary.summary_table.data_volume_gb, 512.345);
"""
    proc = subprocess.run(
        [node_bin, "-e", harness],
        env={"JS_CODE": js_code, "PATH": ""},
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Node regression failed: {proc.stderr or proc.stdout}"
