# Grafana Cloud Analytics & Dashboard Guide

All analytical queries backing Grafana Cloud panels live in [`sql/02_grafana_analytics_queries.sql`](../sql/02_grafana_analytics_queries.sql).

---

## 1. Connecting BigQuery to Grafana Cloud

1. **Create a Read-Only Viewer Service Account (Recommended):** Rather than reusing the n8n writer key inside Grafana, provision a dedicated GCP Service Account granted only:
   - `roles/bigquery.dataViewer` (scoped to `<PROJECT_ID>.<DATASET>`)
   - `roles/bigquery.jobUser` (on `<PROJECT_ID>`)
2. In Grafana Cloud, go to **Connections -> Add new connection -> Google BigQuery**, upload the viewer Service Account JSON key, set **Default Project** to `<PROJECT_ID>` and **Processing Location** to `US` (matching [`sql/01_create_tables.sql`](../sql/01_create_tables.sql)), then click **Save & test**.

---

## 2. Recommended Dashboard Layout

Replace `<PROJECT_ID>.<DATASET>` in [`sql/02_grafana_analytics_queries.sql`](../sql/02_grafana_analytics_queries.sql) with your deployment target and map each panel as follows:

| Panel | Type | Source Query # | Highlights |
| :--- | :--- | :--- | :--- |
| **Latest Billing Cycle KPIs** | Stat / Multi-Stat Row | Query 1 (`jiofiber_bills`) | Consumed GB, FUP % utilization (`3300 GB` base), total payable (INR), cost per GB (INR/GB), average daily GB, peak day |
| **Monthly Spend vs Consumption** | Time Series (Dual Y-Axis) | Query 2 (`jiofiber_bills`) | Compares `data_volume_gb` & `daily_sum_gb` bars against `effective_cost_per_gb_inr` & `total_amount_payable_inr` lines |
| **Connectivity vs Platform & GST Split** | Stacked Bar Chart | Query 2 (`jiofiber_bills`) | Tracks `connectivity_payable_inr`, `platform_payable_inr`, and `total_gst_inr` over billing months |
| **Daily Usage + 7-Day Rolling Avg** | Time Series | Query 3 (`jiofiber_daily_usage`) | Plots raw daily GB with smoothed `rolling_7d_avg_gb` trend line and constant `110 GB/day` linear FUP reference (`3300 / 30`) |
| **FUP Pacing Burn Curve** | Time Series | Query 4 (`jiofiber_daily_usage`) | Cumulative cycle GB (`cumulative_cycle_gb`) overlaid against `linear_fup_pace_gb` to detect early FUP burn |
| **Calendar Month Rollup** | Bar Gauge / Table | Query 5 (`jiofiber_daily_usage`) | Aggregates true calendar months (`usage_month`) independently of 21st–20th billing boundaries |
| **Weekday vs Weekend Intensity** | Bar Chart | Query 6 (`jiofiber_daily_usage`) | Compares average vs peak GB by day of week (`Sunday` through `Saturday`) |
| **Top 10 Peak Bandwidth Days** | Table | Query 7 (`jiofiber_daily_usage`) | Surfaces outlier download days with associated statement & active plan code |

> [!TIP]
> For Grafana time-range filtering across large multi-year histories, append `WHERE $__timeFilter(usage_date)` inside the `jiofiber_daily_usage` queries so Grafana prunes BigQuery daily partitions automatically and minimizes bytes scanned.
