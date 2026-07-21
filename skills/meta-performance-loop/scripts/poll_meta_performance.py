#!/usr/bin/env python3
"""Read-only Meta ad performance polling with append-only lineage snapshots."""

from __future__ import annotations

import argparse
import fcntl
import os
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from types import ModuleType
from typing import Iterable, Optional, Sequence

from dotenv import load_dotenv

from lib.classifier import Thresholds, classify_ad, validate_thresholds
from lib.common import (
    ACTION_TYPE_RE,
    AD_ID_RE,
    API_VERSION_RE,
    DEFAULT_API_VERSION,
    DEFAULT_LEDGER_PATH,
    DEFAULT_OUTPUT_ROOT,
    REPO_ROOT,
    STATUS_VALUES,
    ContractError,
    MetaApiError,
    display_path,
    sanitize_message,
)
from lib.insights_client import DateWindow, MetaInsightsClient, build_window
from lib.metrics import derive_ad_metrics
from lib.report import poll_once
from lib.sources import (
    SourceSelection,
    ad_agent_lineage,
    load_deployment_source,
    load_explicit_source,
    load_lineage_module,
    load_lineage_source,
    resolve_lineage_targets,
)

# Re-exports used by offline tests and callers that import this module.
__all__ = [
    "ContractError",
    "DateWindow",
    "MetaApiError",
    "MetaInsightsClient",
    "STATUS_VALUES",
    "SourceSelection",
    "Thresholds",
    "ad_agent_lineage",
    "classify_ad",
    "derive_ad_metrics",
    "load_deployment_source",
    "load_explicit_source",
    "load_lineage_module",
    "load_lineage_source",
    "poll_once",
    "resolve_lineage_targets",
]


@contextmanager
def output_lock(output_root: Path) -> Iterable[None]:
    """Prevent overlapping one-shot or foreground watch runs."""

    output_root.mkdir(parents=True, exist_ok=True)
    lock_path = output_root / ".poll.lock"
    with lock_path.open("a+", encoding="utf-8") as handle:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ContractError(
                "Another meta-performance-loop process holds {}.".format(
                    display_path(lock_path)
                )
            ) from exc
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def normalize_account_id(value: Optional[str]) -> str:
    """Normalize a Meta account ID to the act_ form."""

    if not value:
        raise ContractError("--ad-account or META_AD_ACCOUNT_ID is required.")
    candidate = value.strip()
    numeric = candidate[4:] if candidate.startswith("act_") else candidate
    if not AD_ID_RE.fullmatch(numeric):
        raise ContractError("Meta ad account ID must contain digits only.")
    return "act_{}".format(numeric)


def load_environment(env_file: Optional[Path]) -> None:
    """Load credentials without overriding already-exported environment values."""

    if env_file:
        if not env_file.is_file():
            raise ContractError("--env-file does not exist: {}.".format(display_path(env_file)))
        load_dotenv(dotenv_path=env_file, override=False)
    else:
        default_env = REPO_ROOT / ".env"
        if default_env.is_file():
            load_dotenv(dotenv_path=default_env, override=False)


def resolve_source(
    args: argparse.Namespace,
    lineage_module: ModuleType,
    ledger_path: Path,
) -> SourceSelection:
    """Resolve the CLI's mutually exclusive source mode."""

    if args.deployment_results:
        return load_deployment_source(args.deployment_results)
    if args.ad_id:
        return load_explicit_source(args.ad_id)
    if args.run_id:
        return load_lineage_source(args.run_id, lineage_module, ledger_path)
    raise ContractError("Choose one ad ID source.")


def build_parser() -> argparse.ArgumentParser:
    """Build the single polling CLI."""

    parser = argparse.ArgumentParser(
        description=(
            "Poll Meta ad performance read-only, write Markdown/JSON reports, "
            "append history.jsonl, and append lineage performance.snapshot events."
        )
    )
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument(
        "--deployment-results",
        type=Path,
        help="Path to meta-ad-builder deployment_results.json",
    )
    source.add_argument(
        "--ad-id",
        action="append",
        help="Explicit numeric Meta ad ID; repeat or comma-separate",
    )
    source.add_argument(
        "--run-id",
        help="Resolve ad IDs from ad.deployed events for this lineage run",
    )

    parser.add_argument(
        "--lineage-run-id",
        help=(
            "Existing run to receive snapshots for deployment/explicit sources; "
            "otherwise associations are inferred from ad.deployed events"
        ),
    )
    parser.add_argument(
        "--ledger",
        type=Path,
        default=DEFAULT_LEDGER_PATH,
        help="Append-only lineage JSONL path",
    )
    parser.add_argument(
        "--ad-account",
        help="Meta ad account ID, with or without act_ (fallback META_AD_ACCOUNT_ID)",
    )
    parser.add_argument(
        "--action-type",
        default="purchase",
        help="Exact actions/action_values action_type used for purchases and revenue",
    )
    parser.add_argument(
        "--api-version",
        help="Meta Graph API version (fallback META_API_VERSION, then v23.0)",
    )
    parser.add_argument(
        "--env-file",
        type=Path,
        help="dotenv file (default: repository .env); token is never accepted as a CLI flag",
    )

    parser.add_argument(
        "--primary-window",
        help="Meta date_preset for classification (default last_7d)",
    )
    parser.add_argument("--primary-since", help="Primary explicit start, YYYY-MM-DD")
    parser.add_argument("--primary-until", help="Primary explicit end, YYYY-MM-DD")
    parser.add_argument(
        "--comparison-window",
        help="Meta date_preset for context (default yesterday)",
    )
    parser.add_argument("--comparison-since", help="Comparison explicit start, YYYY-MM-DD")
    parser.add_argument("--comparison-until", help="Comparison explicit end, YYYY-MM-DD")
    parser.add_argument(
        "--no-comparison",
        action="store_true",
        help="Skip the secondary context window",
    )

    parser.add_argument(
        "--min-spend",
        type=float,
        required=True,
        help="Minimum primary-window spend before a decision status",
    )
    parser.add_argument(
        "--winner-roas",
        type=float,
        required=True,
        help="Inclusive primary-window winner ROAS threshold",
    )
    parser.add_argument(
        "--loser-roas",
        type=float,
        required=True,
        help="Inclusive primary-window loser ROAS threshold",
    )
    parser.add_argument(
        "--winner-min-purchases",
        type=float,
        required=True,
        help="Minimum purchases required for winner status",
    )
    parser.add_argument(
        "--winner-max-cpa",
        type=float,
        help="Optional inclusive maximum CPA required for winner status",
    )
    parser.add_argument(
        "--loser-min-cpa",
        type=float,
        help="Optional inclusive CPA loser threshold",
    )
    parser.add_argument(
        "--frequency-watch-above",
        type=float,
        help="Optional frequency threshold used in cited recommendations",
    )
    parser.add_argument(
        "--ctr-watch-below",
        type=float,
        help="Optional CTR-percent threshold used in cited recommendations",
    )

    parser.add_argument(
        "--output-root",
        type=Path,
        default=DEFAULT_OUTPUT_ROOT,
        help="Report root; default outputs/meta-performance",
    )
    parser.add_argument(
        "--watch-iterations",
        type=int,
        default=1,
        help="Finite foreground polls; 1 is a one-shot run",
    )
    parser.add_argument(
        "--interval-seconds",
        type=float,
        default=300.0,
        help="Foreground wait between watch iterations",
    )
    parser.add_argument(
        "--request-timeout",
        type=float,
        default=30.0,
        help="Per-request timeout in seconds",
    )
    parser.add_argument(
        "--max-retries",
        type=int,
        default=3,
        help="Bounded attempts for rate limits, transient API errors, and 5xx",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=50,
        help="Ad IDs per account-insights request (1-100)",
    )
    return parser


def validate_runtime_options(args: argparse.Namespace) -> None:
    """Validate finite watch and action configuration before any API call."""

    if args.watch_iterations < 1:
        raise ContractError("--watch-iterations must be at least 1; infinite mode is not supported.")
    if args.interval_seconds < 0:
        raise ContractError("--interval-seconds cannot be negative.")
    if not ACTION_TYPE_RE.fullmatch(args.action_type):
        raise ContractError("--action-type contains unsupported characters.")
    if args.no_comparison and (
        args.comparison_window or args.comparison_since or args.comparison_until
    ):
        raise ContractError("--no-comparison cannot be combined with comparison-window flags.")


def run(args: argparse.Namespace) -> int:
    """Execute one finite read-only polling run."""

    validate_runtime_options(args)
    thresholds = validate_thresholds(args)
    primary_window = build_window(
        "primary",
        args.primary_window,
        args.primary_since,
        args.primary_until,
        "last_7d",
    )
    comparison_window = None
    if not args.no_comparison:
        comparison_window = build_window(
            "comparison",
            args.comparison_window,
            args.comparison_since,
            args.comparison_until,
            "yesterday",
        )

    lineage_module = load_lineage_module()
    source = resolve_source(args, lineage_module, args.ledger)
    lineage_targets = resolve_lineage_targets(
        source,
        args.lineage_run_id,
        lineage_module,
        args.ledger,
    )

    load_environment(args.env_file)
    access_token = os.getenv("META_ACCESS_TOKEN")
    if not access_token:
        raise ContractError("META_ACCESS_TOKEN is required in the environment or dotenv file.")
    account_id = normalize_account_id(args.ad_account or os.getenv("META_AD_ACCOUNT_ID"))
    api_version = args.api_version or os.getenv("META_API_VERSION") or DEFAULT_API_VERSION
    if not API_VERSION_RE.fullmatch(api_version):
        raise ContractError("--api-version/META_API_VERSION must look like v23.0.")

    client = MetaInsightsClient(
        access_token=access_token,
        api_version=api_version,
        timeout_seconds=args.request_timeout,
        max_retries=args.max_retries,
        batch_size=args.batch_size,
    )
    with output_lock(args.output_root):
        for iteration in range(1, args.watch_iterations + 1):
            snapshot, events = poll_once(
                client=client,
                source=source,
                lineage_targets=lineage_targets,
                lineage_module=lineage_module,
                ledger_path=args.ledger,
                output_root=args.output_root,
                account_id=account_id,
                api_version=api_version,
                action_type=args.action_type,
                primary_window=primary_window,
                comparison_window=comparison_window,
                thresholds=thresholds,
            )
            counts = snapshot["status_counts"]
            print(
                "snapshot {} ({}/{}): {} ad(s); insufficient-data={}, winner={}, "
                "loser={}, watch={}".format(
                    snapshot["snapshot_id"],
                    iteration,
                    args.watch_iterations,
                    len(source.ad_ids),
                    counts["insufficient-data"],
                    counts["winner"],
                    counts["loser"],
                    counts["watch"],
                )
            )
            print("  JSON: {}".format(snapshot["artifacts"]["json_report"]))
            print("  Markdown: {}".format(snapshot["artifacts"]["markdown_report"]))
            print(
                "  Lineage events: {}".format(
                    ", ".join(
                        "{}:{}".format(item["run_id"], item["event_id"])
                        for item in events
                    )
                )
            )
            if iteration < args.watch_iterations:
                time.sleep(args.interval_seconds)
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI entry point."""

    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return run(args)
    except MetaApiError as exc:
        print("error: {}".format(exc), file=sys.stderr)
        return 3
    except (ContractError, OSError) as exc:
        print("error: {}".format(sanitize_message(exc)), file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("interrupted: foreground watch stopped; no Meta mutations were made.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
