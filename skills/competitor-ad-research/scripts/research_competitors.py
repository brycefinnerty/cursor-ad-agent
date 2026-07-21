#!/usr/bin/env python3
"""Pull complete copy variants and metadata from the Meta Ad Library API."""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import unicodedata
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple
from urllib.parse import parse_qs, quote, unquote, urlsplit

try:
    import requests
except ImportError:
    requests = None  # type: ignore[assignment]

try:
    from dotenv import load_dotenv
except ImportError:
    load_dotenv = None  # type: ignore[assignment]

from _common import (
    ContractError,
    REPO_ROOT,
    ad_library_id,
    dedupe_ads,
    default_run_name,
    display_path,
    redact_secrets,
    run_directory,
    stable_unique,
    strip_sensitive_query,
    utc_now_iso,
    write_json,
)

_SCRIPTS_LIB = REPO_ROOT / "scripts" / "lib"
if str(_SCRIPTS_LIB) not in sys.path:
    sys.path.append(str(_SCRIPTS_LIB))

import meta_graph  # noqa: E402


DEFAULT_API_VERSION = "v23.0"
API_VERSION_RE = re.compile(r"^v\d+\.\d+$")

COPY_FIELDS = (
    "ad_creative_bodies",
    "ad_creative_link_titles",
    "ad_creative_link_descriptions",
    "ad_creative_link_captions",
)
CONTEXT_FIELDS = (
    "id",
    "page_id",
    "page_name",
    "ad_creation_time",
    "ad_delivery_start_time",
    "ad_delivery_stop_time",
    "ad_snapshot_url",
    "publisher_platforms",
    "languages",
    "eu_total_reach",
    "estimated_audience_size",
    "target_ages",
    "target_gender",
    "target_locations",
)
REQUEST_FIELDS = CONTEXT_FIELDS[:7] + COPY_FIELDS + CONTEXT_FIELDS[7:]


class MetaApiError(RuntimeError):
    """A credential-safe Meta API error."""


def build_parser() -> argparse.ArgumentParser:
    """Build the public CLI contract."""
    parser = argparse.ArgumentParser(
        description=(
            "Pull competitor ads from Meta Ad Library while preserving every returned "
            "body, headline, description, and caption variant."
        ),
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument(
        "--page",
        action="append",
        default=[],
        help=(
            "Page ID, exact page name, Facebook page URL/handle, or explicit "
            "'Label=123456' mapping. Repeat for multiple competitors."
        ),
    )
    parser.add_argument("--pages", help="Additional comma-separated page identifiers.")
    parser.add_argument(
        "--pages-file",
        type=Path,
        help="JSON list or newline-delimited page identifiers; objects may contain page_id/name.",
    )
    parser.add_argument("--run", default=default_run_name(), help="Portable output run name.")
    parser.add_argument(
        "--countries",
        default="US",
        help="Comma-separated ISO country codes reached by the ads.",
    )
    parser.add_argument("--days", type=int, default=365, help="Lookback window in days.")
    parser.add_argument(
        "--max-ads-per-page",
        type=int,
        default=100,
        help="Maximum unique ads per resolved page; 0 means all available pages.",
    )
    parser.add_argument(
        "--active-status",
        choices=("all", "active", "inactive"),
        default="all",
        help="Meta delivery-status filter.",
    )
    parser.add_argument(
        "--media-type",
        choices=("all", "image", "video"),
        default="all",
        help="Optional Meta media-type filter.",
    )
    parser.add_argument(
        "--sort-by",
        choices=(
            "impressions_high_to_low",
            "longest_running",
            "most_recent",
            "ad_delivery_start_time_ascending",
            "ad_delivery_start_time_descending",
        ),
        default="impressions_high_to_low",
        help="Meta result ordering; final ranking is performed offline later.",
    )
    parser.add_argument(
        "--api-version",
        default=os.getenv("META_GRAPH_API_VERSION", DEFAULT_API_VERSION),
        help="Graph API version, also configurable with META_GRAPH_API_VERSION.",
    )
    parser.add_argument("--workers", type=int, default=4, help="Concurrent page fetches.")
    parser.add_argument("--timeout", type=float, default=30.0, help="HTTP timeout in seconds.")
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Replace an existing ads.json in the selected run.",
    )
    return parser


def normalize_page_name(value: str) -> str:
    """Normalize punctuation/case while retaining exact word content."""
    normalized = unicodedata.normalize("NFKC", value or "").casefold().strip().lstrip("@")
    return " ".join(re.findall(r"[^\W_]+", normalized, flags=re.UNICODE))


def _page_candidates(records: Sequence[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    counts: Counter = Counter()
    names: Dict[str, str] = {}
    for record in records:
        page_id = str(record.get("page_id") or "").strip()
        if not page_id:
            continue
        counts[page_id] += 1
        if record.get("page_name"):
            names[page_id] = str(record["page_name"])
    return [
        {
            "page_id": page_id,
            "page_name": names.get(page_id, ""),
            "sample_ad_count": count,
        }
        for page_id, count in counts.most_common(10)
    ]


def select_exact_candidate(
    identifier: str, records: Sequence[Mapping[str, Any]]
) -> Tuple[Optional[Dict[str, str]], List[Dict[str, Any]], str]:
    """Select only a unique exact normalized page-name match."""
    wanted = normalize_page_name(identifier)
    candidates = _page_candidates(records)
    exact_by_id: Dict[str, str] = {}
    for record in records:
        page_id = str(record.get("page_id") or "").strip()
        page_name = str(record.get("page_name") or "")
        if page_id and normalize_page_name(page_name) == wanted:
            exact_by_id[page_id] = page_name

    if len(exact_by_id) == 1:
        page_id, page_name = next(iter(exact_by_id.items()))
        return {"page_id": page_id, "page_name": page_name}, candidates, "unique_exact_name"
    if len(exact_by_id) > 1:
        return None, candidates, "ambiguous_exact_name"
    return None, candidates, "no_exact_name_match"


def _parse_explicit_mapping(identifier: str) -> Optional[Tuple[str, str]]:
    match = re.fullmatch(r"\s*(.*?)\s*=\s*(\d+)\s*", identifier)
    if not match:
        return None
    label = match.group(1).strip() or match.group(2)
    return label, match.group(2)


def _parse_facebook_url(identifier: str) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """Return (explicit numeric ID, handle, error) for a Facebook URL."""
    candidate = identifier.strip()
    if not re.match(r"^https?://", candidate, flags=re.IGNORECASE):
        return None, None, None
    try:
        parts = urlsplit(candidate)
    except ValueError:
        return None, None, "invalid_url"
    host = (parts.hostname or "").casefold()
    if host != "facebook.com" and not host.endswith(".facebook.com"):
        return None, None, "not_a_facebook_page_url"

    query_id = (parse_qs(parts.query).get("id") or [""])[0]
    if parts.path.rstrip("/").casefold().endswith("/profile.php") and str(query_id).isdigit():
        return str(query_id), None, None

    segments = [unquote(segment) for segment in parts.path.split("/") if segment]
    if not segments:
        return None, None, "facebook_url_has_no_page_identifier"
    first_segment = segments[0].casefold()
    if first_segment in {"ads", "groups", "events", "watch", "reel", "photo"}:
        return None, None, "url_is_not_a_facebook_page"
    if len(segments) == 1 and segments[0].isdigit():
        return segments[0], None, None
    if first_segment == "pages" and segments[-1].isdigit():
        return segments[-1], None, None
    if len(segments) == 1:
        return None, segments[0].lstrip("@"), None
    return None, None, "facebook_url_is_not_an_unambiguous_page_url"


def _clean_countries(value: str) -> List[str]:
    countries = stable_unique(
        country.strip().upper() for country in (value or "").split(",") if country.strip()
    )
    invalid = [country for country in countries if not re.fullmatch(r"[A-Z]{2}", country)]
    if invalid:
        raise ContractError("Invalid two-letter country code: {}.".format(invalid[0]))
    if not countries:
        raise ContractError("At least one country code is required.")
    return countries


def _stderr_log(*args: Any, **kwargs: Any) -> None:
    kwargs.setdefault("file", sys.stderr)
    kwargs.setdefault("flush", True)
    print(*args, **kwargs)


class MetaClient:
    """Small retrying Graph client that never places tokens in request URLs."""

    def __init__(
        self,
        token: str,
        api_version: str,
        timeout: float = 30.0,
        max_retries: int = 4,
    ) -> None:
        if requests is None:
            raise ContractError("Missing base dependencies. Install requirements.txt.")
        self.token = token
        self.base_url = meta_graph.graph_base_url(api_version)
        self.timeout = timeout
        self.max_retries = max_retries
        self.session = requests.Session()
        self.session.headers.update(
            meta_graph.bearer_headers(
                token,
                user_agent="competitor-ad-research/1.0",
            )
        )

    def get(self, path: str, params: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
        url = "{}/{}".format(self.base_url, path.lstrip("/"))
        try:
            payload = meta_graph.request_json(
                "GET",
                url,
                params=dict(params or {}),
                headers=dict(self.session.headers),
                timeout=self.timeout,
                max_attempts=self.max_retries,
                action="calling Meta Ad Library",
                raise_on_error=True,
                secret_values=[self.token],
                session=self.session,
                log=_stderr_log,
            )
        except meta_graph.MetaGraphError as exc:
            raise MetaApiError(redact_secrets(str(exc), [self.token])) from None
        if not isinstance(payload, dict):
            raise MetaApiError("Meta API returned a non-object JSON response.")
        return payload

    def direct_page_lookup(self, handle: str) -> Optional[Dict[str, str]]:
        try:
            payload = self.get(quote(handle, safe=""), {"fields": "id,name"})
        except MetaApiError:
            return None
        page_id = str(payload.get("id") or "").strip()
        if not page_id:
            return None
        return {"page_id": page_id, "page_name": str(payload.get("name") or "")}

    def search_page_candidates(
        self,
        identifier: str,
        countries: Sequence[str],
        days: int,
    ) -> List[Dict[str, Any]]:
        now = datetime.now(timezone.utc).date()
        payload = self.get(
            "ads_archive",
            {
                "search_terms": identifier,
                "ad_reached_countries": json.dumps(list(countries)),
                "ad_delivery_date_min": (now - timedelta(days=days)).isoformat(),
                "ad_delivery_date_max": now.isoformat(),
                "ad_active_status": "ALL",
                "ad_type": "ALL",
                "fields": "page_id,page_name",
                "limit": 100,
            },
        )
        data = payload.get("data", [])
        return [dict(record) for record in data if isinstance(record, Mapping)]

    def fetch_ads(
        self,
        page_id: str,
        countries: Sequence[str],
        days: int,
        max_ads: int,
        active_status: str,
        media_type: str,
        sort_by: str,
    ) -> List[Dict[str, Any]]:
        today = datetime.now(timezone.utc).date()
        base_params: Dict[str, Any] = {
            "search_page_ids": json.dumps([page_id]),
            "ad_reached_countries": json.dumps(list(countries)),
            "ad_delivery_date_min": (today - timedelta(days=days)).isoformat(),
            "ad_delivery_date_max": today.isoformat(),
            "ad_active_status": active_status.upper(),
            "ad_type": "ALL",
            "sort_by": sort_by,
            "fields": ",".join(REQUEST_FIELDS),
            "limit": min(max_ads, 100) if max_ads else 100,
        }
        if media_type != "all":
            base_params["media_type"] = media_type.upper()

        ads: List[Dict[str, Any]] = []
        seen_ids = set()
        seen_cursors = set()
        after: Optional[str] = None
        while True:
            params = dict(base_params)
            if after:
                params["after"] = after
            payload = self.get("ads_archive", params)
            for record in payload.get("data", []):
                if not isinstance(record, Mapping):
                    continue
                identifier = str(record.get("id") or "")
                if identifier and identifier not in seen_ids:
                    seen_ids.add(identifier)
                    ads.append(dict(record))
                    if max_ads and len(ads) >= max_ads:
                        return ads[:max_ads]

            after = str(
                payload.get("paging", {}).get("cursors", {}).get("after") or ""
            )
            if not after or after in seen_cursors:
                break
            seen_cursors.add(after)
        return ads


def resolve_page(
    identifier: str,
    client: MetaClient,
    countries: Sequence[str],
    days: int,
) -> Dict[str, Any]:
    """Resolve one page without accepting fuzzy/low-confidence guesses."""
    original = strip_sensitive_query(identifier.strip())
    result: Dict[str, Any] = {
        "input": original,
        "status": "unresolved",
        "page_id": None,
        "page_name": None,
        "method": None,
        "confidence": None,
        "candidates": [],
    }

    explicit = _parse_explicit_mapping(original)
    if explicit:
        page_name, page_id = explicit
        result.update(
            {
                "status": "resolved",
                "page_id": page_id,
                "page_name": page_name,
                "method": "explicit_name_to_id",
                "confidence": "explicit",
            }
        )
        return result
    if original.isdigit():
        result.update(
            {
                "status": "resolved",
                "page_id": original,
                "method": "explicit_numeric_id",
                "confidence": "explicit",
            }
        )
        return result

    url_page_id, url_handle, url_error = _parse_facebook_url(original)
    if url_error:
        result["reason"] = url_error
        return result
    if url_page_id:
        result.update(
            {
                "status": "resolved",
                "page_id": url_page_id,
                "method": "numeric_id_from_facebook_url",
                "confidence": "explicit",
            }
        )
        return result

    lookup_value = url_handle or original.lstrip("@")
    looks_like_handle = bool(url_handle) or (
        not re.search(r"\s", lookup_value)
        and bool(re.fullmatch(r"[A-Za-z0-9._-]+", lookup_value))
    )
    if looks_like_handle:
        direct = client.direct_page_lookup(lookup_value)
        if direct:
            result.update(
                {
                    "status": "resolved",
                    "page_id": direct["page_id"],
                    "page_name": direct["page_name"],
                    "method": "direct_graph_handle_lookup",
                    "confidence": "high",
                }
            )
            return result

    try:
        records = client.search_page_candidates(lookup_value, countries, days)
    except MetaApiError as exc:
        result["reason"] = "candidate_search_failed"
        result["error"] = str(exc)
        return result
    selected, candidates, reason = select_exact_candidate(lookup_value, records)
    result["candidates"] = candidates
    if selected:
        result.update(
            {
                "status": "resolved",
                "page_id": selected["page_id"],
                "page_name": selected["page_name"],
                "method": "unique_exact_archive_page_name",
                "confidence": "high",
            }
        )
    else:
        result["reason"] = reason
    return result


def _copy_list(record: Mapping[str, Any], field: str) -> List[str]:
    value = record.get(field)
    if not isinstance(value, list):
        return []
    return stable_unique(item for item in value if isinstance(item, str))


def normalize_ad(record: Mapping[str, Any], matched_inputs: Sequence[str]) -> Dict[str, Any]:
    """Create a credential-safe record without truncating copy text."""
    identifier = str(record.get("id") or "").strip()
    normalized: Dict[str, Any] = {
        "ad_library_id": identifier,
        "ad_library_url": (
            "https://www.facebook.com/ads/library/?id={}".format(identifier)
            if identifier
            else ""
        ),
        "page_id": str(record.get("page_id") or ""),
        "page_name": record.get("page_name") or "",
        "ad_creation_time": record.get("ad_creation_time"),
        "ad_delivery_start_time": record.get("ad_delivery_start_time"),
        "ad_delivery_stop_time": record.get("ad_delivery_stop_time"),
        "active_status": (
            "inactive" if record.get("ad_delivery_stop_time") else "active_or_not_stopped"
        ),
        "ad_snapshot_url": strip_sensitive_query(str(record.get("ad_snapshot_url") or "")),
        "publisher_platforms": record.get("publisher_platforms") or [],
        "languages": record.get("languages") or [],
        "eu_total_reach": record.get("eu_total_reach"),
        "estimated_audience_size": record.get("estimated_audience_size"),
        "target_ages": record.get("target_ages") or [],
        "target_gender": record.get("target_gender"),
        "target_locations": record.get("target_locations") or [],
        "matched_page_inputs": stable_unique(matched_inputs),
    }
    for field in COPY_FIELDS:
        normalized[field] = _copy_list(record, field)
    normalized["copy"] = {
        "bodies": normalized["ad_creative_bodies"],
        "headlines": normalized["ad_creative_link_titles"],
        "descriptions": normalized["ad_creative_link_descriptions"],
        "captions": normalized["ad_creative_link_captions"],
    }
    return normalized


def _read_pages_file(path: Path) -> List[str]:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise ContractError("Pages file does not exist: {}.".format(display_path(path))) from exc
    stripped = text.strip()
    if not stripped:
        return []
    if stripped.startswith("["):
        try:
            payload = json.loads(stripped)
        except json.JSONDecodeError as exc:
            raise ContractError(
                "Invalid pages-file JSON at line {}, column {}.".format(exc.lineno, exc.colno)
            ) from exc
        if not isinstance(payload, list):
            raise ContractError("JSON pages file must contain a list.")
        output: List[str] = []
        for item in payload:
            if isinstance(item, str):
                output.append(item)
            elif isinstance(item, Mapping) and str(item.get("page_id") or "").isdigit():
                page_id = str(item["page_id"])
                label = str(item.get("page_name") or item.get("name") or page_id)
                output.append("{}={}".format(label, page_id))
            elif isinstance(item, Mapping) and item.get("identifier"):
                output.append(str(item["identifier"]))
            else:
                raise ContractError(
                    "Each pages-file item must be a string, an identifier object, "
                    "or an object with a numeric page_id."
                )
        return output
    return [
        line.strip()
        for line in text.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]


def collect_page_inputs(args: argparse.Namespace) -> List[str]:
    """Combine all supported page input forms deterministically."""
    page_inputs = list(args.page or [])
    if args.pages:
        page_inputs.extend(part.strip() for part in args.pages.split(",") if part.strip())
    if args.pages_file:
        page_inputs.extend(_read_pages_file(args.pages_file))
    return stable_unique(value.strip() for value in page_inputs if value.strip())


def _load_token() -> str:
    if load_dotenv is not None:
        load_dotenv(dotenv_path=REPO_ROOT / ".env", override=False)
    token = os.getenv("META_ACCESS_TOKEN", "").strip()
    if not token:
        raise ContractError(
            "META_ACCESS_TOKEN is missing. Save it in the repo-root .env; "
            "the CLI intentionally has no token argument."
        )
    return token


def _validate_args(args: argparse.Namespace) -> None:
    if args.days < 1:
        raise ContractError("--days must be at least 1.")
    if args.max_ads_per_page < 0:
        raise ContractError("--max-ads-per-page cannot be negative.")
    if args.workers < 1:
        raise ContractError("--workers must be at least 1.")
    if args.timeout <= 0:
        raise ContractError("--timeout must be greater than zero.")
    if not API_VERSION_RE.fullmatch(args.api_version):
        raise ContractError("--api-version must look like 'v23.0'.")


def run(args: argparse.Namespace) -> Tuple[Path, Dict[str, Any]]:
    """Execute the pull and return its path/payload for testable orchestration."""
    _validate_args(args)
    page_inputs = collect_page_inputs(args)
    if not page_inputs:
        raise ContractError("Provide at least one --page, --pages, or --pages-file value.")
    countries = _clean_countries(args.countries)
    run_dir = run_directory(args.run, create=True)
    output_path = run_dir / "ads.json"
    if output_path.exists() and not args.overwrite:
        raise ContractError(
            "{} already exists; choose a new --run or pass --overwrite.".format(
                display_path(output_path)
            )
        )

    token = _load_token()
    resolution_client = MetaClient(token, args.api_version, timeout=args.timeout)
    resolutions: List[Dict[str, Any]] = []
    for index, page_input in enumerate(page_inputs, 1):
        safe_page_input = redact_secrets(strip_sensitive_query(page_input), [token])
        print(
            "Resolving page {}/{}: {}".format(index, len(page_inputs), safe_page_input),
            flush=True,
        )
        resolution = resolve_page(page_input, resolution_client, countries, args.days)
        resolutions.append(resolution)
        if resolution["status"] == "resolved":
            print(
                "  resolved to {} ({})".format(
                    resolution.get("page_name") or "page ID {}".format(resolution["page_id"]),
                    resolution["method"],
                ),
                flush=True,
            )
        else:
            print(
                "  unresolved: {}; no candidate was guessed".format(
                    resolution.get("reason") or "unknown reason"
                ),
                flush=True,
            )

    inputs_by_page: Dict[str, List[str]] = {}
    resolution_by_page: Dict[str, List[Dict[str, Any]]] = {}
    for resolution in resolutions:
        if resolution.get("status") != "resolved":
            continue
        page_id = str(resolution["page_id"])
        inputs_by_page.setdefault(page_id, []).append(str(resolution["input"]))
        resolution_by_page.setdefault(page_id, []).append(resolution)

    ads: List[Dict[str, Any]] = []

    def fetch_one(page_id: str) -> Tuple[str, List[Dict[str, Any]], Optional[str]]:
        client = MetaClient(token, args.api_version, timeout=args.timeout)
        try:
            records = client.fetch_ads(
                page_id=page_id,
                countries=countries,
                days=args.days,
                max_ads=args.max_ads_per_page,
                active_status=args.active_status,
                media_type=args.media_type,
                sort_by=args.sort_by,
            )
            return page_id, records, None
        except MetaApiError as exc:
            return page_id, [], redact_secrets(str(exc), [token])

    page_ids = list(inputs_by_page)
    with ThreadPoolExecutor(max_workers=min(args.workers, len(page_ids) or 1)) as pool:
        futures = {pool.submit(fetch_one, page_id): page_id for page_id in page_ids}
        for future in as_completed(futures):
            page_id, records, error = future.result()
            linked_resolutions = resolution_by_page[page_id]
            if error:
                for resolution in linked_resolutions:
                    resolution["fetch_status"] = "failed"
                    resolution["fetch_error"] = error
                print("Page {} fetch failed: {}".format(page_id, error), file=sys.stderr)
                continue

            for resolution in linked_resolutions:
                resolution["fetch_status"] = "ok"
                resolution["ads_returned_before_global_dedupe"] = len(records)
                if not resolution.get("page_name") and records:
                    resolution["page_name"] = records[0].get("page_name") or None
            ads.extend(
                normalize_ad(record, inputs_by_page[page_id])
                for record in records
                if ad_library_id(record)
            )
            print("Page {}: {} ads".format(page_id, len(records)), flush=True)

    deduped_ads, missing_ids = dedupe_ads(ads)
    deduped_ads.sort(
        key=lambda ad: (
            str(ad.get("page_name") or "").casefold(),
            str(ad.get("ad_delivery_start_time") or "9999"),
            ad_library_id(ad),
        )
    )
    payload: Dict[str, Any] = {
        "schema_version": 1,
        "generated_at": utc_now_iso(),
        "source": {
            "name": "Meta Ad Library API",
            "graph_api_version": args.api_version,
            "countries": countries,
            "lookback_days": args.days,
            "active_status": args.active_status,
            "media_type": args.media_type,
            "sort_by": args.sort_by,
            "max_ads_per_page": args.max_ads_per_page,
            "copy_contract": {
                "fields": list(COPY_FIELDS),
                "preserves_all_returned_variants_without_truncation": True,
            },
            "credentials_persisted": False,
        },
        "page_resolution": resolutions,
        "dedupe": {
            "records_before_dedupe": len(ads),
            "unique_ad_library_ids": len(deduped_ads),
            "duplicates_removed": len(ads) - len(deduped_ads),
            "records_without_ad_library_id_removed": missing_ids,
        },
        "ads": deduped_ads,
    }
    write_json(output_path, payload)
    return output_path, payload


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        output_path, payload = run(args)
    except (ContractError, MetaApiError) as exc:
        parser.exit(2, "error: {}\n".format(redact_secrets(str(exc))))
    unresolved = sum(
        1 for resolution in payload["page_resolution"] if resolution["status"] != "resolved"
    )
    print(
        "Wrote {} unique ads to {}.".format(
            len(payload["ads"]), display_path(output_path)
        ),
        flush=True,
    )
    if unresolved:
        print(
            "{} page input(s) remain unresolved; inspect page_resolution and supply explicit IDs.".format(
                unresolved
            ),
            flush=True,
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
