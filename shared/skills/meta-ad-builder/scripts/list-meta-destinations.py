#!/usr/bin/env python3
"""List Meta ad accounts, campaigns, and ad sets without mutating anything."""

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional, Sequence

from dotenv import load_dotenv

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from lib import meta_api  # noqa: E402

load_dotenv()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Read-only Meta destination discovery"
    )
    parser.add_argument(
        "--ad-account",
        help="Account to inspect (default: META_AD_ACCOUNT_ID)",
    )
    parser.add_argument(
        "--campaign-id",
        help="Limit ad-set listing to one campaign",
    )
    parser.add_argument(
        "--accounts-only",
        action="store_true",
        help="List accessible ad accounts without campaign/ad-set calls",
    )
    parser.add_argument(
        "--include-archived",
        action="store_true",
        help="Do not filter campaigns/ad sets to ACTIVE and PAUSED",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=100,
        help="Maximum rows per entity type (default: 100)",
    )
    parser.add_argument("--output", type=Path, help="Optional JSON output path")
    return parser


def write_output(path: Path, payload: Dict[str, Any]) -> None:
    destination = path.expanduser()
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.limit <= 0:
        parser.error("--limit must be positive")

    meta_api.get_access_token()
    campaign_statuses = None if args.include_archived else ("ACTIVE", "PAUSED")
    adset_statuses = (
        None
        if args.include_archived
        else ("ACTIVE", "PAUSED", "CAMPAIGN_PAUSED")
    )
    accounts = meta_api.list_ad_accounts(limit=args.limit)
    raw_account = args.ad_account or os.getenv("META_AD_ACCOUNT_ID")
    selected_account = (
        meta_api.normalize_ad_account_id(raw_account)
        if raw_account
        else None
    )

    campaigns = []
    adsets = []
    note = None
    if not args.accounts_only:
        if selected_account:
            campaigns = meta_api.list_campaigns(
                ad_account=selected_account,
                statuses=campaign_statuses,
                limit=args.limit,
            )
        if args.campaign_id:
            adsets = meta_api.list_ad_sets(
                campaign_id=args.campaign_id,
                statuses=adset_statuses,
                limit=args.limit,
            )
        elif selected_account:
            adsets = meta_api.list_ad_sets(
                ad_account=selected_account,
                statuses=adset_statuses,
                limit=args.limit,
            )
        else:
            note = (
                "Accounts listed only. Pass --ad-account to inspect its "
                "campaigns and ad sets."
            )

    payload: Dict[str, Any] = {
        "read_only": True,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "selected_ad_account_id": selected_account,
        "campaign_filter_id": args.campaign_id,
        "accounts": accounts,
        "campaigns": campaigns,
        "adsets": adsets,
    }
    if note:
        payload["note"] = note

    rendered = json.dumps(payload, indent=2, ensure_ascii=False)
    print(rendered)
    if args.output:
        write_output(args.output, payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
