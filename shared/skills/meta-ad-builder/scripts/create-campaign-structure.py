#!/usr/bin/env python3
"""Create an explicitly configured PAUSED Meta campaign and/or ad set."""

import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from dotenv import load_dotenv

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from lib import meta_api  # noqa: E402

load_dotenv()

OBJECTIVES = ("OUTCOME_SALES", "OUTCOME_LEADS", "OUTCOME_TRAFFIC")
OPTIMIZATION_GOALS = (
    "OFFSITE_CONVERSIONS",
    "LANDING_PAGE_VIEWS",
    "LINK_CLICKS",
    "IMPRESSIONS",
    "REACH",
    "LEAD_GENERATION",
)
CONVERSION_EVENTS = (
    "PURCHASE",
    "ADD_TO_CART",
    "INITIATE_CHECKOUT",
    "COMPLETE_REGISTRATION",
    "LEAD",
    "VIEW_CONTENT",
    "SEARCH",
    "ADD_PAYMENT_INFO",
    "ADD_TO_WISHLIST",
    "SUBSCRIBE",
    "START_TRIAL",
)
SPECIAL_AD_CATEGORIES = (
    "HOUSING",
    "EMPLOYMENT",
    "CREDIT",
    "ISSUES_ELECTIONS_POLITICS",
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Create PAUSED Meta campaign structure"
    )
    campaign = parser.add_mutually_exclusive_group()
    campaign.add_argument("--campaign-name", help="Create a new campaign")
    campaign.add_argument(
        "--campaign-id",
        help="Use an existing campaign when creating an ad set",
    )
    parser.add_argument("--adset-name", help="Create an ad set")
    parser.add_argument(
        "--objective",
        choices=OBJECTIVES,
        default="OUTCOME_SALES",
        help="New campaign objective (default: OUTCOME_SALES)",
    )
    parser.add_argument(
        "--budget-mode",
        choices=("CBO", "ABO"),
        required=True,
        help="CBO puts budget on a new campaign; ABO puts it on the ad set",
    )
    parser.add_argument(
        "--daily-budget",
        type=int,
        help="Daily budget in account minor units (for example, cents)",
    )
    parser.add_argument(
        "--special-ad-category",
        action="append",
        choices=SPECIAL_AD_CATEGORIES,
        default=[],
        help="Repeat for each special category",
    )
    parser.add_argument(
        "--special-ad-country",
        action="append",
        default=[],
        help="Repeat for each special-category ISO country",
    )
    parser.add_argument(
        "--country",
        action="append",
        default=[],
        help="Broad ad-set geo country; repeat or pass comma-separated values",
    )
    parser.add_argument("--age-min", type=int, default=18)
    parser.add_argument("--age-max", type=int, default=65)
    parser.add_argument(
        "--gender",
        choices=("all", "male", "female"),
        default="all",
    )
    parser.add_argument(
        "--billing-event",
        choices=("IMPRESSIONS", "LINK_CLICKS", "POST_ENGAGEMENT"),
        default="IMPRESSIONS",
    )
    parser.add_argument(
        "--optimization-goal",
        choices=OPTIMIZATION_GOALS,
        default="OFFSITE_CONVERSIONS",
    )
    parser.add_argument(
        "--pixel-id",
        default=os.getenv("META_PIXEL_ID"),
        help="Required for OFFSITE_CONVERSIONS (default: META_PIXEL_ID)",
    )
    parser.add_argument(
        "--conversion-event",
        choices=CONVERSION_EVENTS,
        default="PURCHASE",
    )
    parser.add_argument("--custom-event-str")
    parser.add_argument(
        "--bid-strategy",
        choices=(
            "LOWEST_COST_WITHOUT_CAP",
            "LOWEST_COST_WITH_BID_CAP",
            "COST_CAP",
        ),
        default="LOWEST_COST_WITHOUT_CAP",
    )
    parser.add_argument(
        "--ad-account",
        help="Per-run account override (default: META_AD_ACCOUNT_ID)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Write and print payloads without making API calls",
    )
    return parser


def expand_values(raw_values: Sequence[str]) -> List[str]:
    values: List[str] = []
    for raw in raw_values:
        values.extend(value.strip().upper() for value in raw.split(",") if value.strip())
    return list(dict.fromkeys(values))


def validate_country_codes(
    parser: argparse.ArgumentParser,
    values: Sequence[str],
    flag: str,
) -> None:
    invalid = [value for value in values if not re.fullmatch(r"[A-Z]{2}", value)]
    if invalid:
        parser.error(f"{flag} requires two-letter ISO codes: {', '.join(invalid)}")


def validate_args(
    parser: argparse.ArgumentParser,
    args: argparse.Namespace,
) -> None:
    creating_campaign = bool(args.campaign_name)
    creating_adset = bool(args.adset_name)
    if not creating_campaign and not creating_adset:
        parser.error("provide --campaign-name and/or --adset-name")
    if creating_adset and not (args.campaign_name or args.campaign_id):
        parser.error("--adset-name requires --campaign-name or --campaign-id")
    if args.daily_budget is not None and args.daily_budget <= 0:
        parser.error("--daily-budget must be positive")

    if args.budget_mode == "CBO":
        if creating_campaign and args.daily_budget is None:
            parser.error("CBO campaign creation requires --daily-budget")
        if not creating_campaign and args.daily_budget is not None:
            parser.error("CBO ad sets must not include --daily-budget")
    else:
        if creating_adset and args.daily_budget is None:
            parser.error("ABO ad-set creation requires --daily-budget")
        if not creating_adset and args.daily_budget is not None:
            parser.error("ABO campaign creation must not include --daily-budget")

    if creating_adset and not args.country:
        parser.error("--adset-name requires at least one --country")
    if not 18 <= args.age_min <= 65:
        parser.error("--age-min must be between 18 and 65")
    if not 18 <= args.age_max <= 65:
        parser.error("--age-max must be between 18 and 65")
    if args.age_min > args.age_max:
        parser.error("--age-min cannot exceed --age-max")
    if (
        creating_adset
        and args.optimization_goal == "OFFSITE_CONVERSIONS"
        and not args.pixel_id
    ):
        parser.error("OFFSITE_CONVERSIONS requires --pixel-id or META_PIXEL_ID")
    if args.special_ad_country and not args.special_ad_category:
        parser.error("--special-ad-country requires --special-ad-category")


def build_targeting(
    countries: Sequence[str],
    age_min: int,
    age_max: int,
    gender: str,
) -> Dict[str, Any]:
    """Build broad targeting with no interests or custom audiences."""

    targeting: Dict[str, Any] = {
        "geo_locations": {
            "countries": list(countries),
            "location_types": ["home", "recent"],
        },
        "age_min": age_min,
        "age_max": age_max,
    }
    if gender == "male":
        targeting["genders"] = [1]
    elif gender == "female":
        targeting["genders"] = [2]
    return targeting


def write_results(payload: Dict[str, Any]) -> Path:
    run_slug = datetime.now(timezone.utc).strftime("%Y-%m-%d-%H%M%S-%f")
    output = (
        meta_api.resolve_output_dir(run_slug)
        / "campaign_structure_results.json"
    )
    output.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return output


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    args.country = expand_values(args.country)
    args.special_ad_country = expand_values(args.special_ad_country)
    args.special_ad_category = list(dict.fromkeys(args.special_ad_category))
    validate_country_codes(parser, args.country, "--country")
    validate_country_codes(
        parser,
        args.special_ad_country,
        "--special-ad-country",
    )
    validate_args(parser, args)

    raw_account = args.ad_account or os.getenv("META_AD_ACCOUNT_ID")
    ad_account = (
        meta_api.normalize_ad_account_id(raw_account)
        if raw_account
        else None
    )
    if not args.dry_run:
        meta_api.get_access_token()
        ad_account = meta_api.get_ad_account_id(args.ad_account)

    campaign_payload = None
    if args.campaign_name:
        campaign_payload = meta_api.build_campaign_payload(
            args.campaign_name,
            args.objective,
            budget_mode=args.budget_mode,
            daily_budget=(
                args.daily_budget
                if args.budget_mode == "CBO"
                else None
            ),
            special_ad_categories=args.special_ad_category,
            special_ad_category_countries=args.special_ad_country,
            bid_strategy=args.bid_strategy,
        )

    results: Dict[str, Any] = {
        "schema_version": 1,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "dry_run": args.dry_run,
        "ad_account_id": ad_account,
        "status": "PAUSED",
        "budget_mode": args.budget_mode,
        "campaign": None,
        "adset": None,
    }

    campaign_id = args.campaign_id
    if campaign_payload is not None:
        campaign_record: Dict[str, Any] = {
            "name": args.campaign_name,
            "status": "PAUSED",
            "payload": campaign_payload,
            "campaign_id": "dry_run_campaign" if args.dry_run else None,
            "result": "planned" if args.dry_run else "pending",
        }
        print("CAMPAIGN PAYLOAD (PAUSED)")
        print(json.dumps(campaign_payload, indent=2))
        if args.dry_run:
            campaign_id = "dry_run_campaign"
        else:
            campaign_id = meta_api.create_campaign(
                args.campaign_name,
                args.objective,
                budget_mode=args.budget_mode,
                daily_budget=(
                    args.daily_budget
                    if args.budget_mode == "CBO"
                    else None
                ),
                special_ad_categories=args.special_ad_category,
                special_ad_category_countries=args.special_ad_country,
                bid_strategy=args.bid_strategy,
                ad_account=args.ad_account,
            )
            if campaign_id:
                campaign_record.update({
                    "campaign_id": campaign_id,
                    "result": "created",
                })
            else:
                campaign_record.update({
                    "result": "failed",
                    "error": "campaign_creation_failed",
                })
        results["campaign"] = campaign_record

    if args.adset_name:
        if not campaign_id:
            results["adset"] = {
                "name": args.adset_name,
                "status": "PAUSED",
                "result": "skipped",
                "error": "campaign_creation_failed",
            }
        else:
            targeting = build_targeting(
                args.country,
                args.age_min,
                args.age_max,
                args.gender,
            )
            adset_payload = meta_api.build_ad_set_payload(
                args.adset_name,
                campaign_id,
                targeting,
                budget_mode=args.budget_mode,
                daily_budget=(
                    args.daily_budget
                    if args.budget_mode == "ABO"
                    else None
                ),
                billing_event=args.billing_event,
                optimization_goal=args.optimization_goal,
                bid_strategy=args.bid_strategy,
                pixel_id=args.pixel_id,
                conversion_event=args.conversion_event,
                custom_event_str=args.custom_event_str,
            )
            adset_record: Dict[str, Any] = {
                "name": args.adset_name,
                "campaign_id": campaign_id,
                "status": "PAUSED",
                "targeting_scope": "broad_geo_age_gender",
                "payload": adset_payload,
                "adset_id": "dry_run_adset" if args.dry_run else None,
                "result": "planned" if args.dry_run else "pending",
            }
            print("AD SET PAYLOAD (PAUSED)")
            print(json.dumps(adset_payload, indent=2))
            if not args.dry_run:
                adset_id = meta_api.create_ad_set(
                    args.adset_name,
                    campaign_id,
                    targeting,
                    budget_mode=args.budget_mode,
                    daily_budget=(
                        args.daily_budget
                        if args.budget_mode == "ABO"
                        else None
                    ),
                    billing_event=args.billing_event,
                    optimization_goal=args.optimization_goal,
                    bid_strategy=args.bid_strategy,
                    pixel_id=args.pixel_id,
                    conversion_event=args.conversion_event,
                    custom_event_str=args.custom_event_str,
                    ad_account=args.ad_account,
                )
                if adset_id:
                    adset_record.update({
                        "adset_id": adset_id,
                        "result": "created",
                    })
                else:
                    adset_record.update({
                        "result": "failed",
                        "error": "adset_creation_failed",
                    })
            results["adset"] = adset_record

    output = write_results(results)
    print(f"Results: {output}")
    if args.dry_run:
        print("DRY RUN complete. No Meta API calls were made.")
        return 0
    records = [
        record
        for record in (results["campaign"], results["adset"])
        if record is not None
    ]
    return 0 if records and all(record["result"] == "created" for record in records) else 1


if __name__ == "__main__":
    raise SystemExit(main())
