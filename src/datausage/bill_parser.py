"""Python mirror of JioFiber deterministic weekly usage parser and math sanity guards."""

from __future__ import annotations

import re
from typing import Any

_DATE_LINE_RE = re.compile(r"^Date\s+", re.IGNORECASE)
_VOLUME_LINE_RE = re.compile(r"^Volume\s+", re.IGNORECASE)
_CHARGES_LINE_RE = re.compile(r"^Charges", re.IGNORECASE)
_BILL_DATE_RE = re.compile(r"\d{1,2}-[A-Za-z]{3}-\d{4}")
_GB_VOL_RE = re.compile(r"([\d,]+(?:\.\d+)?)\s*(GB|MB)\b", re.IGNORECASE)
_NUM_RE = re.compile(r"[\d,]+\.\d+|[\d,]+")
_MONTHS = {
    "jan": "01",
    "feb": "02",
    "mar": "03",
    "apr": "04",
    "may": "05",
    "jun": "06",
    "jul": "07",
    "aug": "08",
    "sep": "09",
    "oct": "10",
    "nov": "11",
    "dec": "12",
}


def to_iso_date(raw: str | None) -> str | None:
    """Convert DD-MMM-YYYY or YYYY-MM-DD bill date string to ISO YYYY-MM-DD."""
    if not raw:
        return None
    val = str(raw).strip()
    if re.match(r"^\d{4}-\d{2}-\d{2}$", val):
        return val
    match = re.match(r"^(\d{1,2})[-\s]([A-Za-z]{3})[-\s,]\s*(\d{4})$", val)
    if not match:
        return None
    month_num = _MONTHS.get(match.group(2).lower())
    if not month_num:
        return None
    return f"{match.group(3)}-{month_num}-{match.group(1).zfill(2)}"


def parse_weekly_tables(raw_pdf_text: str) -> list[dict[str, Any]]:
    """Deterministically extract weekly Date/Volume blocks from JioFiber PDF text."""
    lines = [line.strip() for line in raw_pdf_text.replace("\r", "").split("\n") if line.strip()]
    weeks: list[dict[str, Any]] = []

    for i in range(len(lines) - 1):
        if _DATE_LINE_RE.match(lines[i]) and _VOLUME_LINE_RE.match(lines[i + 1]):
            dates = _BILL_DATE_RE.findall(lines[i])
            vols = [
                round(float(val.replace(",", "")) / 1000.0, 3)
                if unit.upper() == "MB"
                else float(val.replace(",", ""))
                for val, unit in _GB_VOL_RE.findall(lines[i + 1])
            ]
            if dates and len(vols) >= len(dates):
                daily = {dates[j]: vols[j] for j in range(len(dates))}
                week_total = (
                    vols[len(dates)]
                    if len(vols) > len(dates)
                    else round(sum(vols[: len(dates)]), 3)
                )
                charges = 0.0
                if i + 2 < len(lines) and _CHARGES_LINE_RE.match(lines[i + 2]):
                    nums = _NUM_RE.findall(lines[i + 2])
                    if nums:
                        charges = float(nums[-1].replace(",", ""))
                weeks.append(
                    {
                        "period": f"{dates[0]} to {dates[-1]}",
                        "daily_volumes_gb": daily,
                        "week_total_gb": week_total,
                        "charges": charges,
                    }
                )
    return weeks


def check_bill_math(
    *,
    connectivity_payable: float,
    platform_payable: float,
    combined_payable: float,
    summary_data_gb: float,
    daily_sum_gb: float,
) -> list[str]:
    """Replicate the n8n math sanity guards (payable split & cycle-boundary drift)."""
    warnings: list[str] = []
    if abs((connectivity_payable + platform_payable) - combined_payable) > 1.0:
        warnings.append(
            f"Payable mismatch: {connectivity_payable:.2f} + {platform_payable:.2f} "
            f"!= {combined_payable:.2f}"
        )

    tol_gb = max(10.0, summary_data_gb * 0.03)
    if (summary_data_gb > 0 or daily_sum_gb > 0) and abs(daily_sum_gb - summary_data_gb) > tol_gb:
        warnings.append(
            f"Daily sum ({daily_sum_gb:.2f} GB) vs summary ({summary_data_gb:.2f} GB) "
            f"exceeds {tol_gb:.2f} GB tolerance"
        )
    return warnings


def redact_bill_pii(parsed_bill: dict[str, Any]) -> dict[str, Any]:
    """Mask subscriber Aadhaar and recover missing plan_code from description."""
    subscriber = parsed_bill.get("subscriber_details")
    if isinstance(subscriber, dict) and subscriber.get("aadhaar_number"):
        subscriber["aadhaar_number"] = "[Aadhaar Redacted]"

    plan = parsed_bill.get("plan_details")
    if isinstance(plan, dict) and not plan.get("plan_code") and plan.get("description"):
        match = re.match(r"^([^:]{3,60}):", str(plan["description"]))
        if match:
            plan["plan_code"] = match.group(1).strip()

    return parsed_bill
