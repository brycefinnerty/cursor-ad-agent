"""Meta Marketing API HTTP helpers: env/account + Graph transport facade.

The canonical retry/redact/pagination transport lives in
``scripts/lib/meta_graph.py``. This module adds Marketing API account helpers
and re-exports the shared transport for skill-local callers.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Sequence

_REPO_LIB = Path(__file__).resolve().parents[5] / "scripts" / "lib"
if str(_REPO_LIB) not in sys.path:
    # Append so this skill-local ``lib/`` package stays preferred on sys.path.
    sys.path.append(str(_REPO_LIB))

import meta_graph  # noqa: E402

# Re-export the canonical transport module for sibling helpers/tests.
graph = meta_graph

DEFAULT_API_VERSION = meta_graph.DEFAULT_API_VERSION
API_VERSION = os.getenv("META_API_VERSION", DEFAULT_API_VERSION)
BASE_URL = f"https://graph.facebook.com/{API_VERSION}"
DEFAULT_MAX_ATTEMPTS = meta_graph.DEFAULT_MAX_ATTEMPTS
MAX_ALLOWED_ATTEMPTS = meta_graph.MAX_ALLOWED_ATTEMPTS
RETRYABLE_HTTP_STATUSES = meta_graph.RETRYABLE_HTTP_STATUSES
RETRYABLE_GRAPH_CODES = meta_graph.RETRYABLE_GRAPH_CODES
SAFE_ERROR_KEYS = meta_graph.SAFE_ERROR_KEYS
MetaGraphError = meta_graph.MetaGraphError
JSON_FORM_FIELDS = {
    "attribution_spec",
    "creative",
    "genders",
    "pacing_type",
    "promoted_object",
    "special_ad_categories",
    "special_ad_category_country",
    "targeting",
    "tracking_specs",
}


def get_base_url() -> str:
    """Return a Graph base URL using the currently loaded environment."""

    return meta_graph.graph_base_url()


def get_access_token() -> str:
    token = os.getenv("META_ACCESS_TOKEN")
    if not token:
        raise RuntimeError("META_ACCESS_TOKEN not set; see check-meta-env.sh")
    return token


def normalize_ad_account_id(ad_account: str) -> str:
    account = str(ad_account).strip()
    if not account:
        raise ValueError("Ad account ID cannot be empty")
    return account if account.startswith("act_") else f"act_{account}"


def get_ad_account_id(ad_account: Optional[str] = None) -> str:
    account = ad_account or os.getenv("META_AD_ACCOUNT_ID")
    if not account:
        raise RuntimeError(
            "META_AD_ACCOUNT_ID not set and no per-call ad_account was provided"
        )
    return normalize_ad_account_id(account)


def resolve_output_dir(run_slug: str) -> Path:
    """Resolve a gitignored per-run output directory."""

    base = os.getenv("OUTPUT_BASE")
    root = Path(base) if base else Path("outputs/meta-ads")
    run_dir = root / run_slug
    run_dir.mkdir(parents=True, exist_ok=True)
    return run_dir


def _bounded_attempts(max_attempts: int) -> int:
    return meta_graph.bounded_attempts(max_attempts)


def _redact(value: Any) -> Any:
    return meta_graph.redact(value)


def _safe_error(error: Any) -> Dict[str, Any]:
    return meta_graph.safe_error(error)


def _print_api_error(action: str, error: Any) -> None:
    meta_graph.print_api_error(action, error)


def _rewind_files(files: Optional[Mapping[str, Any]]) -> None:
    meta_graph.rewind_files(files)


def _retry_delay(response: Any, attempt: int) -> float:
    return meta_graph.retry_delay(response, attempt)


def _is_retryable(status_code: int, error: Any) -> bool:
    return meta_graph.is_retryable(status_code, error)


def _request_json(
    method: str,
    url: str,
    *,
    data: Optional[Mapping[str, Any]] = None,
    params: Optional[Mapping[str, Any]] = None,
    files: Optional[Mapping[str, Any]] = None,
    headers: Optional[Mapping[str, str]] = None,
    timeout: int = 60,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
    action: str = "calling Meta",
    secret_values: Optional[Sequence[str]] = None,
) -> Optional[Dict[str, Any]]:
    """Make one bounded-retry Graph request without logging request data."""

    return meta_graph.request_json(
        method,
        url,
        data=data,
        params=params,
        files=files,
        headers=headers,
        timeout=timeout,
        max_attempts=max_attempts,
        action=action,
        raise_on_error=False,
        secret_values=secret_values,
    )


def request_json(
    method: str,
    url: str,
    *,
    data: Optional[Mapping[str, Any]] = None,
    params: Optional[Mapping[str, Any]] = None,
    files: Optional[Mapping[str, Any]] = None,
    headers: Optional[Mapping[str, str]] = None,
    timeout: int = 60,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
    action: str = "calling Meta",
    secret_values: Optional[Sequence[str]] = None,
) -> Optional[Dict[str, Any]]:
    """Public alias for the Marketing API soft-fail Graph request helper."""

    return _request_json(
        method,
        url,
        data=data,
        params=params,
        files=files,
        headers=headers,
        timeout=timeout,
        max_attempts=max_attempts,
        action=action,
        secret_values=secret_values,
    )


def _encode_form_payload(payload: Mapping[str, Any]) -> Dict[str, Any]:
    encoded: Dict[str, Any] = {}
    for key, value in payload.items():
        if key in JSON_FORM_FIELDS and not isinstance(value, str):
            encoded[key] = json.dumps(value, separators=(",", ":"))
        elif isinstance(value, bool):
            encoded[key] = json.dumps(value)
        else:
            encoded[key] = value
    return encoded


def encode_form_payload(payload: Mapping[str, Any]) -> Dict[str, Any]:
    return _encode_form_payload(payload)
