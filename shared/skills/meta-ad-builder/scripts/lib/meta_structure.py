"""Campaign / ad set / ad creation and status helpers (PAUSED invariants)."""

from __future__ import annotations

from typing import Any, Dict, Mapping, Optional, Sequence

from . import meta_http

DEFAULT_MAX_ATTEMPTS = meta_http.DEFAULT_MAX_ATTEMPTS
ENTITY_TYPES = {"ad", "adset", "campaign"}
ENTITY_STATUSES = {"ACTIVE", "PAUSED", "ARCHIVED"}


def create_ad(
    adset_id: str,
    ad_name: str,
    creative: Mapping[str, Any],
    status: str = "PAUSED",
    pixel_id: Optional[str] = None,
    *,
    ad_account: Optional[str] = None,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
) -> Optional[str]:
    """Create an ad. The safe default is always ``PAUSED``."""

    normalized_status = status.upper()
    if normalized_status != "PAUSED":
        raise ValueError(
            "New ads must be created PAUSED; use update_entity_status for activation."
        )
    payload: Dict[str, Any] = {
        "access_token": meta_http.get_access_token(),
        "adset_id": str(adset_id),
        "name": ad_name,
        "status": normalized_status,
        "creative": dict(creative),
    }
    if pixel_id:
        payload["tracking_specs"] = [{
            "action.type": ["offsite_conversion"],
            "fb_pixel": [str(pixel_id)],
        }]
    url = f"{meta_http.get_base_url()}/{meta_http.get_ad_account_id(ad_account)}/ads"
    result = meta_http.request_json(
        "POST",
        url,
        data=meta_http.encode_form_payload(payload),
        timeout=120,
        max_attempts=max_attempts,
        action="creating ad",
    )
    ad_id = result.get("id") if result else None
    if not ad_id:
        return None
    print(f"  Created ad: {ad_id} ({ad_name}) [status={normalized_status}]")
    return str(ad_id)


def build_campaign_payload(
    name: str,
    objective: str,
    *,
    budget_mode: str,
    daily_budget: Optional[int] = None,
    special_ad_categories: Optional[Sequence[str]] = None,
    special_ad_category_countries: Optional[Sequence[str]] = None,
    bid_strategy: str = "LOWEST_COST_WITHOUT_CAP",
) -> Dict[str, Any]:
    """Build a PAUSED CBO or ABO campaign payload without credentials."""

    mode = budget_mode.upper()
    if mode not in {"CBO", "ABO"}:
        raise ValueError("budget_mode must be CBO or ABO")
    payload: Dict[str, Any] = {
        "name": name,
        "objective": objective,
        "status": "PAUSED",
        "special_ad_categories": list(special_ad_categories or []),
    }
    countries = list(special_ad_category_countries or [])
    if countries:
        payload["special_ad_category_country"] = countries
    if mode == "CBO":
        if daily_budget is None or int(daily_budget) <= 0:
            raise ValueError("CBO campaigns require a positive daily_budget")
        payload.update({
            "daily_budget": int(daily_budget),
            "pacing_type": ["standard"],
            "bid_strategy": bid_strategy,
        })
    else:
        if daily_budget is not None:
            raise ValueError("ABO campaign budgets belong on the ad set")
        payload["is_adset_budget_sharing_enabled"] = False
    return payload


def create_campaign(
    name: str,
    objective: str,
    *,
    budget_mode: str,
    daily_budget: Optional[int] = None,
    special_ad_categories: Optional[Sequence[str]] = None,
    special_ad_category_countries: Optional[Sequence[str]] = None,
    bid_strategy: str = "LOWEST_COST_WITHOUT_CAP",
    ad_account: Optional[str] = None,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
) -> Optional[str]:
    """Create a campaign in PAUSED state."""

    payload = build_campaign_payload(
        name,
        objective,
        budget_mode=budget_mode,
        daily_budget=daily_budget,
        special_ad_categories=special_ad_categories,
        special_ad_category_countries=special_ad_category_countries,
        bid_strategy=bid_strategy,
    )
    payload["access_token"] = meta_http.get_access_token()
    url = f"{meta_http.get_base_url()}/{meta_http.get_ad_account_id(ad_account)}/campaigns"
    result = meta_http.request_json(
        "POST",
        url,
        data=meta_http.encode_form_payload(payload),
        timeout=120,
        max_attempts=max_attempts,
        action="creating campaign",
    )
    campaign_id = result.get("id") if result else None
    if not campaign_id:
        return None
    print(f"  Created campaign: {campaign_id} ({name}) [status=PAUSED]")
    return str(campaign_id)


def build_ad_set_payload(
    name: str,
    campaign_id: str,
    targeting: Mapping[str, Any],
    *,
    budget_mode: str,
    daily_budget: Optional[int] = None,
    billing_event: str = "IMPRESSIONS",
    optimization_goal: str = "OFFSITE_CONVERSIONS",
    bid_strategy: str = "LOWEST_COST_WITHOUT_CAP",
    pixel_id: Optional[str] = None,
    conversion_event: Optional[str] = None,
    custom_event_str: Optional[str] = None,
    attribution_spec: Optional[Sequence[Mapping[str, Any]]] = None,
) -> Dict[str, Any]:
    """Build a PAUSED CBO- or ABO-aware ad-set payload."""

    mode = budget_mode.upper()
    if mode not in {"CBO", "ABO"}:
        raise ValueError("budget_mode must be CBO or ABO")
    payload: Dict[str, Any] = {
        "name": name,
        "campaign_id": str(campaign_id),
        "billing_event": billing_event,
        "optimization_goal": optimization_goal,
        "status": "PAUSED",
        "targeting": dict(targeting),
    }
    if mode == "ABO":
        if daily_budget is None or int(daily_budget) <= 0:
            raise ValueError("ABO ad sets require a positive daily_budget")
        payload.update({
            "daily_budget": int(daily_budget),
            "pacing_type": ["standard"],
            "bid_strategy": bid_strategy,
        })
    elif daily_budget is not None:
        raise ValueError("CBO ad sets must not include daily_budget")

    if optimization_goal == "OFFSITE_CONVERSIONS":
        if not pixel_id or not conversion_event:
            raise ValueError(
                "OFFSITE_CONVERSIONS requires pixel_id and conversion_event"
            )
        promoted_object = {
            "pixel_id": str(pixel_id),
            "custom_event_type": conversion_event,
        }
        if custom_event_str:
            promoted_object["custom_event_str"] = custom_event_str
        payload["promoted_object"] = promoted_object
    if attribution_spec:
        payload["attribution_spec"] = list(attribution_spec)
    return payload


def create_ad_set(
    name: str,
    campaign_id: str,
    targeting: Mapping[str, Any],
    *,
    budget_mode: str,
    daily_budget: Optional[int] = None,
    billing_event: str = "IMPRESSIONS",
    optimization_goal: str = "OFFSITE_CONVERSIONS",
    bid_strategy: str = "LOWEST_COST_WITHOUT_CAP",
    pixel_id: Optional[str] = None,
    conversion_event: Optional[str] = None,
    custom_event_str: Optional[str] = None,
    attribution_spec: Optional[Sequence[Mapping[str, Any]]] = None,
    ad_account: Optional[str] = None,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
) -> Optional[str]:
    """Create an ad set in PAUSED state."""

    payload = build_ad_set_payload(
        name,
        campaign_id,
        targeting,
        budget_mode=budget_mode,
        daily_budget=daily_budget,
        billing_event=billing_event,
        optimization_goal=optimization_goal,
        bid_strategy=bid_strategy,
        pixel_id=pixel_id,
        conversion_event=conversion_event,
        custom_event_str=custom_event_str,
        attribution_spec=attribution_spec,
    )
    payload["access_token"] = meta_http.get_access_token()
    url = f"{meta_http.get_base_url()}/{meta_http.get_ad_account_id(ad_account)}/adsets"
    result = meta_http.request_json(
        "POST",
        url,
        data=meta_http.encode_form_payload(payload),
        timeout=120,
        max_attempts=max_attempts,
        action="creating ad set",
    )
    adset_id = result.get("id") if result else None
    if not adset_id:
        return None
    print(f"  Created ad set: {adset_id} ({name}) [status=PAUSED]")
    return str(adset_id)


def create_adset(*args: Any, **kwargs: Any) -> Optional[str]:
    """Compatibility alias for callers that use ``adset`` without an underscore."""

    return create_ad_set(*args, **kwargs)


def update_entity_status(
    entity_type: str,
    entity_id: str,
    status: str,
    *,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
) -> bool:
    """Update one ad, ad set, or campaign status."""

    normalized_type = entity_type.lower()
    normalized_status = status.upper()
    if normalized_type not in ENTITY_TYPES:
        raise ValueError(f"Unsupported entity type: {entity_type}")
    if normalized_status not in ENTITY_STATUSES:
        raise ValueError(f"Unsupported entity status: {status}")
    result = meta_http.request_json(
        "POST",
        f"{meta_http.get_base_url()}/{entity_id}",
        data={
            "access_token": meta_http.get_access_token(),
            "status": normalized_status,
        },
        timeout=120,
        max_attempts=max_attempts,
        action=f"updating {normalized_type} status",
    )
    return bool(result and (result.get("success") or result.get("id")))


def set_entity_status(*args: Any, **kwargs: Any) -> bool:
    """Compatibility alias for ``update_entity_status``."""

    return update_entity_status(*args, **kwargs)
