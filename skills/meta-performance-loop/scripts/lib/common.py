"""Shared path constants, errors, and small helpers for the poller."""

from __future__ import annotations

import math
import re
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Iterable, List, Optional, Sequence, Set

SCRIPT_DIR = Path(__file__).resolve().parent.parent
SKILL_DIR = SCRIPT_DIR.parent
REPO_ROOT = SKILL_DIR.parents[1]
DEFAULT_OUTPUT_ROOT = REPO_ROOT / "outputs" / "meta-performance"
DEFAULT_HISTORY_PATH = DEFAULT_OUTPUT_ROOT / "history.jsonl"
DEFAULT_LEDGER_PATH = REPO_ROOT / "outputs" / "ad-agent" / "lineage.jsonl"
DEFAULT_API_VERSION = "v23.0"
GRAPH_ORIGIN = "https://graph.facebook.com"
STATUS_VALUES = ("insufficient-data", "winner", "loser", "watch")
AD_ID_RE = re.compile(r"^\d+$")
API_VERSION_RE = re.compile(r"^v\d+\.\d+$")
ACTION_TYPE_RE = re.compile(r"^[A-Za-z0-9_.:-]+$")
PRESET_RE = re.compile(r"^[a-z0-9_]+$")
INSIGHT_FIELDS = (
    "ad_id",
    "ad_name",
    "campaign_id",
    "campaign_name",
    "adset_id",
    "adset_name",
    "spend",
    "impressions",
    "reach",
    "clicks",
    "ctr",
    "cpm",
    "frequency",
    "actions",
    "action_values",
    "date_start",
    "date_stop",
)


class ContractError(ValueError):
    """Raised when input cannot satisfy the polling and lineage contract."""


class MetaApiError(RuntimeError):
    """Raised for a sanitized Meta API failure."""


def utc_now_iso() -> str:
    """Return a UTC timestamp at second precision."""

    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def safe_float(value: Any) -> float:
    """Convert Meta numeric strings to finite floats."""

    try:
        result = float(value)
    except (TypeError, ValueError):
        return 0.0
    return result if math.isfinite(result) else 0.0


def rounded(value: Optional[float], places: int = 4) -> Optional[float]:
    """Round a metric while preserving unavailable values as null."""

    if value is None:
        return None
    result = round(float(value), places)
    return 0.0 if result == -0.0 else result


def stable_unique(values: Iterable[str]) -> List[str]:
    """Deduplicate strings without changing their first-seen order."""

    seen: Set[str] = set()
    output: List[str] = []
    for value in values:
        if value in seen:
            continue
        seen.add(value)
        output.append(value)
    return output


def display_path(path: Path) -> str:
    """Prefer a repository-relative path in reports."""

    resolved = path.resolve()
    try:
        return resolved.relative_to(REPO_ROOT.resolve()).as_posix()
    except ValueError:
        return str(path)


def normalize_ad_id(value: Any) -> Optional[str]:
    """Validate a real Meta numeric ad ID and omit dry-run placeholders."""

    if value is None:
        return None
    candidate = str(value).strip()
    if not candidate or candidate.casefold() in {"dry_run", "none", "null"}:
        return None
    if not AD_ID_RE.fullmatch(candidate):
        raise ContractError("Meta ad IDs must contain digits only; got {!r}.".format(candidate))
    return candidate


def sanitize_message(message: Any, secrets: Sequence[str] = ()) -> str:
    """Remove known secrets and token-like values from an error string."""

    safe = str(message or "")
    for secret in secrets:
        if secret:
            safe = safe.replace(secret, "[REDACTED]")
    safe = re.sub(
        r"(?i)(access_token|appsecret_proof|authorization|bearer|token)([=:\s]+)[^&\s]+",
        r"\1\2[REDACTED]",
        safe,
    )
    return safe


def parse_iso_date(value: str, flag_name: str) -> str:
    """Validate and normalize an ISO calendar date."""

    try:
        return date.fromisoformat(value).isoformat()
    except ValueError as exc:
        raise ContractError("{} must be YYYY-MM-DD.".format(flag_name)) from exc
