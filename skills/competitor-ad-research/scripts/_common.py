#!/usr/bin/env python3
"""Shared, dependency-free helpers for competitor-ad-research scripts."""
from __future__ import annotations

import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, MutableMapping, Optional, Sequence, Tuple
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


SCRIPT_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPT_DIR.parent
REPO_ROOT = SKILL_DIR.parents[1]
OUTPUT_ROOT = REPO_ROOT / "outputs" / "competitor-research"

RUN_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")
SENSITIVE_QUERY_KEYS = {
    "access_token",
    "appsecret_proof",
    "api_key",
    "apikey",
    "key",
    "token",
}


class ContractError(ValueError):
    """Raised when a CLI input violates the workflow's portable data contract."""


def utc_now_iso() -> str:
    """Return a stable UTC timestamp with second precision."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def default_run_name() -> str:
    """Return a filesystem-safe UTC run name."""
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")


def validate_run_name(value: str) -> str:
    """Validate a run name without permitting path traversal."""
    run_name = (value or "").strip()
    if not RUN_NAME_RE.fullmatch(run_name) or run_name in {".", ".."}:
        raise ContractError(
            "Run names must be 1-80 characters using letters, numbers, '.', '_' or '-', "
            "must start with a letter or number, and cannot contain path separators."
        )
    return run_name


def run_directory(run_name: str, create: bool = False) -> Path:
    """Resolve one run beneath outputs/competitor-research."""
    path = OUTPUT_ROOT / validate_run_name(run_name)
    if create:
        path.mkdir(parents=True, exist_ok=True)
    return path


def display_path(path: Path) -> str:
    """Return a repo-relative path when possible."""
    resolved = path.resolve()
    try:
        return resolved.relative_to(REPO_ROOT.resolve()).as_posix()
    except ValueError:
        return str(path)


def slugify(value: str, fallback: str = "unknown", max_length: int = 70) -> str:
    """Create a conservative portable filename component."""
    normalized = re.sub(r"[^A-Za-z0-9]+", "-", (value or "").strip()).strip("-").lower()
    return (normalized[:max_length].rstrip("-") or fallback)


def read_json(path: Path) -> Any:
    """Read UTF-8 JSON with a concise contract error."""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ContractError("Input file does not exist: {}".format(display_path(path))) from exc
    except json.JSONDecodeError as exc:
        raise ContractError(
            "Invalid JSON in {} at line {}, column {}.".format(
                display_path(path), exc.lineno, exc.colno
            )
        ) from exc


def write_json(path: Path, payload: Any) -> None:
    """Atomically write indented UTF-8 JSON."""
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=".{}.".format(path.name),
        suffix=".tmp",
        dir=str(path.parent),
    )
    temporary_path = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        temporary_path.replace(path)
    finally:
        if temporary_path.exists():
            temporary_path.unlink()


def ad_library_id(ad: Mapping[str, Any]) -> str:
    """Read an Ad Library ID from normalized or raw Meta data."""
    value = ad.get("ad_library_id") or ad.get("id")
    return str(value).strip() if value is not None else ""


def stable_unique(values: Iterable[Any]) -> List[Any]:
    """Deduplicate JSON-compatible values while retaining input order."""
    output: List[Any] = []
    fingerprints = set()
    for value in values:
        try:
            fingerprint = json.dumps(value, sort_keys=True, ensure_ascii=False)
        except TypeError:
            fingerprint = repr(value)
        if fingerprint in fingerprints:
            continue
        fingerprints.add(fingerprint)
        output.append(value)
    return output


def _merge_sequence_field(target: MutableMapping[str, Any], source: Mapping[str, Any], key: str) -> None:
    left = target.get(key)
    right = source.get(key)
    if not isinstance(left, list) and not isinstance(right, list):
        return
    left_values = list(left) if isinstance(left, list) else []
    right_values = list(right) if isinstance(right, list) else []
    target[key] = stable_unique(left_values + right_values)


def merge_ad_records(first: Mapping[str, Any], second: Mapping[str, Any]) -> Dict[str, Any]:
    """Merge duplicate records without truncating copy or creative variants."""
    merged: Dict[str, Any] = dict(first)
    for key, value in second.items():
        if key not in merged or merged[key] in (None, "", [], {}):
            merged[key] = value

    for key in (
        "ad_creative_bodies",
        "ad_creative_link_titles",
        "ad_creative_link_descriptions",
        "ad_creative_link_captions",
        "publisher_platforms",
        "languages",
        "matched_page_inputs",
        "creatives",
    ):
        _merge_sequence_field(merged, second, key)

    first_copy = first.get("copy")
    second_copy = second.get("copy")
    if isinstance(first_copy, Mapping) or isinstance(second_copy, Mapping):
        merged_copy: Dict[str, Any] = {}
        for key in ("bodies", "headlines", "descriptions", "captions"):
            left = first_copy.get(key, []) if isinstance(first_copy, Mapping) else []
            right = second_copy.get(key, []) if isinstance(second_copy, Mapping) else []
            left_values = list(left) if isinstance(left, list) else []
            right_values = list(right) if isinstance(right, list) else []
            merged_copy[key] = stable_unique(left_values + right_values)
        merged["copy"] = merged_copy
    return merged


def dedupe_ads(ads: Sequence[Mapping[str, Any]]) -> Tuple[List[Dict[str, Any]], int]:
    """Deduplicate records strictly by Ad Library ID."""
    ordered_ids: List[str] = []
    by_id: Dict[str, Dict[str, Any]] = {}
    missing_id = 0
    for ad in ads:
        identifier = ad_library_id(ad)
        if not identifier:
            missing_id += 1
            continue
        if identifier not in by_id:
            ordered_ids.append(identifier)
            by_id[identifier] = dict(ad)
        else:
            by_id[identifier] = merge_ad_records(by_id[identifier], ad)
    return [by_id[identifier] for identifier in ordered_ids], missing_id


def unpack_dataset(payload: Any) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """Accept the canonical wrapper or a legacy top-level ad list."""
    if isinstance(payload, list):
        ads = payload
        metadata: Dict[str, Any] = {"schema_version": 1}
    elif isinstance(payload, Mapping) and isinstance(payload.get("ads"), list):
        ads = payload["ads"]
        metadata = dict(payload)
        metadata.pop("ads", None)
    else:
        raise ContractError("Expected a JSON object with an 'ads' list or a top-level list.")

    invalid = [index for index, ad in enumerate(ads) if not isinstance(ad, Mapping)]
    if invalid:
        raise ContractError("Every ad must be a JSON object; invalid index: {}.".format(invalid[0]))
    deduped, missing_id = dedupe_ads(ads)
    metadata["dedupe"] = {
        "input_records": len(ads),
        "unique_ad_library_ids": len(deduped),
        "duplicates_removed": len(ads) - len(deduped) - missing_id,
        "records_without_ad_library_id_removed": missing_id,
    }
    return metadata, deduped


def strip_sensitive_query(url: str) -> str:
    """Remove credential-like query parameters from a URL before persistence."""
    if not isinstance(url, str) or not url:
        return ""
    try:
        parts = urlsplit(url)
    except ValueError:
        return ""
    safe_query = [
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if key.casefold() not in SENSITIVE_QUERY_KEYS
    ]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(safe_query), parts.fragment))


def redact_secrets(message: str, secrets: Optional[Sequence[str]] = None) -> str:
    """Redact known secrets and credential-like URL parameters from an error."""
    safe = str(message or "")
    for secret in secrets or []:
        if secret:
            safe = safe.replace(secret, "[REDACTED]")
    safe = re.sub(
        r"(?i)(access_token|appsecret_proof|api_key|apikey|token)=([^&\s]+)",
        r"\1=[REDACTED]",
        safe,
    )
    safe = re.sub(r"(?i)(authorization:\s*(?:bearer|basic)\s+)\S+", r"\1[REDACTED]", safe)
    return safe


def resolve_repo_local_path(value: str) -> Optional[Path]:
    """Resolve a repo-relative path and reject paths outside the repository."""
    if not isinstance(value, str) or not value.strip():
        return None
    candidate = Path(value)
    if candidate.is_absolute():
        resolved = candidate.resolve()
    else:
        resolved = (REPO_ROOT / candidate).resolve()
    try:
        resolved.relative_to(REPO_ROOT.resolve())
    except ValueError:
        return None
    return resolved
