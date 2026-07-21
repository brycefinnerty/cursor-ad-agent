"""Thresholds, deterministic classification, and next-test recommendations."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from .common import STATUS_VALUES, ContractError, safe_float


@dataclass(frozen=True)
class Thresholds:
    """Human-selected thresholds used by the deterministic classifier."""

    min_spend: float
    winner_roas: float
    loser_roas: float
    winner_min_purchases: float
    winner_max_cpa: Optional[float] = None
    loser_min_cpa: Optional[float] = None
    frequency_watch_above: Optional[float] = None
    ctr_watch_below: Optional[float] = None

    def as_dict(self) -> Dict[str, Any]:
        return {
            "min_spend": self.min_spend,
            "winner_roas": self.winner_roas,
            "loser_roas": self.loser_roas,
            "winner_min_purchases": self.winner_min_purchases,
            "winner_max_cpa": self.winner_max_cpa,
            "loser_min_cpa": self.loser_min_cpa,
            "frequency_watch_above": self.frequency_watch_above,
            "ctr_watch_below": self.ctr_watch_below,
        }


@dataclass(frozen=True)
class ClassificationSignals:
    """One-pass threshold evaluation used by status, reasons, and citations."""

    spend: float
    purchases: float
    impressions: int
    roas: Any
    cpa: Any
    spend_below_min: bool
    zero_impressions: bool
    roas_winner: bool
    purchases_winner: bool
    cpa_winner: bool
    winner_max_cpa_configured: bool
    winner: bool
    roas_loser: bool
    cpa_loser: bool
    loser_min_cpa_configured: bool
    cpa_loser_uses_spend: bool
    loser: bool


def validate_thresholds(args: argparse.Namespace) -> Thresholds:
    """Validate operator-owned classification thresholds."""

    thresholds = Thresholds(
        min_spend=float(args.min_spend),
        winner_roas=float(args.winner_roas),
        loser_roas=float(args.loser_roas),
        winner_min_purchases=float(args.winner_min_purchases),
        winner_max_cpa=args.winner_max_cpa,
        loser_min_cpa=args.loser_min_cpa,
        frequency_watch_above=args.frequency_watch_above,
        ctr_watch_below=args.ctr_watch_below,
    )
    if thresholds.min_spend <= 0:
        raise ContractError("--min-spend must be greater than zero.")
    if thresholds.loser_roas < 0:
        raise ContractError("--loser-roas cannot be negative.")
    if thresholds.winner_roas <= thresholds.loser_roas:
        raise ContractError("--winner-roas must be greater than --loser-roas.")
    if thresholds.winner_min_purchases < 0:
        raise ContractError("--winner-min-purchases cannot be negative.")
    for flag_name, value in (
        ("--winner-max-cpa", thresholds.winner_max_cpa),
        ("--loser-min-cpa", thresholds.loser_min_cpa),
        ("--frequency-watch-above", thresholds.frequency_watch_above),
        ("--ctr-watch-below", thresholds.ctr_watch_below),
    ):
        if value is not None and value <= 0:
            raise ContractError("{} must be greater than zero.".format(flag_name))
    return thresholds


def threshold_citation(
    metric: str,
    value: Any,
    operator: str,
    threshold_name: str,
    threshold: Any,
) -> Dict[str, Any]:
    """Build a machine-readable primary-window threshold citation."""

    return {
        "window": "primary",
        "metric": metric,
        "value": value,
        "operator": operator,
        "threshold_name": threshold_name,
        "threshold": threshold,
    }


def metric_citation(window: str, metric: str, value: Any) -> Dict[str, Any]:
    """Build a data-only citation."""

    return {"window": window, "metric": metric, "value": value}


def evaluate_thresholds(
    metric: Mapping[str, Any],
    thresholds: Thresholds,
) -> ClassificationSignals:
    """Evaluate every configured threshold once into a signal struct."""

    spend = safe_float(metric.get("spend"))
    purchases = safe_float(metric.get("purchases"))
    impressions = int(metric.get("impressions") or 0)
    roas = metric.get("roas")
    cpa = metric.get("cpa")

    spend_below_min = spend < thresholds.min_spend
    zero_impressions = impressions <= 0

    roas_winner = roas is not None and safe_float(roas) >= thresholds.winner_roas
    purchases_winner = purchases >= thresholds.winner_min_purchases
    winner_max_cpa_configured = thresholds.winner_max_cpa is not None
    cpa_winner = (
        (not winner_max_cpa_configured)
        or (cpa is not None and safe_float(cpa) <= thresholds.winner_max_cpa)
    )
    winner = all((roas_winner, purchases_winner, cpa_winner))

    roas_loser = roas is not None and safe_float(roas) <= thresholds.loser_roas
    loser_min_cpa_configured = thresholds.loser_min_cpa is not None
    cpa_loser = False
    cpa_loser_uses_spend = False
    if loser_min_cpa_configured:
        if cpa is not None:
            cpa_loser = safe_float(cpa) >= thresholds.loser_min_cpa
        elif purchases == 0:
            cpa_loser = spend >= thresholds.loser_min_cpa
            cpa_loser_uses_spend = cpa_loser
    loser = roas_loser or cpa_loser

    return ClassificationSignals(
        spend=spend,
        purchases=purchases,
        impressions=impressions,
        roas=roas,
        cpa=cpa,
        spend_below_min=spend_below_min,
        zero_impressions=zero_impressions,
        roas_winner=roas_winner,
        purchases_winner=purchases_winner,
        cpa_winner=cpa_winner,
        winner_max_cpa_configured=winner_max_cpa_configured,
        winner=winner,
        roas_loser=roas_loser,
        cpa_loser=cpa_loser,
        loser_min_cpa_configured=loser_min_cpa_configured,
        cpa_loser_uses_spend=cpa_loser_uses_spend,
        loser=loser,
    )


def decide_status(signals: ClassificationSignals) -> str:
    """Map evaluated signals to exactly one classifier status."""

    if signals.spend_below_min or signals.zero_impressions:
        return "insufficient-data"
    if signals.winner and signals.loser:
        return "watch"
    if signals.winner:
        return "winner"
    if signals.loser:
        return "loser"
    return "watch"


def reason_lines(
    status: str,
    signals: ClassificationSignals,
    thresholds: Thresholds,
) -> List[str]:
    """Build human-readable status reasons for the decided status."""

    if status == "insufficient-data":
        reasons: List[str] = []
        if signals.spend_below_min:
            reasons.append(
                "spend {} is below min_spend {}".format(signals.spend, thresholds.min_spend)
            )
        if signals.zero_impressions:
            reasons.append("impressions are zero")
        return reasons

    if status == "winner":
        reasons = [
            "roas {} meets winner_roas {}".format(signals.roas, thresholds.winner_roas),
            "purchases {} meet winner_min_purchases {}".format(
                signals.purchases, thresholds.winner_min_purchases
            ),
        ]
        if signals.winner_max_cpa_configured:
            reasons.append(
                "cpa {} meets winner_max_cpa {}".format(
                    signals.cpa, thresholds.winner_max_cpa
                )
            )
        return reasons

    if status == "loser":
        reasons = []
        if signals.roas_loser:
            reasons.append(
                "roas {} meets loser_roas {}".format(signals.roas, thresholds.loser_roas)
            )
        if signals.cpa_loser and signals.loser_min_cpa_configured:
            if signals.cpa_loser_uses_spend:
                reasons.append(
                    "zero purchases after spend {} reached loser_min_cpa {}".format(
                        signals.spend, thresholds.loser_min_cpa
                    )
                )
            else:
                reasons.append(
                    "cpa {} meets loser_min_cpa {}".format(
                        signals.cpa, thresholds.loser_min_cpa
                    )
                )
        return reasons

    # watch
    if signals.winner and signals.loser:
        return ["winner and loser threshold signals conflict"]
    return ["qualified data does not meet all winner rules or any loser rule"]


def citations_for(
    status: str,
    signals: ClassificationSignals,
    thresholds: Thresholds,
    metric: Mapping[str, Any],
) -> List[Dict[str, Any]]:
    """Build structured citations for the decided status from evaluated signals."""

    if status == "insufficient-data":
        citations: List[Dict[str, Any]] = []
        if signals.spend_below_min:
            citations.append(
                threshold_citation(
                    "spend", metric.get("spend"), "<", "min_spend", thresholds.min_spend
                )
            )
        if signals.zero_impressions:
            citations.append(
                {
                    "window": "primary",
                    "metric": "impressions",
                    "value": signals.impressions,
                    "operator": "<=",
                    "threshold_name": "minimum_observed_impressions",
                    "threshold": 0,
                }
            )
        return citations

    winner_citations = [
        threshold_citation(
            "roas", signals.roas, ">=", "winner_roas", thresholds.winner_roas
        ),
        threshold_citation(
            "purchases",
            metric.get("purchases"),
            ">=",
            "winner_min_purchases",
            thresholds.winner_min_purchases,
        ),
    ]
    if signals.winner_max_cpa_configured:
        winner_citations.append(
            threshold_citation(
                "cpa", signals.cpa, "<=", "winner_max_cpa", thresholds.winner_max_cpa
            )
        )

    loser_citations: List[Dict[str, Any]] = []
    if signals.roas_loser:
        loser_citations.append(
            threshold_citation(
                "roas", signals.roas, "<=", "loser_roas", thresholds.loser_roas
            )
        )
    if signals.cpa_loser and signals.loser_min_cpa_configured:
        if signals.cpa_loser_uses_spend:
            loser_citations.append(
                threshold_citation(
                    "spend",
                    metric.get("spend"),
                    ">=",
                    "loser_min_cpa_with_zero_purchases",
                    thresholds.loser_min_cpa,
                )
            )
        else:
            loser_citations.append(
                threshold_citation(
                    "cpa",
                    signals.cpa,
                    ">=",
                    "loser_min_cpa",
                    thresholds.loser_min_cpa,
                )
            )

    if status == "winner":
        return list(winner_citations)
    if status == "loser":
        return list(loser_citations)
    if signals.winner and signals.loser:
        return winner_citations + loser_citations

    watch_citations: List[Dict[str, Any]] = []
    if signals.roas is not None:
        if safe_float(signals.roas) >= thresholds.winner_roas:
            watch_citations.append(
                threshold_citation(
                    "roas",
                    signals.roas,
                    ">=",
                    "winner_roas",
                    thresholds.winner_roas,
                )
            )
        else:
            watch_citations.append(
                threshold_citation(
                    "roas", signals.roas, "<", "winner_roas", thresholds.winner_roas
                )
            )
        if safe_float(signals.roas) > thresholds.loser_roas:
            watch_citations.append(
                threshold_citation(
                    "roas", signals.roas, ">", "loser_roas", thresholds.loser_roas
                )
            )
    if not signals.purchases_winner:
        watch_citations.append(
            threshold_citation(
                "purchases",
                metric.get("purchases"),
                "<",
                "winner_min_purchases",
                thresholds.winner_min_purchases,
            )
        )
    if (
        signals.winner_max_cpa_configured
        and signals.cpa is not None
        and safe_float(signals.cpa) > thresholds.winner_max_cpa
    ):
        watch_citations.append(
            threshold_citation(
                "cpa",
                signals.cpa,
                ">",
                "winner_max_cpa",
                thresholds.winner_max_cpa,
            )
        )
    return watch_citations or [metric_citation("primary", "spend", metric.get("spend"))]


def classify_ad(
    metric: Mapping[str, Any],
    thresholds: Thresholds,
) -> Tuple[str, List[str], List[Dict[str, Any]]]:
    """Assign exactly one deterministic status using only configured thresholds."""

    signals = evaluate_thresholds(metric, thresholds)
    status = decide_status(signals)
    return (
        status,
        reason_lines(status, signals, thresholds),
        citations_for(status, signals, thresholds, metric),
    )


def build_recommendation(
    primary: Mapping[str, Any],
    comparison: Optional[Mapping[str, Any]],
    thresholds: Thresholds,
) -> Dict[str, Any]:
    """Create a read-only next-test recommendation with explicit data citations."""

    status = str(primary["status"])
    citations = [dict(item) for item in primary.get("status_citations", [])]
    if status == "insufficient-data":
        recommendation = (
            "Collect more primary-window data before judging the hypothesis. "
            "For the next test, keep the current control unchanged until the minimum "
            "evidence threshold is met."
        )
    elif status == "winner":
        recommendation = (
            "Use this ad as the control for a separately approved next test. Change one "
            "variable only, such as the hook, proof, or offer framing, so the result is attributable."
        )
    elif status == "loser":
        recommendation = (
            "Design a separately approved next test that changes one hypothesis at a time "
            "(hook, proof, offer, or audience-message fit). This poller will not pause the ad "
            "or create the replacement."
        )
    else:
        recommendation = (
            "Keep this result in observation and run a separately approved one-variable test. "
            "The primary window sits between or conflicts across the selected decision thresholds."
        )

    frequency = primary.get("frequency")
    if (
        status != "insufficient-data"
        and thresholds.frequency_watch_above is not None
        and frequency is not None
        and safe_float(frequency) >= thresholds.frequency_watch_above
    ):
        recommendation += (
            " Frequency crossed the operator's watch threshold, so prioritize a fresh angle "
            "rather than a cosmetic variant."
        )
        citations.append(
            threshold_citation(
                "frequency",
                frequency,
                ">=",
                "frequency_watch_above",
                thresholds.frequency_watch_above,
            )
        )

    ctr = primary.get("ctr")
    if (
        status != "insufficient-data"
        and thresholds.ctr_watch_below is not None
        and ctr is not None
        and safe_float(ctr) <= thresholds.ctr_watch_below
    ):
        recommendation += (
            " CTR is at or below the operator's watch threshold, so make the first "
            "test variable the attention hook."
        )
        citations.append(
            threshold_citation(
                "ctr", ctr, "<=", "ctr_watch_below", thresholds.ctr_watch_below
            )
        )

    if (
        status != "insufficient-data"
        and comparison
        and primary.get("roas") is not None
        and comparison.get("roas") is not None
    ):
        recommendation += (
            " Compare against the secondary window only as directional context because "
            "the two windows may cover different durations."
        )
        citations.extend(
            [
                metric_citation("primary", "roas", primary.get("roas")),
                metric_citation("comparison", "roas", comparison.get("roas")),
            ]
        )

    if not citations:
        citations.append(metric_citation("primary", "spend", primary.get("spend")))
    return {
        "ad_id": primary["ad_id"],
        "ad_name": primary["ad_name"],
        "status": status,
        "recommendation": recommendation,
        "citations": citations,
    }


def status_counts(metrics: Sequence[Mapping[str, Any]]) -> Dict[str, int]:
    """Count only the four allowed status values."""

    counts = {status: 0 for status in STATUS_VALUES}
    for metric in metrics:
        status = metric.get("status")
        if status not in counts:
            raise ContractError("Unexpected classifier status: {!r}.".format(status))
        counts[str(status)] += 1
    return counts
