#!/usr/bin/env python3
"""Canonical Meta Graph HTTP transport (retry, redact, pagination safety).

Import for GET Insights / Ad Library / Marketing API callers::

    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path("scripts/lib").resolve()))  # or REPO_ROOT / "scripts" / "lib"
    import meta_graph

    payload = meta_graph.request_json(
        "GET",
        f"{meta_graph.graph_base_url()}/{object_id}/insights",
        params={"fields": "spend,actions", "date_preset": "last_7d"},
        headers=meta_graph.bearer_headers(token),
        raise_on_error=True,
        secret_values=[token],
        action="fetching insights",
    )

Or paginate a cursor edge::

    rows = meta_graph.paginate_edge(
        f"{meta_graph.graph_base_url()}/{act_id}/insights",
        params={"fields": "ad_id,spend", "limit": 50},
        headers=meta_graph.bearer_headers(token),
        raise_on_error=True,
        secret_values=[token],
    )

This module never logs credentials. Prefer Bearer headers over putting tokens in
query strings when the caller controls auth.

For the performance-loop Insights client, prefer::

    # Append REPO_ROOT / "scripts" / "lib" (see scripts/_bootstrap.py / deploy-ad.py)
    import meta_graph

    payload = meta_graph.get_json(
        f"{act_id}/insights",
        params={"fields": "ad_id,spend,actions", "date_preset": "last_7d", "level": "ad"},
        headers=meta_graph.bearer_headers(token),
        secret_values=[token],
        action="fetching insights",
    )
"""

from __future__ import annotations

import json
import os
import time
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence
from urllib.parse import urlparse

import requests

DEFAULT_API_VERSION = "v23.0"
DEFAULT_MAX_ATTEMPTS = 4
MAX_ALLOWED_ATTEMPTS = 6
RETRYABLE_HTTP_STATUSES = {429, 500, 502, 503, 504}
RETRYABLE_GRAPH_CODES = {1, 2, 4, 17, 32, 613}
SAFE_ERROR_KEYS = (
    "message",
    "type",
    "code",
    "error_subcode",
    "error_user_title",
    "error_user_msg",
    "is_transient",
    "fbtrace_id",
)
GRAPH_HOST = "graph.facebook.com"


class MetaGraphError(RuntimeError):
    """Credential-safe Meta Graph API error."""


def graph_base_url(api_version: Optional[str] = None) -> str:
    """Return ``https://graph.facebook.com/{version}``."""

    version = (api_version or os.getenv("META_API_VERSION") or DEFAULT_API_VERSION).strip()
    if not version:
        version = DEFAULT_API_VERSION
    return f"https://{GRAPH_HOST}/{version}"


def bearer_headers(
    token: str,
    *,
    user_agent: str = "cursor-ad-agent-meta-graph/1",
    extra: Optional[Mapping[str, str]] = None,
) -> Dict[str, str]:
    """Build Authorization Bearer headers without putting the token in the URL."""

    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
        "User-Agent": user_agent,
    }
    if extra:
        headers.update({str(key): str(value) for key, value in extra.items()})
    return headers


def bounded_attempts(max_attempts: int) -> int:
    return max(1, min(int(max_attempts), MAX_ALLOWED_ATTEMPTS))


def _secret_list(secret_values: Optional[Sequence[str]]) -> List[str]:
    secrets: List[str] = []
    env_token = os.getenv("META_ACCESS_TOKEN")
    if env_token:
        secrets.append(env_token)
    if secret_values:
        for value in secret_values:
            if value and value not in secrets:
                secrets.append(str(value))
    return secrets


def redact(value: Any, secret_values: Optional[Sequence[str]] = None) -> Any:
    """Remove known access tokens from printable values."""

    secrets = _secret_list(secret_values)
    if isinstance(value, str):
        redacted = value
        for secret in secrets:
            if secret:
                redacted = redacted.replace(secret, "[REDACTED]")
        return redacted
    if isinstance(value, Mapping):
        return {key: redact(item, secrets) for key, item in value.items()}
    if isinstance(value, list):
        return [redact(item, secrets) for item in value]
    return value


def safe_error(
    error: Any,
    secret_values: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """Return a credential-safe subset of a Graph error object."""

    if not isinstance(error, Mapping):
        return {"message": redact(str(error), secret_values)}
    return {
        key: redact(error[key], secret_values)
        for key in SAFE_ERROR_KEYS
        if key in error
    }


def print_api_error(
    action: str,
    error: Any,
    *,
    secret_values: Optional[Sequence[str]] = None,
    log: Callable[..., None] = print,
) -> None:
    safe = safe_error(error, secret_values)
    log(f"  ERROR {action}: {json.dumps(safe, sort_keys=True)}")


def rewind_files(files: Optional[Mapping[str, Any]]) -> None:
    if not files:
        return
    for value in files.values():
        candidate = value[1] if isinstance(value, tuple) and len(value) > 1 else value
        if hasattr(candidate, "seek"):
            candidate.seek(0)


def retry_delay(response: Any, attempt: int) -> float:
    headers = getattr(response, "headers", {}) or {}
    retry_after = headers.get("Retry-After")
    if retry_after:
        try:
            return min(60.0, max(0.0, float(retry_after)))
        except (TypeError, ValueError):
            pass
    return float(min(60, 2 * (2 ** (attempt - 1))))


def is_retryable(status_code: int, error: Any) -> bool:
    if status_code in RETRYABLE_HTTP_STATUSES:
        return True
    if not isinstance(error, Mapping):
        return False
    return bool(error.get("is_transient")) or error.get("code") in RETRYABLE_GRAPH_CODES


def validate_graph_next_url(value: Any) -> Optional[str]:
    """Accept only https://graph.facebook.com pagination URLs."""

    if not value:
        return None
    if not isinstance(value, str):
        raise MetaGraphError("Meta pagination URL had an unexpected type.")
    parsed = urlparse(value)
    if parsed.scheme != "https" or parsed.netloc != GRAPH_HOST:
        raise MetaGraphError("Meta pagination URL used an unexpected origin.")
    return value


def request_json(
    method: str,
    url: str,
    *,
    data: Optional[Mapping[str, Any]] = None,
    params: Optional[Mapping[str, Any]] = None,
    files: Optional[Mapping[str, Any]] = None,
    headers: Optional[Mapping[str, str]] = None,
    timeout: float = 60,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
    action: str = "calling Meta",
    raise_on_error: bool = False,
    secret_values: Optional[Sequence[str]] = None,
    session: Optional[requests.Session] = None,
    sleeper: Optional[Callable[[float], None]] = None,
    log: Callable[..., None] = print,
) -> Optional[Dict[str, Any]]:
    """Make one bounded-retry Graph request without logging request credentials.

    When ``raise_on_error`` is False (default), failures print a redacted error
    and return ``None`` (Marketing API helper style). When True, failures raise
    :class:`MetaGraphError` (Insights / Ad Library style).
    """

    attempts = bounded_attempts(max_attempts)
    requester = session.request if session is not None else requests.request
    sleep_fn = sleeper or time.sleep
    last_error_payload: Any = {"message": "Meta request failed after retries"}

    for attempt in range(1, attempts + 1):
        rewind_files(files)
        try:
            response = requester(
                method,
                url,
                data=data,
                params=params,
                files=files,
                headers=dict(headers) if headers else None,
                timeout=timeout,
            )
        except requests.RequestException as exc:
            last_error_payload = {"message": str(exc)}
            if attempt < attempts:
                delay = min(60, 2 * (2 ** (attempt - 1)))
                log(
                    f"  Network error while {action}; retry "
                    f"{attempt}/{attempts} in {delay}s."
                )
                sleep_fn(delay)
                continue
            if raise_on_error:
                raise MetaGraphError(
                    redact(str(exc), secret_values)
                ) from None
            print_api_error(action, last_error_payload, secret_values=secret_values, log=log)
            return None

        valid_json = True
        try:
            payload = response.json()
        except (TypeError, ValueError):
            valid_json = False
            payload = {}
        if not isinstance(payload, dict):
            valid_json = False
            payload = {}
        error = payload.get("error")
        status_code = int(getattr(response, "status_code", 0) or 0)
        empty_success = 200 <= status_code < 300 and (not valid_json or not payload)
        if not error and 200 <= status_code < 300 and not empty_success:
            return payload

        last_error_payload = error if error else {
            "message": "Meta returned no valid JSON error body",
            "code": status_code,
        }
        if (empty_success or is_retryable(status_code, error)) and attempt < attempts:
            delay = retry_delay(response, attempt)
            code = error.get("code") if isinstance(error, Mapping) else status_code
            log(
                f"  Transient Meta error (code {code}); retry "
                f"{attempt}/{attempts} in {delay:g}s."
            )
            sleep_fn(delay)
            continue

        if raise_on_error:
            safe = safe_error(last_error_payload, secret_values)
            message = str(safe.get("message") or "Meta API error")
            code = safe.get("code")
            code_suffix = f" code={code}" if code is not None else ""
            raise MetaGraphError(
                f"{message} (HTTP {status_code}{code_suffix})."
            )
        print_api_error(action, last_error_payload, secret_values=secret_values, log=log)
        return None
    if raise_on_error:
        raise MetaGraphError(redact(str(last_error_payload), secret_values))
    return None


def get_json(
    path_or_url: str,
    *,
    api_version: Optional[str] = None,
    params: Optional[Mapping[str, Any]] = None,
    headers: Optional[Mapping[str, str]] = None,
    access_token: Optional[str] = None,
    timeout: float = 60,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
    action: str = "calling Meta",
    secret_values: Optional[Sequence[str]] = None,
    session: Optional[requests.Session] = None,
    sleeper: Optional[Callable[[float], None]] = None,
    log: Callable[..., None] = print,
) -> Dict[str, Any]:
    """GET helper that always raises :class:`MetaGraphError` on failure.

    ``path_or_url`` may be a full Graph URL or a path relative to the versioned
    base (for example ``act_123/insights``). Prefer Bearer ``headers``; if
    ``access_token`` is given it is added to query params as a fallback.
    """

    if path_or_url.startswith("https://"):
        url = path_or_url
    else:
        url = f"{graph_base_url(api_version)}/{path_or_url.lstrip('/')}"
    request_params: Dict[str, Any] = dict(params or {})
    secrets = list(secret_values or [])
    if access_token:
        request_params.setdefault("access_token", access_token)
        secrets.append(access_token)
    result = request_json(
        "GET",
        url,
        params=request_params,
        headers=headers,
        timeout=timeout,
        max_attempts=max_attempts,
        action=action,
        raise_on_error=True,
        secret_values=secrets,
        session=session,
        sleeper=sleeper,
        log=log,
    )
    if not isinstance(result, dict):
        raise MetaGraphError("Meta API returned an unexpected JSON shape.")
    return result


def paginate_edge(
    url: str,
    *,
    params: Optional[Mapping[str, Any]] = None,
    headers: Optional[Mapping[str, str]] = None,
    limit: int = 100,
    max_pages: Optional[int] = None,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
    action: str = "listing Meta edge",
    raise_on_error: bool = False,
    secret_values: Optional[Sequence[str]] = None,
    session: Optional[requests.Session] = None,
    sleeper: Optional[Callable[[float], None]] = None,
    log: Callable[..., None] = print,
    follow_next_url: bool = False,
) -> List[Dict[str, Any]]:
    """Read a paginated Graph edge using cursors (or validated ``paging.next``).

    Caps pages at ``min(100, limit)`` unless ``max_pages`` is set. Never follows
    an off-host next URL.
    """

    if limit <= 0:
        raise ValueError("limit must be positive")
    collected: List[Dict[str, Any]] = []
    after: Optional[str] = None
    next_url: Optional[str] = None
    page_budget = max_pages if max_pages is not None else min(100, limit)
    page_budget = max(1, int(page_budget))

    for _page in range(page_budget):
        remaining = limit - len(collected)
        if remaining <= 0:
            break
        if follow_next_url and next_url:
            result = request_json(
                "GET",
                next_url,
                headers=headers,
                timeout=60,
                max_attempts=max_attempts,
                action=action,
                raise_on_error=raise_on_error,
                secret_values=secret_values,
                session=session,
                sleeper=sleeper,
                log=log,
            )
        else:
            page_params: Dict[str, Any] = dict(params or {})
            page_params["limit"] = min(100, int(page_params.get("limit") or remaining), remaining)
            if after:
                page_params["after"] = after
            result = request_json(
                "GET",
                url,
                params=page_params,
                headers=headers,
                timeout=60,
                max_attempts=max_attempts,
                action=action,
                raise_on_error=raise_on_error,
                secret_values=secret_values,
                session=session,
                sleeper=sleeper,
                log=log,
            )
        if result is None:
            return []
        rows = result.get("data") or []
        collected.extend(row for row in rows if isinstance(row, dict))
        paging = result.get("paging") or {}
        cursors = paging.get("cursors") or {}
        next_after = cursors.get("after")
        raw_next = paging.get("next")
        has_next = bool(raw_next)
        if follow_next_url and has_next:
            next_url = validate_graph_next_url(raw_next)
            if not next_url:
                break
            after = None
            continue
        if not has_next or not next_after or next_after == after:
            break
        after = str(next_after)
        next_url = None
    return collected[:limit]
