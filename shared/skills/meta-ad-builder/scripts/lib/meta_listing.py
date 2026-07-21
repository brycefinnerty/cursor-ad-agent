"""Read-only Meta account / campaign / ad set listing helpers."""

from __future__ import annotations

import json
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence

from . import meta_http

DEFAULT_MAX_ATTEMPTS = meta_http.DEFAULT_MAX_ATTEMPTS


def _list_edge(
    parent_id: str,
    edge: str,
    *,
    fields: str,
    filtering: Optional[Sequence[Mapping[str, Any]]] = None,
    limit: int = 100,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
) -> List[Dict[str, Any]]:
    """Read a paginated edge via the shared Graph pagination helper."""

    if limit <= 0:
        raise ValueError("limit must be positive")
    token = meta_http.get_access_token()
    params: Dict[str, Any] = {"fields": fields}
    if filtering:
        params["filtering"] = json.dumps(filtering, separators=(",", ":"))
    return meta_http.graph.paginate_edge(
        f"{meta_http.get_base_url()}/{parent_id}/{edge}",
        params=params,
        headers=meta_http.graph.bearer_headers(token),
        limit=limit,
        max_attempts=max_attempts,
        action=f"listing {edge}",
        raise_on_error=False,
        secret_values=[token],
    )


def _status_filter(statuses: Optional[Iterable[str]]) -> Optional[List[Dict[str, Any]]]:
    if statuses is None:
        return None
    normalized = [str(status).upper() for status in statuses]
    return [{
        "field": "effective_status",
        "operator": "IN",
        "value": normalized,
    }]


def list_ad_accounts(
    *,
    limit: int = 100,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
) -> List[Dict[str, Any]]:
    """List ad accounts visible to the configured token."""

    return _list_edge(
        "me",
        "adaccounts",
        fields=(
            "id,account_id,name,currency,timezone_name,"
            "account_status,business_name"
        ),
        limit=limit,
        max_attempts=max_attempts,
    )


def list_campaigns(
    *,
    ad_account: Optional[str] = None,
    statuses: Optional[Iterable[str]] = ("ACTIVE", "PAUSED"),
    limit: int = 100,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
) -> List[Dict[str, Any]]:
    """List campaigns in one ad account without mutating Meta."""

    return _list_edge(
        meta_http.get_ad_account_id(ad_account),
        "campaigns",
        fields=(
            "id,name,objective,status,effective_status,"
            "daily_budget,lifetime_budget,created_time,updated_time"
        ),
        filtering=_status_filter(statuses),
        limit=limit,
        max_attempts=max_attempts,
    )


def list_ad_sets(
    *,
    ad_account: Optional[str] = None,
    campaign_id: Optional[str] = None,
    statuses: Optional[Iterable[str]] = (
        "ACTIVE",
        "PAUSED",
        "CAMPAIGN_PAUSED",
    ),
    limit: int = 100,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
) -> List[Dict[str, Any]]:
    """List ad sets for an account or a single campaign."""

    parent_id = str(campaign_id) if campaign_id else meta_http.get_ad_account_id(ad_account)
    return _list_edge(
        parent_id,
        "adsets",
        fields=(
            "id,name,account_id,campaign_id,status,effective_status,"
            "daily_budget,lifetime_budget,optimization_goal,created_time"
        ),
        filtering=_status_filter(statuses),
        limit=limit,
        max_attempts=max_attempts,
    )


def list_adsets(*args: Any, **kwargs: Any) -> List[Dict[str, Any]]:
    """Compatibility alias for callers that use ``adsets`` without an underscore."""

    return list_ad_sets(*args, **kwargs)
