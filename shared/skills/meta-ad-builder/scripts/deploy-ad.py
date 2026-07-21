#!/usr/bin/env python3
"""Deploy finished creatives as PAUSED Meta ads.

Each ``--image`` or ``--video`` becomes one multi-copy ad. Dry runs build and
persist the same creative payloads but make no Meta requests and never touch
the lineage ledger.
"""

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import ModuleType
from typing import Any, Dict, List, Mapping, Optional, Sequence

from dotenv import load_dotenv

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = Path(__file__).resolve().parents[4]
DEFAULT_LINEAGE_FILE = REPO_ROOT / "outputs/ad-agent/lineage.jsonl"
_SCRIPTS_LIB = REPO_ROOT / "scripts" / "lib"
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))
if str(_SCRIPTS_LIB) not in sys.path:
    sys.path.append(str(_SCRIPTS_LIB))

import ad_agent_lineage  # noqa: E402
from lib import meta_api  # noqa: E402

load_dotenv()

# Advantage+ creative enhancements — enrolls the ad in Meta's automatic
# creative optimization. Mirrors the spec proven across the Ad Builder Agent.
CREATIVE_FEATURES_SPEC_BASE = {
    "advantage_plus_creative": {"enroll_status": "OPT_IN"},
    "creative_stickers": {"enroll_status": "OPT_IN"},
    "enhance_cta": {
        "enroll_status": "OPT_IN",
        "customizations": {"text_extraction": {"enroll_status": "OPT_IN"}},
    },
    "generate_cta": {"enroll_status": "OPT_IN"},
    "inline_comment": {"enroll_status": "OPT_IN"},
    "product_extensions": {
        "enroll_status": "OPT_OUT",
        "customizations": {"pe_carousel": {"enroll_status": "OPT_OUT"}},
    },
    "reveal_details_over_time": {"enroll_status": "OPT_IN"},
    "show_destination_blurbs": {"enroll_status": "OPT_IN"},
    "show_summary": {"enroll_status": "OPT_IN"},
    "site_extensions": {"enroll_status": "OPT_OUT"},
    "text_optimizations": {
        "enroll_status": "OPT_IN",
        "customizations": {"text_extraction": {"enroll_status": "OPT_IN"}},
    },
    "text_translation": {"enroll_status": "OPT_IN"},
}

CREATIVE_FEATURES_SPEC_VIDEO = {
    **CREATIVE_FEATURES_SPEC_BASE,
    "video_auto_crop": {"enroll_status": "OPT_IN"},
    "video_filtering": {"enroll_status": "OPT_IN"},
    "video_uncrop": {"enroll_status": "OPT_IN"},
}


def load_copy(copy_path: Any) -> Dict[str, List[Dict[str, str]]]:
    """Read the copy JSON and normalize titles/descriptions to {"text": ...}."""
    with Path(copy_path).open(encoding="utf-8") as f:
        data = json.load(f)
    bodies = data.get("bodies") or []
    if not bodies:
        raise SystemExit(f"copy-file {copy_path} has no 'bodies'")
    if any(not isinstance(body, str) or not body.strip() for body in bodies):
        raise SystemExit(f"copy-file {copy_path} bodies must be non-empty strings")

    def as_text_objs(items: Any) -> List[Dict[str, str]]:
        out: List[Dict[str, str]] = []
        for it in items or []:
            if isinstance(it, dict) and isinstance(it.get("text"), str):
                out.append({"text": it["text"]})
            elif isinstance(it, str):
                out.append({"text": it})
            else:
                raise SystemExit(
                    f"copy-file {copy_path} titles/descriptions must be strings "
                    "or {'text': string}"
                )
        return out

    return {
        "bodies": [{"text": body} for body in bodies],
        "titles": as_text_objs(data.get("titles")),
        "descriptions": as_text_objs(data.get("descriptions")),
    }


def asset_feed_spec(
    copy: Mapping[str, Any],
    cta: str,
    link: Optional[str] = None,
) -> Dict[str, Any]:
    spec: Dict[str, Any] = {
        "optimization_type": "DEGREES_OF_FREEDOM",
        "bodies": copy["bodies"],
        "titles": copy["titles"],
        "descriptions": copy["descriptions"],
        "call_to_action_types": [cta],
    }
    if link:
        spec["link_urls"] = [{"website_url": link}]
    return spec


def degrees_of_freedom_spec(is_video: bool) -> Dict[str, Any]:
    return {
        "degrees_of_freedom_type": "USER_ENROLLED",
        "text_transformation_types": ["TEXT_LIQUIDITY"],
        "creative_features_spec": (
            CREATIVE_FEATURES_SPEC_VIDEO if is_video else CREATIVE_FEATURES_SPEC_BASE
        ),
    }


def build_image_creative(
    image_hash: str,
    copy: Mapping[str, Any],
    args: argparse.Namespace,
) -> Dict[str, Any]:
    return {
        "object_story_spec": {
            "page_id": args.page_id,
            **({"instagram_user_id": args.ig_user_id} if args.ig_user_id else {}),
            "link_data": {
                "link": args.link,
                "image_hash": image_hash,
                "call_to_action": {"type": args.cta, "value": {"link": args.link}},
            },
        },
        "asset_feed_spec": asset_feed_spec(copy, args.cta, link=args.link),
        "degrees_of_freedom_spec": degrees_of_freedom_spec(is_video=False),
        "contextual_multi_ads": {"enroll_status": "OPT_IN"},
    }


def build_video_creative(
    video_id: str,
    thumb: str,
    copy: Mapping[str, Any],
    args: argparse.Namespace,
) -> Dict[str, Any]:
    return {
        "object_story_spec": {
            "page_id": args.page_id,
            **({"instagram_user_id": args.ig_user_id} if args.ig_user_id else {}),
            "video_data": {
                "video_id": video_id,
                "image_url": thumb,
                "call_to_action": {"type": args.cta, "value": {"link": args.link}},
            },
        },
        "asset_feed_spec": asset_feed_spec(copy, args.cta),
        "degrees_of_freedom_spec": degrees_of_freedom_spec(is_video=True),
        "contextual_multi_ads": {"enroll_status": "OPT_IN"},
    }


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def nonempty_metadata(args: argparse.Namespace) -> Dict[str, str]:
    values = {
        "concept_id": args.concept_id,
        "source_id": args.source_id,
        "arcads_asset_id": args.arcads_asset_id,
        "hypothesis": args.hypothesis,
    }
    return {key: value for key, value in values.items() if value}


def resolve_lineage_file(path: Optional[Path]) -> Path:
    if path is None:
        return DEFAULT_LINEAGE_FILE
    expanded = path.expanduser()
    return expanded if expanded.is_absolute() else REPO_ROOT / expanded


def lineage_event_data(
    result: Mapping[str, Any],
    ad: Mapping[str, Any],
    deployment_results_path: Path,
) -> Dict[str, Any]:
    """Build one ``ad.deployed`` event payload for a created ad."""

    data: Dict[str, Any] = {
        "ad_id": ad["ad_id"],
        "ad_name": ad["ad_name"],
        "ad_account_id": result.get("ad_account_id"),
        "adset_id": result["adset_id"],
        "status": "PAUSED",
        "creative_type": ad["type"],
        "creative_path": ad["source_path"],
        "destination_url": result["destination"]["url"],
        "deployment_results_path": str(deployment_results_path),
        "ads": [{
            "ad_id": ad["ad_id"],
            "ad_name": ad["ad_name"],
            "type": ad["type"],
            "status": "PAUSED",
        }],
    }
    data.update(result.get("provenance") or {})
    return {key: value for key, value in data.items() if value is not None}


def append_lineage_events(
    lineage_module: ModuleType,
    run_id: str,
    result: Mapping[str, Any],
    deployment_results_path: Path,
    lineage_file: Path,
) -> List[Dict[str, str]]:
    """Append one event per created ad and return compact event records."""

    appended: List[Dict[str, str]] = []
    for ad in result["ads"]:
        if ad.get("result") != "created" or not ad.get("ad_id"):
            continue
        event = lineage_module.append_event(
            run_id,
            "ad.deployed",
            lineage_event_data(result, ad, deployment_results_path),
            lineage_file,
        )
        appended.append({
            "event_id": str(event.get("event_id", "")),
            "ad_id": str(ad["ad_id"]),
        })
    return appended


def write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Deploy finished creatives as Meta ads")
    parser.add_argument("--adset-id", required=True, help="Target ad set ID")
    parser.add_argument("--image", action="append", default=[], help="Image creative path (repeatable)")
    parser.add_argument("--video", action="append", default=[], help="Video creative path (repeatable)")
    parser.add_argument("--copy-file", required=True, help="JSON with bodies/titles/descriptions")
    parser.add_argument("--link", required=True, help="Destination URL")
    parser.add_argument("--cta", default="LEARN_MORE", help="Call-to-action type (default LEARN_MORE)")
    parser.add_argument("--page-id", default=os.getenv("META_PAGE_ID"), help="Facebook Page ID")
    parser.add_argument("--ig-user-id", default=os.getenv("META_IG_USER_ID"), help="Instagram user ID")
    parser.add_argument("--pixel-id", default=os.getenv("META_PIXEL_ID"), help="Meta Pixel ID for tracking")
    parser.add_argument("--name-prefix", default="meta-ad-builder", help="Ad name prefix")
    parser.add_argument(
        "--ad-account",
        help="Per-run ad account override (default: META_AD_ACCOUNT_ID)",
    )
    parser.add_argument("--run-id", help="Existing ad-agent lineage run ID")
    parser.add_argument("--concept-id", help="Concept lineage identifier")
    parser.add_argument("--source-id", help="Upstream source/research identifier")
    parser.add_argument("--arcads-asset-id", help="Upstream Arcads asset identifier")
    parser.add_argument("--hypothesis", help="Creative or media-buying hypothesis")
    parser.add_argument(
        "--lineage-file",
        type=Path,
        help="Lineage JSONL path (requires --run-id for a real deploy)",
    )
    parser.add_argument("--dry-run", action="store_true", help="Print payloads, make no API calls")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if not args.image and not args.video:
        parser.error("provide at least one --image or --video")
    if not args.page_id:
        parser.error("--page-id (or META_PAGE_ID env) is required")
    if args.lineage_file and not args.run_id:
        parser.error("--lineage-file requires --run-id")
    if not args.dry_run:
        missing = [
            path
            for path in [*args.image, *args.video]
            if not Path(path).is_file()
        ]
        if missing:
            parser.error(
                "creative file(s) not found: " + ", ".join(missing)
            )

    raw_account = args.ad_account or os.getenv("META_AD_ACCOUNT_ID")
    ad_account = (
        meta_api.normalize_ad_account_id(raw_account)
        if raw_account
        else None
    )
    if not args.dry_run:
        meta_api.get_access_token()
        ad_account = meta_api.get_ad_account_id(args.ad_account)
    lineage_module = None
    if args.run_id and not args.dry_run:
        if not callable(getattr(ad_agent_lineage, "append_event", None)):
            print("ERROR: lineage preflight failed: Lineage module is missing append_event()")
            return 2
        lineage_module = ad_agent_lineage

    copy = load_copy(args.copy_file)
    print("=" * 70)
    print(f"DEPLOY → ad set {args.adset_id}")
    print(f"  copy: {len(copy['bodies'])} bodies, {len(copy['titles'])} titles, "
          f"{len(copy['descriptions'])} descriptions")
    print(f"  creatives: {len(args.image)} image(s), {len(args.video)} video(s)")
    print(f"  cta={args.cta}  link={args.link}")
    if args.dry_run:
        print("  (DRY RUN — no API calls)")
    print("=" * 70)

    lineage_file = resolve_lineage_file(args.lineage_file)
    results: Dict[str, Any] = {
        "schema_version": 2,
        "run_id": args.run_id,
        "started_at": utc_now(),
        "completed_at": None,
        "ad_account_id": ad_account,
        "adset_id": args.adset_id,
        "status": "PAUSED",
        "dry_run": args.dry_run,
        "destination": {"url": args.link, "cta": args.cta},
        "identity": {
            "page_id": args.page_id,
            "instagram_user_id": args.ig_user_id,
            "pixel_id": args.pixel_id,
        },
        "copy": {
            "file": str(Path(args.copy_file)),
            "body_count": len(copy["bodies"]),
            "title_count": len(copy["titles"]),
            "description_count": len(copy["descriptions"]),
        },
        "provenance": nonempty_metadata(args),
        "lineage": {
            "enabled": bool(args.run_id),
            "file": str(lineage_file) if args.run_id else None,
            "state": "pending" if args.run_id and not args.dry_run else "disabled",
            "events": [],
        },
        "ads": [],
    }
    if args.run_id and args.dry_run:
        results["lineage"]["state"] = "skipped_dry_run"

    for img in args.image:
        name = f"{args.name_prefix} - {Path(img).stem} (image)"
        print(f"\nIMAGE: {img}")
        record: Dict[str, Any] = {
            "ad_name": name,
            "type": "image",
            "source_path": str(Path(img)),
            "status": "PAUSED",
            "ad_id": "dry_run" if args.dry_run else None,
            "result": "planned" if args.dry_run else "pending",
        }
        if args.dry_run:
            if not Path(img).exists():
                print(f"  WARNING: missing file: {img}")
            creative = build_image_creative("dry_run_hash", copy, args)
            record["image_hash"] = "dry_run_hash"
            record["creative_payload"] = creative
            print(json.dumps(creative, indent=2, ensure_ascii=False))
            results["ads"].append(record)
            continue
        img_hash = meta_api.upload_image(
            img,
            name,
            ad_account=args.ad_account,
        )
        if not img_hash:
            record.update({"result": "failed", "error": "image_upload_failed"})
            results["ads"].append(record)
            continue
        creative = build_image_creative(img_hash, copy, args)
        record.update({
            "image_hash": img_hash,
            "creative_payload": creative,
        })
        ad_id = meta_api.create_ad(
            args.adset_id,
            name,
            creative,
            status="PAUSED",
            pixel_id=args.pixel_id,
            ad_account=args.ad_account,
        )
        if ad_id:
            record.update({"ad_id": ad_id, "result": "created"})
        else:
            record.update({"result": "failed", "error": "ad_creation_failed"})
        results["ads"].append(record)

    for vid_path in args.video:
        name = f"{args.name_prefix} - {Path(vid_path).stem} (video)"
        print(f"\nVIDEO: {vid_path}")
        video_path = Path(vid_path)
        upload_mode = (
            meta_api.get_video_upload_mode(video_path)
            if video_path.is_file()
            else "unknown"
        )
        record = {
            "ad_name": name,
            "type": "video",
            "source_path": str(video_path),
            "status": "PAUSED",
            "upload_mode": upload_mode,
            "ad_id": "dry_run" if args.dry_run else None,
            "result": "planned" if args.dry_run else "pending",
        }
        if args.dry_run:
            if not video_path.exists():
                print(f"  WARNING: missing file: {vid_path}")
            creative = build_video_creative("dry_run_video", "dry_run_thumb", copy, args)
            record.update({
                "video_id": "dry_run_video",
                "thumbnail_url": "dry_run_thumb",
                "creative_payload": creative,
            })
            print(json.dumps(creative, indent=2, ensure_ascii=False))
            results["ads"].append(record)
            continue
        vid = meta_api.upload_video(
            vid_path,
            ad_account=args.ad_account,
        )
        if not vid:
            record.update({"result": "failed", "error": "video_upload_failed"})
            results["ads"].append(record)
            continue
        thumb = meta_api.wait_for_video_processing(vid) or ""
        if not thumb:
            record.update({
                "video_id": vid,
                "result": "failed",
                "error": "video_processing_or_thumbnail_failed",
            })
            results["ads"].append(record)
            continue
        creative = build_video_creative(vid, thumb, copy, args)
        record.update({
            "video_id": vid,
            "thumbnail_url": thumb,
            "creative_payload": creative,
        })
        ad_id = meta_api.create_ad(
            args.adset_id,
            name,
            creative,
            status="PAUSED",
            pixel_id=args.pixel_id,
            ad_account=args.ad_account,
        )
        if ad_id:
            record.update({"ad_id": ad_id, "result": "created"})
        else:
            record.update({"result": "failed", "error": "ad_creation_failed"})
        results["ads"].append(record)

    run_slug = datetime.now(timezone.utc).strftime("%Y-%m-%d-%H%M%S-%f")
    out_dir = meta_api.resolve_output_dir(run_slug)
    out_file = out_dir / "deployment_results.json"
    results["completed_at"] = utc_now()
    write_json(out_file, results)

    created = [ad for ad in results["ads"] if ad["result"] == "created"]
    lineage_failed = False
    if args.run_id and not args.dry_run and created:
        try:
            events = append_lineage_events(
                lineage_module,
                args.run_id,
                results,
                out_file.resolve(),
                lineage_file,
            )
            results["lineage"].update({"state": "appended", "events": events})
        except (OSError, RuntimeError, TypeError, ValueError) as exc:
            lineage_failed = True
            results["lineage"].update({
                "state": "failed",
                "error": str(exc),
            })
        write_json(out_file, results)
    elif args.run_id and not args.dry_run:
        results["lineage"]["state"] = "skipped_no_created_ads"
        write_json(out_file, results)

    print("\n" + "=" * 70)
    if args.dry_run:
        print(f"DRY RUN complete. {len(results['ads'])} ad(s) would be created (PAUSED).")
    else:
        print(f"DONE. {len(created)} ad(s) created PAUSED. Review in Meta Ads Manager.")
        if lineage_failed:
            print("WARNING: ads were created, but lineage append failed; see results JSON.")
    print(f"Results: {out_file}")
    print("=" * 70)
    if args.dry_run:
        return 0
    if lineage_failed or len(created) != len(results["ads"]):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
