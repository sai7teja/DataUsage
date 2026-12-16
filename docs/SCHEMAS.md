# Data Schemas & Storage Contracts

Every bill processed by **JioFiberUsage** writes idempotently to two storage targets: **Google BigQuery** (analytical warehouse backing Grafana Cloud and `/latest` queries) and **Google Sheets** (human-readable spreadsheet log).

Subscriber PII fields (subscriber name, home address, mobile number, email, Aadhaar) are intentionally excluded from both schemas.

---

## 1. BigQuery Tables (`sql/01_create_tables.sql`)

### A. `<PROJECT_ID>.<DATASET>.jiofiber_bills` (`31` Columns)

Clustered by `bill_month, statement_number`. Upserted atomically via `MERGE ... ON T.statement_number = S.statement_number`.

| Column | BigQuery Type | Nullable | Description |
| :--- | :--- | :--- | :--- |
| `statement_number` | `STRING` | `NOT NULL` | Unique JioFiber statement identifier (natural key) |
| `statement_date` | `DATE` | Nullable | Statement issue date (`YYYY-MM-DD`) |
| `billing_cycle_date` | `DATE` | Nullable | Billing cycle anchor date |
| `due_date` | `DATE` | Nullable | Payment due date |
| `usage_from` | `DATE` | Nullable | Inclusive start date of metered usage window |
| `usage_to` | `DATE` | Nullable | Inclusive end date of metered usage window |
| `bill_month` | `STRING` | Nullable | Derived label (e.g., `NOV-2026`) anchored to `usage_to` |
| `plan_code` | `STRING` | Nullable | Normalized tariff plan identifier |
| `base_monthly_rental_inr` | `FLOAT64` | Nullable | Pre-tax base plan rental (INR) |
| `connectivity_payable_inr` | `FLOAT64` | Nullable | Connectivity services payable amount (INR) |
| `connectivity_taxable_inr` | `FLOAT64` | Nullable | Connectivity services taxable base (INR) |
| `connectivity_tax_inr` | `FLOAT64` | Nullable | Connectivity services total GST (INR) |
| `platform_payable_inr` | `FLOAT64` | Nullable | Platform/OTT services payable amount (INR) |
| `platform_taxable_inr` | `FLOAT64` | Nullable | Platform/OTT services taxable base (INR) |
| `platform_tax_inr` | `FLOAT64` | Nullable | Platform/OTT services total GST (INR) |
| `combined_month_payable_inr` | `FLOAT64` | Nullable | Current-month combined payable subtotal (INR) |
| `total_amount_payable_inr` | `FLOAT64` | Nullable | Net total payable amount (INR) |
| `payment_received_inr` | `FLOAT64` | Nullable | Prior cycle payment received (INR) |
| `payment_mode` | `STRING` | Nullable | Recorded payment transaction mode |
| `data_volume_gb` | `FLOAT64` | Nullable | Summary table headline data consumption (GB) |
| `daily_sum_gb` | `FLOAT64` | Nullable | Sum of deterministic daily breakdown rows (GB) |
| `fup_threshold_gb` | `FLOAT64` | Nullable | Cycle Fair Usage Policy quota (default `3300` GB) |
| `fup_utilization_pct` | `FLOAT64` | Nullable | `(data_volume_gb / fup_threshold_gb) * 100` |
| `effective_cost_per_gb_inr` | `FLOAT64` | Nullable | `total_amount_payable_inr / data_volume_gb` |
| `avg_daily_gb` | `FLOAT64` | Nullable | `data_volume_gb / daily_days_count` |
| `peak_day_date` | `DATE` | Nullable | Date of highest single-day usage in cycle |
| `peak_day_gb` | `FLOAT64` | Nullable | Highest single-day usage volume (GB) |
| `session_count` | `INT64` | Nullable | Itemised session count in statement |
| `source_filename` | `STRING` | Nullable | Original Telegram PDF filename (audit label only) |
| `math_warning` | `STRING` | Nullable | Concatenated math/usage reconciliation notices (or `NULL`) |
| `ingested_at` | `TIMESTAMP` | Nullable | UTC `CURRENT_TIMESTAMP()` of upsert |

### B. `<PROJECT_ID>.<DATASET>.jiofiber_daily_usage` (`8` Columns)

Partitioned by `usage_date` (`DAY`) and clustered by `statement_number, plan_code`. Upserted atomically via `MERGE ... USING UNNEST([...]) ON T.statement_number = S.statement_number AND T.usage_date = S.usage_date`.

| Column | BigQuery Type | Nullable | Description |
| :--- | :--- | :--- | :--- |
| `statement_number` | `STRING` | `NOT NULL` | Foreign link to `jiofiber_bills.statement_number` |
| `usage_date` | `DATE` | `NOT NULL` | Calendar date (`YYYY-MM-DD`, partition key) |
| `usage_month` | `STRING` | Nullable | `YYYY-MM` calendar month prefix |
| `week_period` | `STRING` | Nullable | Weekly block range (e.g., `21-Oct-2026 to 27-Oct-2026`) |
| `data_gb` | `FLOAT64` | `NOT NULL` | Consumed volume for `usage_date` (GB) |
| `plan_code` | `STRING` | Nullable | Plan code active on this statement |
| `fup_threshold_gb` | `FLOAT64` | Nullable | Monthly FUP cap (`3300` GB) for pacing calculations |
| `ingested_at` | `TIMESTAMP` | Nullable | UTC `CURRENT_TIMESTAMP()` of upsert |

---

## 2. Google Sheets Workbook Tabs

Target tabs are auto-created on demand by `Ensure Bills Tab` and `Ensure Daily Tab` (`onError: continueRegularOutput`, `alwaysOutputData: true`) and synced with `operation: appendOrUpdate` (`cellFormat: USER_ENTERED`, `handlingExtraData: insertInNewColumn`).

### A. Tab `JioFiber_Bills` (`24` Columns, Key: `statement_number`)

`statement_number`, `bill_month`, `statement_date`, `due_date`, `usage_from`, `usage_to`, `plan_code`, `base_monthly_rental_inr`, `connectivity_payable_inr`, `platform_payable_inr`, `total_amount_payable_inr`, `data_volume_gb`, `daily_sum_gb`, `fup_threshold_gb`, `fup_utilization_pct`, `effective_cost_per_gb_inr`, `avg_daily_gb`, `peak_day_date`, `peak_day_gb`, `session_count`, `payment_mode`, `source_filename`, `math_warning`, `ingested_at`

### B. Tab `JioFiber_Daily_Usage` (`9` Columns, Key: `row_key`)

`row_key` (`<statement_number>_<usage_date>`), `statement_number`, `usage_date`, `usage_month`, `week_period`, `data_gb`, `plan_code`, `fup_threshold_gb`, `ingested_at`

> [!NOTE]
> `row_key` prevents cross-row overwrites in Google Sheets when inserting `28–31` daily items per bill and guarantees idempotent re-runs on duplicate overwrite approval.
