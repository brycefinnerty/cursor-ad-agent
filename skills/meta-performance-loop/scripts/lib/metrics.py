"""Derive and summarize Meta Insights metrics."""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Sequence

from .common import normalize_ad_id, rounded, safe_float


def action_total(items: Any, action_type: str) -> float:
    """Sum the exact configured action type from a Meta action array."""

    if not isinstance(items, list):
        return 0.0
    return sum(
        safe_float(item.get("value"))
        for item in items
        if isinstance(item, Mapping) and item.get("action_type") == action_type
    )


def derive_ad_metrics(
    rows: Sequence[Mapping[str, Any]],
    ad_ids: Sequence[str],
    action_type: str,
    fallback_names: Mapping[str, str],
) -> List[Dict[str, Any]]:
    """Aggregate raw rows by ad ID and derive all required metrics."""

    selected = set(ad_ids)
    accumulators: Dict[str, Dict[str, Any]] = {
        identifier: {
            "ad_id": identifier,
            "ad_name": fallback_names.get(identifier, ""),
            "campaign_id": "",
            "campaign_name": "",
            "adset_id": "",
            "adset_name": "",
            "spend": 0.0,
            "revenue": 0.0,
            "purchases": 0.0,
            "impressions": 0.0,
            "reach": 0.0,
            "clicks": 0.0,
            "frequency_weight": 0.0,
            "frequency_weight_impressions": 0.0,
            "date_start": None,
            "date_stop": None,
        }
        for identifier in ad_ids
    }

    for row in rows:
        identifier = normalize_ad_id(row.get("ad_id"))
        if not identifier or identifier not in selected:
            continue
        item = accumulators[identifier]
        for key in ("ad_name", "campaign_id", "campaign_name", "adset_id", "adset_name"):
            value = row.get(key)
            if value is not None and str(value).strip() and not item[key]:
                item[key] = str(value).strip()
        item["spend"] += safe_float(row.get("spend"))
        item["revenue"] += action_total(row.get("action_values"), action_type)
        item["purchases"] += action_total(row.get("actions"), action_type)
        impressions = safe_float(row.get("impressions"))
        item["impressions"] += impressions
        item["reach"] += safe_float(row.get("reach"))
        item["clicks"] += safe_float(row.get("clicks"))
        frequency = safe_float(row.get("frequency"))
        if frequency > 0 and impressions > 0:
            item["frequency_weight"] += frequency * impressions
            item["frequency_weight_impressions"] += impressions
        row_start = row.get("date_start")
        row_stop = row.get("date_stop")
        if row_start and (item["date_start"] is None or str(row_start) < item["date_start"]):
            item["date_start"] = str(row_start)
        if row_stop and (item["date_stop"] is None or str(row_stop) > item["date_stop"]):
            item["date_stop"] = str(row_stop)

    metrics: List[Dict[str, Any]] = []
    for identifier in ad_ids:
        item = accumulators[identifier]
        spend = item["spend"]
        revenue = item["revenue"]
        purchases = item["purchases"]
        impressions = item["impressions"]
        reach = item["reach"]
        clicks = item["clicks"]
        roas = revenue / spend if spend > 0 else None
        cpa = spend / purchases if purchases > 0 else None
        ctr = clicks / impressions * 100.0 if impressions > 0 else None
        cpm = spend / impressions * 1000.0 if impressions > 0 else None
        if reach > 0:
            frequency = impressions / reach
        elif item["frequency_weight_impressions"] > 0:
            frequency = item["frequency_weight"] / item["frequency_weight_impressions"]
        else:
            frequency = None
        metrics.append(
            {
                "ad_id": identifier,
                "ad_name": item["ad_name"] or "(name unavailable)",
                "campaign_id": item["campaign_id"] or None,
                "campaign_name": item["campaign_name"] or None,
                "adset_id": item["adset_id"] or None,
                "adset_name": item["adset_name"] or None,
                "date_start": item["date_start"],
                "date_stop": item["date_stop"],
                "spend": rounded(spend),
                "revenue": rounded(revenue),
                "purchases": rounded(purchases),
                "roas": rounded(roas),
                "cpa": rounded(cpa),
                "ctr": rounded(ctr),
                "cpm": rounded(cpm),
                "frequency": rounded(frequency),
                "impressions": int(round(impressions)),
                "reach": int(round(reach)),
                "clicks": int(round(clicks)),
            }
        )
    return metrics


def summarize_metrics(metrics: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    """Compute a portfolio summary without averaging per-ad ratios."""

    spend = sum(safe_float(item.get("spend")) for item in metrics)
    revenue = sum(safe_float(item.get("revenue")) for item in metrics)
    purchases = sum(safe_float(item.get("purchases")) for item in metrics)
    impressions = sum(safe_float(item.get("impressions")) for item in metrics)
    reach = sum(safe_float(item.get("reach")) for item in metrics)
    clicks = sum(safe_float(item.get("clicks")) for item in metrics)
    return {
        "ads": len(metrics),
        "spend": rounded(spend),
        "revenue": rounded(revenue),
        "purchases": rounded(purchases),
        "roas": rounded(revenue / spend if spend > 0 else None),
        "cpa": rounded(spend / purchases if purchases > 0 else None),
        "ctr": rounded(clicks / impressions * 100.0 if impressions > 0 else None),
        "cpm": rounded(spend / impressions * 1000.0 if impressions > 0 else None),
        "frequency": rounded(impressions / reach if reach > 0 else None),
        "impressions": int(round(impressions)),
        "reach": int(round(reach)),
        "clicks": int(round(clicks)),
    }
