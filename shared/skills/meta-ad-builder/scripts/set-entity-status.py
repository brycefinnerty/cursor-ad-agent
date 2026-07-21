#!/usr/bin/env python3
"""Safely preview or execute a Meta entity status change."""

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import ModuleType
from typing import Any, Dict, Optional, Sequence

from dotenv import load_dotenv

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = Path(__file__).resolve().parents[4]
DEFAULT_LINEAGE_FILE = REPO_ROOT / "outputs/ad-agent/lineage.jsonl"
_SCRIPTS_LIB = REPO_ROOT / "scripts" / "lib"
_ORCHESTRATOR_SCRIPTS = (
    REPO_ROOT / "skills" / "ad-agent-orchestrator" / "scripts"
)
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))
if str(_SCRIPTS_LIB) not in sys.path:
    sys.path.append(str(_SCRIPTS_LIB))
if str(_ORCHESTRATOR_SCRIPTS) not in sys.path:
    sys.path.insert(1, str(_ORCHESTRATOR_SCRIPTS))

import ad_agent_lineage  # noqa: E402
import gate_receipt  # noqa: E402
from lib import meta_api  # noqa: E402

load_dotenv()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Preview a Meta status update by default. Mutations require "
            "--execute; ACTIVE also requires --confirm ACTIVATE."
        )
    )
    parser.add_argument(
        "--entity-type",
        required=True,
        choices=("ad", "adset", "campaign"),
    )
    parser.add_argument("--entity-id", required=True)
    parser.add_argument(
        "--status",
        required=True,
        choices=("ACTIVE", "PAUSED", "ARCHIVED"),
    )
    parser.add_argument(
        "--execute",
        action="store_true",
        help="Make the status mutation (default is dry-run)",
    )
    parser.add_argument(
        "--confirm",
        help="ACTIVE requires the exact value ACTIVATE",
    )
    parser.add_argument(
        "--run-id",
        help="Existing ad-agent lineage run ID (required to append ad.activated)",
    )
    parser.add_argument(
        "--gate-receipt-id",
        help=(
            "Approved G9 receipt required for orchestrated ACTIVE execution; "
            "verified before Meta is called"
        ),
    )
    parser.add_argument(
        "--lineage-file",
        type=Path,
        help="Lineage JSONL path (default outputs/ad-agent/lineage.jsonl)",
    )
    return parser


def resolve_lineage_file(path: Optional[Path]) -> Path:
    if path is None:
        return DEFAULT_LINEAGE_FILE
    expanded = path.expanduser()
    return expanded if expanded.is_absolute() else REPO_ROOT / expanded


def verify_activation_gate(args: argparse.Namespace) -> Dict[str, str]:
    """Verify the current approved G9 receipt for an orchestrated activation."""

    return gate_receipt.verify_approved_receipt(
        REPO_ROOT,
        args.run_id,
        "G9",
        args.gate_receipt_id,
    )


def lineage_event_data(
    args: argparse.Namespace,
    success: bool,
    verified_receipt: Dict[str, str],
) -> Dict[str, Any]:
    """Build one ``ad.activated`` event payload for a successful activation."""

    data: Dict[str, Any] = {
        "schema_version": 1,
        "activation_gate_receipt_id": verified_receipt["receipt_id"],
        "entity_changes": [{
            "entity_type": args.entity_type,
            "entity_id": args.entity_id,
            "requested_status": args.status,
            "success": success,
        }],
        "hierarchy_reviewed": True,
        "budget_review_scope_path": verified_receipt["scope_file"],
    }
    return data


def append_activation_lineage(
    lineage_module: ModuleType,
    run_id: str,
    args: argparse.Namespace,
    lineage_file: Path,
    verified_receipt: Dict[str, str],
) -> Dict[str, str]:
    """Append one ad.activated event and return a compact event record."""

    event = lineage_module.append_event(
        run_id,
        "ad.activated",
        lineage_event_data(args, success=True, verified_receipt=verified_receipt),
        lineage_file,
    )
    return {
        "event_id": str(event.get("event_id", "")),
        "entity_id": args.entity_id,
    }


def build_result(args: argparse.Namespace) -> Dict[str, Any]:
    lineage_file = resolve_lineage_file(args.lineage_file)
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "dry_run": not args.execute,
        "entity_type": args.entity_type,
        "entity_id": args.entity_id,
        "requested_status": args.status,
        "executed": False,
        "success": None,
        "lineage": {
            "run_id": args.run_id,
            "file": str(lineage_file) if args.run_id else None,
            "state": "pending",
        },
        "gate_receipt": {
            "required": bool(
                args.execute and args.status == "ACTIVE" and args.run_id
            ),
            "receipt_id": args.gate_receipt_id,
            "state": "pending",
        },
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.entity_id.strip():
        parser.error("--entity-id cannot be empty")
    if args.lineage_file and not args.run_id:
        parser.error("--lineage-file requires --run-id")
    if args.gate_receipt_id and not args.run_id:
        parser.error("--gate-receipt-id requires --run-id")
    if args.execute and args.status == "ACTIVE" and args.confirm != "ACTIVATE":
        parser.error("ACTIVE requires exact --confirm ACTIVATE")
    if (
        args.execute
        and args.status == "ACTIVE"
        and args.run_id
        and not args.gate_receipt_id
    ):
        parser.error(
            "Orchestrated ACTIVE execution requires --gate-receipt-id"
        )

    result = build_result(args)
    lineage_file = resolve_lineage_file(args.lineage_file)
    if not args.execute:
        result["lineage"]["state"] = "skipped_dry_run"
        result["gate_receipt"]["state"] = "not_checked_dry_run"
        result["message"] = (
            "DRY RUN: no API call made. Re-run with --execute to mutate status."
        )
        if args.status == "ACTIVE":
            result["message"] += " ACTIVE will also require --confirm ACTIVATE."
        print(json.dumps(result, indent=2))
        return 0

    verified_receipt: Optional[Dict[str, str]] = None
    if args.status == "ACTIVE" and args.run_id:
        try:
            verified_receipt = verify_activation_gate(args)
        except (gate_receipt.GateContractError, OSError) as exc:
            result["gate_receipt"].update({
                "state": "failed",
                "error": str(exc),
            })
            print(
                "error: G9 receipt verification failed: {}".format(exc),
                file=sys.stderr,
            )
            return 2
        result["gate_receipt"].update({
            "state": "verified",
            "gate_id": verified_receipt["gate_id"],
            "scope_file": verified_receipt["scope_file"],
            "scope_sha256": verified_receipt["scope_sha256"],
        })
    else:
        result["gate_receipt"]["state"] = "standalone_not_required"

    meta_api.get_access_token()
    success = meta_api.update_entity_status(
        args.entity_type,
        args.entity_id,
        args.status,
    )
    result.update({
        "executed": True,
        "success": success,
        "message": (
            f"{args.entity_type} {args.entity_id} updated to {args.status}"
            if success
            else "Meta rejected the status update"
        ),
    })

    lineage_failed = False
    if success and args.status == "ACTIVE" and args.run_id:
        try:
            event_record = append_activation_lineage(
                ad_agent_lineage,
                args.run_id,
                args,
                lineage_file,
                verified_receipt,
            )
            result["lineage"].update({
                "state": "appended",
                "event": event_record,
            })
        except (OSError, RuntimeError, TypeError, ValueError) as exc:
            lineage_failed = True
            result["message"] = (
                "Activation may have succeeded; reconcile before retry. "
                "Do not resend or roll back automatically."
            )
            result["reconciliation_required"] = True
            result["lineage"].update({
                "state": "failed",
                "error": str(exc),
            })
    elif args.run_id and args.status == "ACTIVE" and not success:
        result["lineage"]["state"] = "skipped_unsuccessful"
    elif args.run_id and args.status != "ACTIVE":
        result["lineage"]["state"] = "skipped_not_active"
    elif args.status == "ACTIVE":
        result["lineage"]["state"] = "skipped_no_run_id"
    else:
        result["lineage"]["state"] = "skipped_no_run_id"

    print(json.dumps(result, indent=2))
    if lineage_failed:
        print(
            "ERROR: activation may have succeeded; reconcile before retry. "
            "Do not resend or roll back automatically.",
            file=sys.stderr,
        )
        return 2
    return 0 if success else 1


if __name__ == "__main__":
    raise SystemExit(main())
