"""Snapshot assembly, Markdown/JSON reports, and local artifact writes."""

from __future__ import annotations

import fcntl
import json
import os
import tempfile
import uuid
from pathlib import Path
from types import ModuleType
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from .classifier import Thresholds, build_recommendation, classify_ad, status_counts
from .common import display_path, utc_now_iso
from .insights_client import DateWindow, MetaInsightsClient
from .metrics import derive_ad_metrics, summarize_metrics
from .sources import SourceSelection, append_lineage_snapshots


def build_snapshot(
    source: SourceSelection,
    lineage_targets: Mapping[str, Sequence[str]],
    ledger_path: Path,
    account_id: str,
    api_version: str,
    action_type: str,
    primary_window: DateWindow,
    primary_metrics: List[Dict[str, Any]],
    comparison_window: Optional[DateWindow],
    comparison_metrics: Optional[List[Dict[str, Any]]],
    thresholds: Thresholds,
    captured_at: str,
    snapshot_id: str,
) -> Dict[str, Any]:
    """Build the canonical JSON report and history record."""

    comparison_by_id = {
        item["ad_id"]: item for item in (comparison_metrics or [])
    }
    for metric in primary_metrics:
        status, reasons, citations = classify_ad(metric, thresholds)
        metric["status"] = status
        metric["status_reasons"] = reasons
        metric["status_citations"] = citations

    recommendations = [
        build_recommendation(
            metric,
            comparison_by_id.get(metric["ad_id"]),
            thresholds,
        )
        for metric in primary_metrics
    ]
    return {
        "schema_version": 1,
        "snapshot_id": snapshot_id,
        "captured_at": captured_at,
        "read_only": True,
        "read_only_guarantee": (
            "Insights GETs and local append-only writes only; no ad status, budget, "
            "campaign, ad set, creative, or asset mutations."
        ),
        "source": source.as_dict(),
        "lineage": {
            "ledger": display_path(ledger_path),
            "run_ids": list(lineage_targets.keys()),
        },
        "ad_account_id": account_id,
        "api_version": api_version,
        "action_type": action_type,
        "thresholds": thresholds.as_dict(),
        "metric_definitions": {
            "spend": "Meta spend in the ad account currency",
            "revenue": "sum(action_values.value) for the exact configured action_type",
            "purchases": "sum(actions.value) for the exact configured action_type",
            "roas": "revenue / spend",
            "cpa": "spend / purchases",
            "ctr": "clicks / impressions * 100",
            "cpm": "spend / impressions * 1000",
            "frequency": "impressions / reach",
        },
        "status_counts": status_counts(primary_metrics),
        "windows": {
            "primary": {
                "definition": primary_window.as_dict(),
                "summary": summarize_metrics(primary_metrics),
                "ads": primary_metrics,
            },
            "comparison": (
                {
                    "definition": comparison_window.as_dict(),
                    "summary": summarize_metrics(comparison_metrics or []),
                    "ads": comparison_metrics or [],
                }
                if comparison_window
                else None
            ),
        },
        "next_test_recommendations": recommendations,
        "notes": [
            "Statuses are deterministic applications of the recorded operator thresholds.",
            "Comparison-window data is context only and does not change status.",
            "Monetary metrics use the Meta ad account currency; no currency conversion is applied.",
        ],
    }


def markdown_cell(value: Any) -> str:
    """Escape a compact value for a Markdown table cell."""

    if value is None:
        return "n/a"
    return str(value).replace("|", "\\|").replace("\n", " ")


def citation_text(citation: Mapping[str, Any]) -> str:
    """Render one structured data citation."""

    base = "{}.{}={}".format(
        citation.get("window"),
        citation.get("metric"),
        markdown_cell(citation.get("value")),
    )
    if "threshold_name" in citation:
        base += " ({} {} {})".format(
            citation.get("operator"),
            citation.get("threshold_name"),
            markdown_cell(citation.get("threshold")),
        )
    return base


def render_metrics_table(metrics: Sequence[Mapping[str, Any]], include_status: bool) -> List[str]:
    """Render required metrics for one report window."""

    if include_status:
        lines = [
            "| Ad | Status | Spend | Revenue | Purchases | ROAS | CPA | CTR % | CPM | Frequency |",
            "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]
    else:
        lines = [
            "| Ad | Spend | Revenue | Purchases | ROAS | CPA | CTR % | CPM | Frequency |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]
    for metric in metrics:
        ad_label = "{} (`{}`)".format(
            markdown_cell(metric.get("ad_name")), markdown_cell(metric.get("ad_id"))
        )
        values = [
            ad_label,
            markdown_cell(metric.get("spend")),
            markdown_cell(metric.get("revenue")),
            markdown_cell(metric.get("purchases")),
            markdown_cell(metric.get("roas")),
            markdown_cell(metric.get("cpa")),
            markdown_cell(metric.get("ctr")),
            markdown_cell(metric.get("cpm")),
            markdown_cell(metric.get("frequency")),
        ]
        if include_status:
            values.insert(1, markdown_cell(metric.get("status")))
        lines.append("| {} |".format(" | ".join(values)))
    return lines


def render_markdown(snapshot: Mapping[str, Any]) -> str:
    """Render a human-readable report from the canonical JSON snapshot."""

    source = snapshot["source"]
    thresholds = snapshot["thresholds"]
    windows = snapshot["windows"]
    lines = [
        "# Meta performance snapshot",
        "",
        "- Snapshot: `{}`".format(snapshot["snapshot_id"]),
        "- Captured: {}".format(snapshot["captured_at"]),
        "- Source: {} ({})".format(source["type"], source["label"]),
        "- Ad account: `{}`".format(snapshot["ad_account_id"]),
        "- Action type: `{}`".format(snapshot["action_type"]),
        "- Mode: read-only Insights GETs; no delivery, budget, or asset mutations",
        "",
        "## Decision thresholds",
        "",
        "```json",
        json.dumps(thresholds, indent=2, sort_keys=True),
        "```",
        "",
        "## Primary window",
        "",
        "Definition: `{}`".format(
            json.dumps(windows["primary"]["definition"], sort_keys=True)
        ),
        "",
    ]
    lines.extend(render_metrics_table(windows["primary"]["ads"], include_status=True))

    comparison = windows.get("comparison")
    if comparison:
        lines.extend(
            [
                "",
                "## Comparison window",
                "",
                "Definition: `{}`".format(
                    json.dumps(comparison["definition"], sort_keys=True)
                ),
                "",
            ]
        )
        lines.extend(render_metrics_table(comparison["ads"], include_status=False))

    lines.extend(["", "## Next-test recommendations", ""])
    for recommendation in snapshot["next_test_recommendations"]:
        lines.extend(
            [
                "### {} (`{}`)".format(
                    markdown_cell(recommendation["ad_name"]), recommendation["ad_id"]
                ),
                "",
                "**Status:** `{}`".format(recommendation["status"]),
                "",
                recommendation["recommendation"],
                "",
                "**Data citations:** {}".format(
                    "; ".join(
                        "`{}`".format(citation_text(citation))
                        for citation in recommendation["citations"]
                    )
                ),
                "",
            ]
        )

    lines.extend(
        [
            "## Interpretation limits",
            "",
            "- Status comes only from the recorded thresholds and primary-window data.",
            "- The comparison window is directional context; it never changes status.",
            "- Revenue and purchases use the exact configured action type.",
            "- Monetary metrics are in the ad account currency.",
            "- Recommendations are proposals for a separate human-approved test, not automated actions.",
            "",
        ]
    )
    return "\n".join(lines)


def atomic_write_text(path: Path, content: str) -> None:
    """Atomically replace a UTF-8 text file."""

    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=".{}.".format(path.name),
        suffix=".tmp",
        dir=str(path.parent),
    )
    temporary_path = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(content)
        temporary_path.replace(path)
    finally:
        if temporary_path.exists():
            temporary_path.unlink()


def append_jsonl(path: Path, payload: Mapping[str, Any]) -> None:
    """Append one locked, compact JSON line."""

    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    with path.open("a", encoding="utf-8") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        handle.write(line + "\n")
        handle.flush()
        os.fsync(handle.fileno())
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def report_paths(
    output_root: Path,
    captured_at: str,
    snapshot_id: str,
) -> Tuple[Path, Path]:
    """Choose collision-resistant timestamped report paths."""

    timestamp = (
        captured_at.replace("-", "")
        .replace(":", "")
        .replace("+00:00", "Z")
    )
    stem = "{}-{}".format(timestamp, snapshot_id[:8])
    report_dir = output_root / "reports"
    return report_dir / "{}.json".format(stem), report_dir / "{}.md".format(stem)


def write_reports(
    snapshot: Dict[str, Any],
    output_root: Path,
    json_path: Path,
    markdown_path: Path,
) -> None:
    """Write timestamped and latest JSON/Markdown reports."""

    snapshot["artifacts"] = {
        "json_report": display_path(json_path),
        "markdown_report": display_path(markdown_path),
        "history": display_path(output_root / "history.jsonl"),
    }
    json_content = json.dumps(snapshot, indent=2, ensure_ascii=False, sort_keys=True) + "\n"
    markdown_content = render_markdown(snapshot)
    atomic_write_text(json_path, json_content)
    atomic_write_text(markdown_path, markdown_content)
    atomic_write_text(output_root / "latest.json", json_content)
    atomic_write_text(output_root / "latest.md", markdown_content)


def poll_once(
    client: MetaInsightsClient,
    source: SourceSelection,
    lineage_targets: Mapping[str, Sequence[str]],
    lineage_module: ModuleType,
    ledger_path: Path,
    output_root: Path,
    account_id: str,
    api_version: str,
    action_type: str,
    primary_window: DateWindow,
    comparison_window: Optional[DateWindow],
    thresholds: Thresholds,
    captured_at: Optional[str] = None,
    snapshot_id: Optional[str] = None,
) -> Tuple[Dict[str, Any], List[Dict[str, str]]]:
    """Fetch, classify, report, and append one complete snapshot."""

    actual_captured_at = captured_at or utc_now_iso()
    actual_snapshot_id = snapshot_id or str(uuid.uuid4())
    primary_rows = client.fetch_window(account_id, source.ad_ids, primary_window)
    primary_metrics = derive_ad_metrics(
        primary_rows, source.ad_ids, action_type, source.ad_names
    )
    comparison_metrics = None
    if comparison_window:
        comparison_rows = client.fetch_window(
            account_id, source.ad_ids, comparison_window
        )
        comparison_metrics = derive_ad_metrics(
            comparison_rows, source.ad_ids, action_type, source.ad_names
        )

    snapshot = build_snapshot(
        source=source,
        lineage_targets=lineage_targets,
        ledger_path=ledger_path,
        account_id=account_id,
        api_version=api_version,
        action_type=action_type,
        primary_window=primary_window,
        primary_metrics=primary_metrics,
        comparison_window=comparison_window,
        comparison_metrics=comparison_metrics,
        thresholds=thresholds,
        captured_at=actual_captured_at,
        snapshot_id=actual_snapshot_id,
    )
    json_path, markdown_path = report_paths(
        output_root, actual_captured_at, actual_snapshot_id
    )
    write_reports(snapshot, output_root, json_path, markdown_path)
    append_jsonl(output_root / "history.jsonl", snapshot)
    lineage_events = append_lineage_snapshots(
        snapshot, lineage_targets, lineage_module, ledger_path
    )
    return snapshot, lineage_events
