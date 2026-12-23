"""Repository-wide security & secret hygiene checks."""

from __future__ import annotations

import json
import re
from pathlib import Path

from datausage.workflows import validate_workflow_invariants

REPO_ROOT = Path(__file__).resolve().parents[1]

_FORBIDDEN_FILE_PATTERNS = ("*.pdf", "*.pem", "*.key", "*.p12", ".env", "*.rendered.json")

_TEXT_SECRET_CHECKS: list[tuple[str, re.Pattern[str]]] = [
    ("Telegram Bot API token", re.compile(r"\b\d{8,12}:AA[A-Za-z0-9_-]{30,}\b")),
    ("FreeLLMAPI key", re.compile(r"freellmapi-[A-Za-z0-9_-]{12,}", re.IGNORECASE)),
    ("OpenAI key", re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b")),
    ("Google API key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("ntfy token", re.compile(r"\btk_[A-Za-z0-9]{20,}\b")),
    ("Private key PEM block", re.compile(r"-----BEGIN (?:[A-Z ]+ )?PRIVATE KEY-----")),
    (
        "GCP Service Account email",
        re.compile(r"\b[a-z0-9-]+@[a-z0-9-]+\.iam\.gserviceaccount\.com\b", re.IGNORECASE),
    ),
    (
        "Google Spreadsheet literal ID URL",
        re.compile(r"docs\.google\.com/spreadsheets/d/(?!your-)[A-Za-z0-9_-]{20,}"),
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


def test_no_sensitive_artifacts_exist_in_working_tree() -> None:
    for pattern in _FORBIDDEN_FILE_PATTERNS:
        matches = [
            p
            for p in REPO_ROOT.rglob(pattern)
            if ".git" not in p.parts and ".venv" not in p.parts
        ]
        assert matches == [], f"Forbidden sensitive file present: {matches}"


_ALLOWED_SHEET_URLS = {
    "README.md": {
        "docs.google.com/spreadsheets/d/1kne66ypBsVpllk6EjPAedB6wbqdpKk2xUS9VA6gKmJU",
    }
}


def test_repo_contains_no_tokens_keys_or_live_ips() -> None:
    # Skip self test file and .gitleaks.toml regex declarations
    skip_files = {Path(__file__).resolve(), (REPO_ROOT / ".gitleaks.toml").resolve()}
    skip_dirs = {".git", ".venv", "__pycache__", ".pytest_cache", ".ruff_cache", "dist"}

    for path in REPO_ROOT.rglob("*"):
        if not path.is_file() or path.resolve() in skip_files:
            continue
        if any(part in skip_dirs or part.endswith(".egg-info") for part in path.parts):
            continue
        if path.suffix in {".png", ".jpg", ".ico"}:
            continue

        rel = path.relative_to(REPO_ROOT).as_posix()
        allowed_sheets = _ALLOWED_SHEET_URLS.get(rel, set())
        content = path.read_text(encoding="utf-8", errors="ignore")
        for label, regex in _TEXT_SECRET_CHECKS:
            for match in regex.finditer(content):
                if label == "Google Spreadsheet literal ID URL" and match.group(0) in allowed_sheets:
                    continue
                raise AssertionError(
                    f"{label} leaked in {rel}: {match.group(0)!r}"
                )


def test_all_published_templates_remain_parameterized() -> None:
    for tpl_path in sorted((REPO_ROOT / "workflows").glob("*.template.json")):
        payload = json.loads(tpl_path.read_text(encoding="utf-8"))
        assert validate_workflow_invariants(payload, require_templated=True) == []
