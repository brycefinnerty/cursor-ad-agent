"""GET-only Meta Insights HTTP client (shared Graph transport)."""

from __future__ import annotations

import json
import sys
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence

import requests

from .common import (
    API_VERSION_RE,
    GRAPH_ORIGIN,
    INSIGHT_FIELDS,
    PRESET_RE,
    ContractError,
    MetaApiError,
    REPO_ROOT,
    parse_iso_date,
)

_SCRIPTS_LIB = (REPO_ROOT / "scripts" / "lib").resolve()
if str(_SCRIPTS_LIB) not in sys.path:
    # Append so this skill's local ``lib/`` package stays preferred.
    sys.path.append(str(_SCRIPTS_LIB))

import meta_graph  # noqa: E402


@dataclass(frozen=True)
class DateWindow:
    """One advertiser-time-zone Meta Insights window."""

    name: str
    preset: Optional[str] = None
    since: Optional[str] = None
    until: Optional[str] = None

    def api_params(self) -> Dict[str, str]:
        if self.preset:
            return {"date_preset": self.preset}
        return {
            "time_range": json.dumps(
                {"since": self.since, "until": self.until},
                separators=(",", ":"),
            )
        }

    def as_dict(self) -> Dict[str, Any]:
        if self.preset:
            definition: Dict[str, Any] = {"type": "date_preset", "value": self.preset}
        else:
            definition = {
                "type": "time_range",
                "since": self.since,
                "until": self.until,
            }
        definition["timezone"] = "Meta ad account timezone"
        return definition


def build_window(
    name: str,
    preset: Optional[str],
    since: Optional[str],
    until: Optional[str],
    default_preset: str,
) -> DateWindow:
    """Build one preset or explicit date window."""

    if preset and (since or until):
        raise ContractError(
            "--{}-window cannot be combined with --{}-since/--{}-until.".format(
                name, name, name
            )
        )
    if bool(since) != bool(until):
        raise ContractError("--{}-since and --{}-until must be provided together.".format(name, name))
    if since and until:
        normalized_since = parse_iso_date(since, "--{}-since".format(name))
        normalized_until = parse_iso_date(until, "--{}-until".format(name))
        if normalized_since > normalized_until:
            raise ContractError("--{}-since must be on or before --{}-until.".format(name, name))
        return DateWindow(name=name, since=normalized_since, until=normalized_until)
    selected_preset = preset or default_preset
    if not PRESET_RE.fullmatch(selected_preset):
        raise ContractError("--{}-window must be a Meta date_preset token.".format(name))
    return DateWindow(name=name, preset=selected_preset)


class MetaInsightsClient:
    """GET-only Meta Insights client with bounded retries and pagination."""

    def __init__(
        self,
        access_token: str,
        api_version: str,
        timeout_seconds: float = 30.0,
        max_retries: int = 3,
        batch_size: int = 50,
        session: Optional[requests.Session] = None,
        sleeper: Callable[[float], None] = time.sleep,
    ) -> None:
        if not access_token:
            raise ContractError("META_ACCESS_TOKEN is required.")
        if not API_VERSION_RE.fullmatch(api_version):
            raise ContractError("Meta API version must look like v23.0.")
        if timeout_seconds <= 0:
            raise ContractError("--request-timeout must be greater than zero.")
        if max_retries < 1:
            raise ContractError("--max-retries must be at least 1.")
        if batch_size < 1 or batch_size > 100:
            raise ContractError("--batch-size must be between 1 and 100.")
        self._token = access_token
        self._api_version = api_version
        self._timeout_seconds = timeout_seconds
        self._max_retries = max_retries
        self._batch_size = batch_size
        self._session = session or requests.Session()
        self._sleeper = sleeper

    @property
    def headers(self) -> Dict[str, str]:
        return meta_graph.bearer_headers(
            self._token,
            user_agent="meta-performance-loop/1",
        )

    def _get_json(self, url: str, params: Optional[Mapping[str, str]]) -> Dict[str, Any]:
        try:
            return meta_graph.get_json(
                url,
                params=params,
                headers=self.headers,
                timeout=self._timeout_seconds,
                max_attempts=self._max_retries,
                action="fetching insights",
                secret_values=[self._token],
                session=self._session,
                sleeper=self._sleeper,
                log=lambda *_args, **_kwargs: None,
            )
        except meta_graph.MetaGraphError as exc:
            raise MetaApiError(str(exc)) from None

    def _validate_next_url(self, value: Any) -> Optional[str]:
        try:
            return meta_graph.validate_graph_next_url(value)
        except meta_graph.MetaGraphError as exc:
            raise MetaApiError(str(exc)) from None

    def fetch_window(
        self,
        ad_account_id: str,
        ad_ids: Sequence[str],
        window: DateWindow,
    ) -> List[Dict[str, Any]]:
        """Fetch all requested ad rows for one aggregate date window.

        Manual ``paging.next`` pagination stays here instead of
        ``meta_graph.paginate_edge(..., follow_next_url=True)`` because Insights
        requests ``limit=500`` (paginate_edge clamps page size to 100), uses the
        client timeout, hard-fails on malformed rows / page overrun, and raises
        ``MetaApiError`` rather than soft-failing to ``[]``.
        """

        rows: List[Dict[str, Any]] = []
        endpoint = "{}/{}/{}/insights".format(
            GRAPH_ORIGIN, self._api_version, ad_account_id
        )
        for offset in range(0, len(ad_ids), self._batch_size):
            batch = list(ad_ids[offset : offset + self._batch_size])
            params: Optional[Dict[str, str]] = {
                "level": "ad",
                "fields": ",".join(INSIGHT_FIELDS),
                "filtering": json.dumps(
                    [{"field": "ad.id", "operator": "IN", "value": batch}],
                    separators=(",", ":"),
                ),
                "limit": "500",
            }
            params.update(window.api_params())
            next_url: Optional[str] = endpoint
            pages = 0
            while next_url:
                pages += 1
                if pages > 100:
                    raise MetaApiError("Meta pagination exceeded 100 pages for one ad batch.")
                payload = self._get_json(next_url, params)
                data = payload.get("data", [])
                if not isinstance(data, list):
                    raise MetaApiError("Meta Insights response 'data' was not a list.")
                for row in data:
                    if not isinstance(row, Mapping):
                        raise MetaApiError("Meta Insights returned a non-object row.")
                    rows.append(dict(row))
                paging = payload.get("paging")
                raw_next = paging.get("next") if isinstance(paging, Mapping) else None
                next_url = self._validate_next_url(raw_next)
                params = None
        return rows
