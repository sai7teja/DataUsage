-- ============================================================================
-- Grafana Cloud BigQuery Analytics Queries for JioFiberUsage
-- Replace <PROJECT_ID>.<DATASET> with your GCP project ID and BigQuery dataset.
-- Use Grafana's `$__timeFilter(usage_date)` macro on time-series panels.
-- ============================================================================

-- 1. Executive KPIs: Latest Billing Cycle Snapshot
SELECT
  statement_number,
  bill_month,
  usage_from,
  usage_to,
  plan_code,
  data_volume_gb,
  fup_threshold_gb,
  fup_utilization_pct,
  total_amount_payable_inr,
  effective_cost_per_gb_inr,
  avg_daily_gb,
  peak_day_date,
  peak_day_gb,
  session_count,
  COALESCE(math_warning, 'OK') AS math_status
FROM `<PROJECT_ID>.<DATASET>.jiofiber_bills`
ORDER BY usage_to DESC
LIMIT 1;

-- 2. Monthly Consumption, Cost per GB & Connectivity vs Platform Split
SELECT
  usage_to AS time,
  bill_month,
  statement_number,
  plan_code,
  data_volume_gb,
  daily_sum_gb,
  fup_threshold_gb,
  fup_utilization_pct,
  connectivity_payable_inr,
  platform_payable_inr,
  connectivity_tax_inr + platform_tax_inr AS total_gst_inr,
  total_amount_payable_inr,
  effective_cost_per_gb_inr,
  avg_daily_gb
FROM `<PROJECT_ID>.<DATASET>.jiofiber_bills`
ORDER BY usage_to ASC;

-- 3. Daily Data Usage Time Series + 7-Day Rolling Average (Grafana Time Series)
SELECT
  TIMESTAMP(usage_date) AS time,
  data_gb,
  ROUND(
    AVG(data_gb) OVER (
      ORDER BY usage_date
      ROWS BETWEEN 6 PRECEDING AND CURRENT ROW
    ),
    2
  ) AS rolling_7d_avg_gb,
  ROUND(fup_threshold_gb / 30.0, 2) AS daily_fup_budget_gb,
  plan_code,
  statement_number
FROM `<PROJECT_ID>.<DATASET>.jiofiber_daily_usage`
ORDER BY usage_date ASC;

-- 4. Current/Historical Cycle FUP Pacing vs Linear Burn Target
WITH cycle_bounds AS (
  SELECT
    d.statement_number,
    d.usage_date,
    d.data_gb,
    d.fup_threshold_gb,
    MIN(d.usage_date) OVER (PARTITION BY d.statement_number) AS cycle_start,
    MAX(d.usage_date) OVER (PARTITION BY d.statement_number) AS cycle_end,
    SUM(d.data_gb) OVER (
      PARTITION BY d.statement_number
      ORDER BY d.usage_date ASC
    ) AS cumulative_cycle_gb
  FROM `<PROJECT_ID>.<DATASET>.jiofiber_daily_usage` AS d
)
SELECT
  TIMESTAMP(usage_date) AS time,
  statement_number,
  cumulative_cycle_gb,
  ROUND(
    fup_threshold_gb * SAFE_DIVIDE(
      DATE_DIFF(usage_date, cycle_start, DAY) + 1,
      GREATEST(DATE_DIFF(cycle_end, cycle_start, DAY) + 1, 1)
    ),
    2
  ) AS linear_fup_pace_gb,
  ROUND(SAFE_DIVIDE(cumulative_cycle_gb, fup_threshold_gb) * 100.0, 2) AS cycle_fup_pct
FROM cycle_bounds
ORDER BY usage_date ASC;

-- 5. Calendar Month Totals & Daily Statistics
SELECT
  usage_month,
  COUNT(DISTINCT usage_date) AS active_days,
  ROUND(SUM(data_gb), 2) AS total_gb,
  ROUND(AVG(data_gb), 2) AS avg_daily_gb,
  ROUND(MAX(data_gb), 2) AS max_daily_gb,
  ROUND(MIN(data_gb), 2) AS min_daily_gb
FROM `<PROJECT_ID>.<DATASET>.jiofiber_daily_usage`
GROUP BY usage_month
ORDER BY usage_month ASC;

-- 6. Day-of-Week Usage Pattern (Weekday vs Weekend Intensity)
SELECT
  EXTRACT(DAYOFWEEK FROM usage_date) AS dow_num,
  FORMAT_DATE('%A', usage_date) AS day_of_week,
  CASE
    WHEN EXTRACT(DAYOFWEEK FROM usage_date) IN (1, 7) THEN 'Weekend'
    ELSE 'Weekday'
  END AS day_type,
  COUNT(1) AS sample_days,
  ROUND(AVG(data_gb), 2) AS avg_gb,
  ROUND(MAX(data_gb), 2) AS peak_gb
FROM `<PROJECT_ID>.<DATASET>.jiofiber_daily_usage`
GROUP BY dow_num, day_of_week, day_type
ORDER BY dow_num ASC;

-- 7. Top 10 Highest Bandwidth Days Across All Ingested Statements
SELECT
  usage_date,
  data_gb,
  statement_number,
  usage_month,
  plan_code
FROM `<PROJECT_ID>.<DATASET>.jiofiber_daily_usage`
ORDER BY data_gb DESC
LIMIT 10;
