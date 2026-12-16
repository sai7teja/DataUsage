-- ============================================================================
-- JioFiberUsage BigQuery DDL (Idempotent Schema Bootstrap)
-- Replace <PROJECT_ID>.<DATASET> with your GCP project ID and BigQuery dataset
-- before executing in BigQuery Studio or `bq query --use_legacy_sql=false`.
-- ============================================================================

CREATE SCHEMA IF NOT EXISTS `<PROJECT_ID>.<DATASET>`
OPTIONS (
  location = 'US',
  description = 'Telemetry and billing analytics dataset for JioFiberUsage'
);

-- ----------------------------------------------------------------------------
-- Table 1: Monthly Statement Summary & Financials (1 row per statement_number)
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `<PROJECT_ID>.<DATASET>.jiofiber_bills` (
  statement_number           STRING NOT NULL OPTIONS (description = 'Unique JioFiber bill statement identifier (natural primary key for MERGE upserts)'),
  statement_date             DATE            OPTIONS (description = 'Statement issue date'),
  billing_cycle_date         DATE            OPTIONS (description = 'Monthly billing cycle anchor date'),
  due_date                   DATE            OPTIONS (description = 'Payment due date'),
  usage_from                 DATE            OPTIONS (description = 'Billing usage window start date (inclusive)'),
  usage_to                   DATE            OPTIONS (description = 'Billing usage window end date (inclusive)'),
  bill_month                 STRING          OPTIONS (description = 'Normalized YYYY-MMM / MMM-YYYY bill label derived from cycle end'),
  plan_code                  STRING          OPTIONS (description = 'Normalized subscriber tariff/plan code'),
  base_monthly_rental_inr    FLOAT64         OPTIONS (description = 'Base monthly plan rental before GST (INR)'),
  connectivity_payable_inr   FLOAT64         OPTIONS (description = 'Connectivity services payable subtotal (INR)'),
  connectivity_taxable_inr   FLOAT64         OPTIONS (description = 'Connectivity services taxable base (INR)'),
  connectivity_tax_inr       FLOAT64         OPTIONS (description = 'Connectivity services GST total (INR)'),
  platform_payable_inr       FLOAT64         OPTIONS (description = 'Platform/OTT services payable subtotal (INR)'),
  platform_taxable_inr       FLOAT64         OPTIONS (description = 'Platform/OTT services taxable base (INR)'),
  platform_tax_inr           FLOAT64         OPTIONS (description = 'Platform/OTT services GST total (INR)'),
  combined_month_payable_inr FLOAT64         OPTIONS (description = 'Combined current-month charges payable (INR)'),
  total_amount_payable_inr   FLOAT64         OPTIONS (description = 'Final net payable bill amount after adjustments (INR)'),
  payment_received_inr       FLOAT64         OPTIONS (description = 'Recorded previous payment received (INR)'),
  payment_mode               STRING          OPTIONS (description = 'Payment transaction channel/mode'),
  data_volume_gb             FLOAT64         OPTIONS (description = 'Headline monthly data consumed reported on summary table (GB)'),
  daily_sum_gb               FLOAT64         OPTIONS (description = 'Sum of deterministic daily usage table rows across all weeks (GB)'),
  fup_threshold_gb           FLOAT64         OPTIONS (description = 'Monthly FUP quota cap (typically 3300 GB)'),
  fup_utilization_pct        FLOAT64         OPTIONS (description = 'Percentage of monthly FUP cap consumed'),
  effective_cost_per_gb_inr  FLOAT64         OPTIONS (description = 'Total payable divided by headline monthly GB consumed (INR/GB)'),
  avg_daily_gb               FLOAT64         OPTIONS (description = 'Average daily data consumption across billed days (GB/day)'),
  peak_day_date              DATE            OPTIONS (description = 'Date of highest single-day data consumption in cycle'),
  peak_day_gb                FLOAT64         OPTIONS (description = 'Single-day maximum data usage in cycle (GB)'),
  session_count              INT64           OPTIONS (description = 'Total itemised data sessions logged in statement'),
  source_filename            STRING          OPTIONS (description = 'Original Telegram document filename (no PDF binary retained)'),
  math_warning               STRING          OPTIONS (description = 'Invoice math or cycle-sum drift warning flagged prior to HITL approval'),
  ingested_at                TIMESTAMP       OPTIONS (description = 'UTC timestamp when n8n MERGE statement completed')
)
CLUSTER BY bill_month, statement_number
OPTIONS (
  description = 'Monthly JioFiber statement summary, cost split, FUP utilization, and reconciliation warnings'
);

-- ----------------------------------------------------------------------------
-- Table 2: Daily Granular Usage Breakdown (1 row per statement_number + day)
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `<PROJECT_ID>.<DATASET>.jiofiber_daily_usage` (
  statement_number           STRING NOT NULL OPTIONS (description = 'Foreign reference to jiofiber_bills.statement_number'),
  usage_date                 DATE NOT NULL   OPTIONS (description = 'Calendar date of measured bandwidth usage'),
  usage_month                STRING          OPTIONS (description = 'YYYY-MM calendar month key for time-bucketed aggregations'),
  week_period                STRING          OPTIONS (description = 'Weekly breakdown label from source PDF table'),
  data_gb                    FLOAT64 NOT NULL OPTIONS (description = 'Daily data consumed in gigabytes (GB)'),
  plan_code                  STRING          OPTIONS (description = 'Normalized plan code active during this date'),
  fup_threshold_gb           FLOAT64         OPTIONS (description = 'Cycle FUP threshold for daily pacing visualizations (GB)'),
  ingested_at                TIMESTAMP       OPTIONS (description = 'UTC timestamp when n8n MERGE statement completed')
)
PARTITION BY usage_date
CLUSTER BY statement_number, plan_code
OPTIONS (
  description = 'Daily JioFiber data volume breakdown partitioned by usage_date for Grafana time-series queries'
);
