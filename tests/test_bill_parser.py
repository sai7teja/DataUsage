"""Unit tests for deterministic JioFiber bill parsing, date normalization, and math checks."""

from __future__ import annotations

from datausage.bill_parser import (
    check_bill_math,
    parse_weekly_tables,
    redact_bill_pii,
    to_iso_date,
)

SAMPLE_PDF_TEXT = """
USAGE DETAILS
Date   21-Oct-2026 22-Oct-2026 23-Oct-2026 24-Oct-2026 25-Oct-2026 26-Oct-2026 27-Oct-2026 Total
Volume 12.50 GB    18.25 GB    21.00 GB    15.75 GB    30.10 GB    14.40 GB    25.00 GB    137.00 GB
Charges 0.00       0.00        0.00        0.00        0.00        0.00        0.00        0.00

Date   28-Oct-2026 29-Oct-2026 30-Oct-2026 Total
Volume 40.50 GB    35.25 GB    22.10 GB    97.85 GB
Charges 0.00       0.00        0.00        0.00
"""


def test_to_iso_date_formats() -> None:
    assert to_iso_date("21-Oct-2026") == "2026-10-21"
    assert to_iso_date("2026-11-20") == "2026-11-20"
    assert to_iso_date("5 Jan 2026") == "2026-01-05"
    assert to_iso_date(None) is None
    assert to_iso_date("not-a-date") is None


def test_parse_weekly_tables_extracts_all_weeks() -> None:
    weeks = parse_weekly_tables(SAMPLE_PDF_TEXT)
    assert len(weeks) == 2

    assert weeks[0]["period"] == "21-Oct-2026 to 27-Oct-2026"
    assert len(weeks[0]["daily_volumes_gb"]) == 7
    assert weeks[0]["week_total_gb"] == 137.0
    assert weeks[0]["charges"] == 0.0

    assert weeks[1]["period"] == "28-Oct-2026 to 30-Oct-2026"
    assert weeks[1]["daily_volumes_gb"]["28-Oct-2026"] == 40.5
    assert weeks[1]["week_total_gb"] == 97.85


def test_check_bill_math_split_and_usage_drift() -> None:
    assert (
        check_bill_math(
            connectivity_payable=470.82,
            platform_payable=236.00,
            combined_payable=706.82,
            summary_data_gb=1000.0,
            daily_sum_gb=990.0,
        )
        == []
    )

    warnings = check_bill_math(
        connectivity_payable=470.82,
        platform_payable=236.00,
        combined_payable=750.00,
        summary_data_gb=1000.0,
        daily_sum_gb=900.0,
    )
    assert len(warnings) == 2

    # Regression: summary=0 with non-zero daily sum must still flag a warning.
    zero_summary_warnings = check_bill_math(
        connectivity_payable=582.92,
        platform_payable=123.90,
        combined_payable=706.82,
        summary_data_gb=0.0,
        daily_sum_gb=632.649,
    )
    assert len(zero_summary_warnings) == 1


def test_parse_weekly_tables_handles_mb_commas_and_single_digit_day() -> None:
    text = (
        "Date   1-Dec-2026 2-Dec-2026 Total\n"
        "Volume 450.5 MB   1,000.250 GB 1,000.701 GB\n"
        "Charges 0.00      0.00         0.00\n"
    )
    weeks = parse_weekly_tables(text)
    assert len(weeks) == 1
    assert weeks[0]["daily_volumes_gb"]["1-Dec-2026"] == 0.451
    assert weeks[0]["daily_volumes_gb"]["2-Dec-2026"] == 1000.25
    assert weeks[0]["week_total_gb"] == 1000.701


def test_redact_bill_pii_masks_aadhaar_and_recovers_plan() -> None:
    payload = {
        "subscriber_details": {"name": "Test User", "aadhaar_number": "XXXX-XXXX-1234"},
        "plan_details": {"plan_code": None, "description": "FIBER-BASE-1M: Unlimited Data"},
    }
    redacted = redact_bill_pii(payload)
    assert redacted["subscriber_details"]["aadhaar_number"] == "[Aadhaar Redacted]"
    assert redacted["plan_details"]["plan_code"] == "FIBER-BASE-1M"
