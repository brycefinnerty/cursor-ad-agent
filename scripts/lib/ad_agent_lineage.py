#!/usr/bin/env python3
"""Append-only lineage ledger for the end-to-end ad agent.

The ledger intentionally stores IDs, paths, prompts/hypotheses, and metrics but
never credentials. Every lifecycle component can append an event without
owning a database or rewriting another component's output.
"""

from __future__ import annotations

import argparse
import fcntl
import json
import re
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from public_data import validate_public_data

DEFAULT_LEDGER = Path("outputs/ad-agent/lineage.jsonl")
DEFAULT_RUNS_DIR = Path("outputs/ad-agent/runs")
RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
EVENT_TYPES = {
    "run.created",
    "research.completed",
    "concept.created",
    "asset.generated",
    "copy.approved",
    "ad.deployed",
    "ad.activated",
    "performance.snapshot",
    "recommendation.created",
    "run.completed",
}


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def slugify(value: str, max_len: int = 48) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return (slug[:max_len] or "ad-run").strip("-")


def make_run_id(product: str) -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    return f"{stamp}-{slugify(product)}"


def validate_run_id(run_id: str) -> str:
    candidate = run_id.strip()
    if not RUN_ID_RE.fullmatch(candidate) or candidate in {".", ".."}:
        raise ValueError(
            "Run ID must use 1-128 letters, numbers, dots, underscores, or hyphens."
        )
    return candidate


def manifest_path_for_run(run_id: str, runs_dir: Path) -> Path:
    validated = validate_run_id(run_id)
    runs_root = runs_dir.resolve()
    destination = (runs_root / f"{validated}.json").resolve()
    if destination.parent != runs_root:
        raise ValueError("Run ID resolves outside the runs directory.")
    return destination


def append_event(
    run_id: str,
    event_type: str,
    data: dict[str, Any],
    ledger_path: Path = DEFAULT_LEDGER,
) -> dict[str, Any]:
    if event_type not in EVENT_TYPES:
        raise ValueError(f"Unsupported event type: {event_type}")
    if not run_id.strip():
        raise ValueError("run_id is required")
    run_id = validate_run_id(run_id)
    if not isinstance(data, dict):
        raise TypeError("event data must be a JSON object")
    validate_public_data(data, "event.data")

    event = {
        "event_id": str(uuid.uuid4()),
        "run_id": run_id,
        "event_type": event_type,
        "recorded_at": utcnow(),
        "data": data,
    }
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    with ledger_path.open("a", encoding="utf-8") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        handle.write(json.dumps(event, separators=(",", ":")) + "\n")
        handle.flush()
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    return event


def read_events(
    ledger_path: Path = DEFAULT_LEDGER,
    run_id: str | None = None,
) -> list[dict[str, Any]]:
    if not ledger_path.exists():
        return []
    events: list[dict[str, Any]] = []
    for line_number, raw in enumerate(
        ledger_path.read_text(encoding="utf-8").splitlines(), 1
    ):
        if not raw.strip():
            continue
        try:
            event = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError(
                f"Invalid JSON in {ledger_path} line {line_number}: {exc}"
            ) from exc
        if run_id is None or event.get("run_id") == run_id:
            events.append(event)
    return events


def compile_run(events: list[dict[str, Any]]) -> dict[str, Any]:
    if not events:
        return {}
    run_id = events[0]["run_id"]
    created = next(
        (event for event in events if event["event_type"] == "run.created"), None
    )
    grouped: dict[str, list[dict[str, Any]]] = {}
    for event in events:
        grouped.setdefault(event["event_type"], []).append(event)
    return {
        "run_id": run_id,
        "created_at": created["recorded_at"] if created else events[0]["recorded_at"],
        "updated_at": events[-1]["recorded_at"],
        "run": (created or {}).get("data", {}),
        "research": grouped.get("research.completed", []),
        "concepts": grouped.get("concept.created", []),
        "assets": grouped.get("asset.generated", []),
        "copy": grouped.get("copy.approved", []),
        "ads": grouped.get("ad.deployed", []),
        "activations": grouped.get("ad.activated", []),
        "performance": grouped.get("performance.snapshot", []),
        "recommendations": grouped.get("recommendation.created", []),
        "completed": bool(grouped.get("run.completed")),
        "events": events,
    }


def write_manifest(
    run_id: str,
    ledger_path: Path = DEFAULT_LEDGER,
    runs_dir: Path = DEFAULT_RUNS_DIR,
) -> Path:
    events = read_events(ledger_path, run_id)
    if not events:
        raise ValueError(f"No events found for run_id={run_id}")
    manifest = compile_run(events)
    validate_public_data(manifest, "manifest")
    runs_dir.mkdir(parents=True, exist_ok=True)
    destination = manifest_path_for_run(run_id, runs_dir)
    temporary = destination.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    temporary.replace(destination)
    return destination


def load_data(data_json: str | None, data_file: Path | None) -> dict[str, Any]:
    if data_json and data_file:
        raise ValueError("Use either --data or --data-file, not both")
    if data_file:
        value = json.loads(data_file.read_text(encoding="utf-8"))
    elif data_json:
        value = json.loads(data_json)
    else:
        value = {}
    if not isinstance(value, dict):
        raise ValueError("Event data must be a JSON object")
    return value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Manage the ad-agent lineage ledger")
    parser.add_argument("--ledger", type=Path, default=DEFAULT_LEDGER)
    parser.add_argument("--runs-dir", type=Path, default=DEFAULT_RUNS_DIR)
    subparsers = parser.add_subparsers(dest="command", required=True)

    init_parser = subparsers.add_parser("init", help="Create a new ad-agent run")
    init_parser.add_argument("--product", required=True)
    init_parser.add_argument("--objective", required=True)
    init_parser.add_argument("--ad-account")
    init_parser.add_argument("--adset-id")
    init_parser.add_argument("--hypothesis")
    init_parser.add_argument("--source-report")
    init_parser.add_argument("--run-id")

    event_parser = subparsers.add_parser("event", help="Append a lifecycle event")
    event_parser.add_argument("--run-id", required=True)
    event_parser.add_argument("--type", required=True, choices=sorted(EVENT_TYPES))
    event_parser.add_argument("--data", help="Inline JSON object")
    event_parser.add_argument("--data-file", type=Path)

    show_parser = subparsers.add_parser("show", help="Show ledger events or one run")
    show_parser.add_argument("--run-id")

    manifest_parser = subparsers.add_parser(
        "manifest", help="Compile one run into a JSON manifest"
    )
    manifest_parser.add_argument("--run-id", required=True)
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    try:
        if args.command == "init":
            run_id = args.run_id or make_run_id(args.product)
            data = {
                "product": args.product,
                "objective": args.objective,
                "ad_account_id": args.ad_account,
                "adset_id": args.adset_id,
                "hypothesis": args.hypothesis,
                "source_report": args.source_report,
            }
            data = {key: value for key, value in data.items() if value is not None}
            event = append_event(run_id, "run.created", data, args.ledger)
            manifest_path = write_manifest(
                run_id, args.ledger, args.runs_dir
            )
            print(
                json.dumps(
                    {
                        "run_id": run_id,
                        "event_id": event["event_id"],
                        "manifest": str(manifest_path),
                    }
                )
            )
            return 0
        if args.command == "event":
            data = load_data(args.data, args.data_file)
            event = append_event(args.run_id, args.type, data, args.ledger)
            manifest_path = write_manifest(
                args.run_id, args.ledger, args.runs_dir
            )
            print(
                json.dumps(
                    {
                        "event_id": event["event_id"],
                        "manifest": str(manifest_path),
                    }
                )
            )
            return 0
        if args.command == "show":
            events = read_events(args.ledger, args.run_id)
            output: Any = compile_run(events) if args.run_id else events
            print(json.dumps(output, indent=2))
            return 0
        if args.command == "manifest":
            path = write_manifest(args.run_id, args.ledger, args.runs_dir)
            print(path)
            return 0
    except (OSError, TypeError, ValueError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
