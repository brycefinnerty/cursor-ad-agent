#!/usr/bin/env python3
"""Rank ads with observable leverage signals and write a clone-ready brief."""
from __future__ import annotations

import argparse
import math
import os
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple
from urllib.parse import quote

from _common import (
    ContractError,
    REPO_ROOT,
    ad_library_id,
    display_path,
    read_json,
    resolve_repo_local_path,
    run_directory,
    stable_unique,
    strip_sensitive_query,
    unpack_dataset,
    utc_now_iso,
    write_json,
)


COPY_FIELDS = {
    "bodies": "ad_creative_bodies",
    "headlines": "ad_creative_link_titles",
    "descriptions": "ad_creative_link_descriptions",
    "captions": "ad_creative_link_captions",
}
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
VIDEO_SUFFIXES = {".mp4", ".mov", ".webm", ".m4v"}
ANNOTATION_FIELDS = {
    "motif",
    "evidence",
    "observed_from",
    "why_relevant",
    "adaptation_notes",
    "priority",
    "confidence",
    "selected",
}
SCORE_WEIGHTS = {
    "commercial_longevity_proxy": 45.0,
    "active_or_not_stopped": 15.0,
    "platform_breadth": 15.0,
    "copy_completeness": 15.0,
    "creative_readiness": 10.0,
}


def build_parser() -> argparse.ArgumentParser:
    """Build the offline public CLI contract."""
    parser = argparse.ArgumentParser(
        description=(
            "Rank competitor ads with objective, observable reuse signals and write "
            "a Markdown brief with local image/video clone handoffs."
        ),
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--run", required=True, help="Existing competitor-research run name.")
    parser.add_argument(
        "--input",
        type=Path,
        help=(
            "Input JSON. Defaults to ads_with_creatives.json when present, "
            "otherwise ads.json in the run."
        ),
    )
    parser.add_argument(
        "--annotations",
        type=Path,
        help="Optional evidence-gated agent annotation JSON; never changes objective scores.",
    )
    parser.add_argument("--top", type=int, default=20, help="Ads expanded in BRIEF.md.")
    parser.add_argument(
        "--as-of",
        default=datetime.now(timezone.utc).date().isoformat(),
        help="YYYY-MM-DD date used for active-ad longevity calculations.",
    )
    parser.add_argument(
        "--emit-annotation-template",
        action="store_true",
        help="Write annotations.template.json for clone-ready ranked ads.",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Replace existing ranked_ads.json, BRIEF.md, and requested template.",
    )
    return parser


def parse_date(value: Any) -> Optional[date]:
    """Parse the date prefix returned by Meta."""
    if not isinstance(value, str) or not value:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def copy_variants(ad: Mapping[str, Any], kind: str) -> List[str]:
    """Read full copy arrays from normalized or nested data."""
    direct_field = COPY_FIELDS[kind]
    direct = ad.get(direct_field)
    if isinstance(direct, list):
        return stable_unique(item for item in direct if isinstance(item, str))
    nested = ad.get("copy")
    if isinstance(nested, Mapping) and isinstance(nested.get(kind), list):
        return stable_unique(item for item in nested[kind] if isinstance(item, str))
    return []


def _media_type_from_path(path: Path) -> Optional[str]:
    suffix = path.suffix.casefold()
    if suffix in IMAGE_SUFFIXES:
        return "image"
    if suffix in VIDEO_SUFFIXES:
        return "video"
    return None


def local_creatives(ad: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """Return only existing repo-local creative files safe for handoff."""
    output: List[Dict[str, Any]] = []
    seen = set()
    creatives = ad.get("creatives")
    if not isinstance(creatives, list):
        return output
    for creative in creatives:
        if not isinstance(creative, Mapping):
            continue
        local_value = creative.get("local_path") or creative.get("local_file")
        path = resolve_repo_local_path(str(local_value or ""))
        if path is None or not path.is_file():
            continue
        media_type = str(
            creative.get("media_type") or creative.get("type") or ""
        ).casefold()
        inferred = _media_type_from_path(path)
        if media_type not in {"image", "video"}:
            media_type = inferred or ""
        if media_type not in {"image", "video"}:
            continue
        repo_relative = path.relative_to(REPO_ROOT.resolve()).as_posix()
        key = (media_type, repo_relative)
        if key in seen:
            continue
        seen.add(key)
        output.append(
            {
                "media_type": media_type,
                "path": repo_relative,
                "absolute_path": path,
            }
        )
    return output


def remote_creative_count(ad: Mapping[str, Any]) -> int:
    creatives = ad.get("creatives")
    if not isinstance(creatives, list):
        return 0
    return len(
        {
            (str(item.get("media_type") or item.get("type") or ""), str(item.get("url") or ""))
            for item in creatives
            if isinstance(item, Mapping) and item.get("url")
        }
    )


def score_ad(ad: Mapping[str, Any], as_of: date) -> Dict[str, Any]:
    """Compute an objective adaptation-leverage score, not a performance score."""
    start = parse_date(ad.get("ad_delivery_start_time") or ad.get("delivery_start"))
    stop_value = ad.get("ad_delivery_stop_time") or ad.get("delivery_stop")
    stop = parse_date(stop_value)
    active_or_not_stopped = not bool(stop_value)
    end = as_of if active_or_not_stopped else stop
    longevity_days = (
        max((end - start).days, 0)
        if start and end is not None and end >= start
        else 0
    )
    longevity_points = SCORE_WEIGHTS["commercial_longevity_proxy"] * min(
        longevity_days, 365
    ) / 365.0

    active_points = (
        SCORE_WEIGHTS["active_or_not_stopped"] if active_or_not_stopped else 0.0
    )

    platforms = sorted(
        {
            str(platform).casefold()
            for platform in (ad.get("publisher_platforms") or [])
            if platform
        }
    )
    platform_points = SCORE_WEIGHTS["platform_breadth"] * min(len(platforms), 4) / 4.0

    copy_presence = {
        kind: bool(copy_variants(ad, kind))
        for kind in ("bodies", "headlines", "descriptions", "captions")
    }
    copy_points = SCORE_WEIGHTS["copy_completeness"] * sum(copy_presence.values()) / 4.0

    local = local_creatives(ad)
    remote_count = remote_creative_count(ad)
    if local:
        readiness_level = "local_file"
        creative_points = SCORE_WEIGHTS["creative_readiness"]
    elif remote_count:
        readiness_level = "remote_url_only"
        creative_points = SCORE_WEIGHTS["creative_readiness"] * 0.5
    elif ad.get("ad_snapshot_url"):
        readiness_level = "snapshot_only"
        creative_points = SCORE_WEIGHTS["creative_readiness"] * 0.2
    else:
        readiness_level = "no_creative_reference"
        creative_points = 0.0

    components = {
        "commercial_longevity_proxy": round(longevity_points, 2),
        "active_or_not_stopped": round(active_points, 2),
        "platform_breadth": round(platform_points, 2),
        "copy_completeness": round(copy_points, 2),
        "creative_readiness": round(creative_points, 2),
    }
    return {
        "objective_leverage_score": round(sum(components.values()), 1),
        "score_components": components,
        "signals": {
            "longevity_days": longevity_days,
            "longevity_capped_for_scoring_at_days": 365,
            "active_or_not_stopped": active_or_not_stopped,
            "platforms": platforms,
            "copy_fields_present": copy_presence,
            "local_creative_files": len(local),
            "remote_creative_urls": remote_count,
            "creative_readiness": readiness_level,
        },
        "interpretation": (
            "Commercial Ad Library longevity is a sustained-deployment proxy only; "
            "it is not evidence of spend, conversions, ROAS, or performance."
        ),
    }


def rank_ads(ads: Sequence[Mapping[str, Any]], as_of: date) -> List[Dict[str, Any]]:
    """Attach score data and sort by objective score with deterministic ties."""
    ranked: List[Dict[str, Any]] = []
    for ad in ads:
        item = dict(ad)
        item["ranking"] = score_ad(item, as_of)
        ranked.append(item)
    ranked.sort(
        key=lambda item: (
            -float(item["ranking"]["objective_leverage_score"]),
            -int(item["ranking"]["signals"]["longevity_days"]),
            ad_library_id(item),
        )
    )
    for index, item in enumerate(ranked, 1):
        item["ranking"]["rank"] = index
    return ranked


def _annotation_records(payload: Any) -> Dict[str, Mapping[str, Any]]:
    if not isinstance(payload, Mapping):
        raise ContractError("Annotation JSON must be an object.")
    records = payload.get("ads", payload)
    output: Dict[str, Mapping[str, Any]] = {}
    if isinstance(records, Mapping):
        for identifier, annotation in records.items():
            if not isinstance(annotation, Mapping):
                raise ContractError("Annotation for ad {} must be an object.".format(identifier))
            output[str(identifier)] = annotation
        return output
    if isinstance(records, list):
        for annotation in records:
            if not isinstance(annotation, Mapping):
                raise ContractError("Every annotation list item must be an object.")
            identifier = ad_library_id(annotation)
            if not identifier:
                raise ContractError("Every annotation list item needs ad_library_id.")
            output[identifier] = annotation
        return output
    raise ContractError("Annotation 'ads' must be an ID-keyed object or list.")


def validate_annotations(
    payload: Any, ads: Sequence[Mapping[str, Any]]
) -> Dict[str, Dict[str, Any]]:
    """Validate observations and require file evidence before accepting a motif."""
    raw_records = _annotation_records(payload)
    ads_by_id = {ad_library_id(ad): ad for ad in ads}
    unknown = sorted(set(raw_records) - set(ads_by_id))
    if unknown:
        raise ContractError(
            "Annotation references unknown Ad Library ID: {}.".format(unknown[0])
        )

    validated: Dict[str, Dict[str, Any]] = {}
    for identifier, raw in raw_records.items():
        annotation = {
            key: raw[key]
            for key in ANNOTATION_FIELDS
            if key in raw and raw[key] not in (None, "")
        }
        for key in (
            "motif",
            "evidence",
            "observed_from",
            "why_relevant",
            "adaptation_notes",
            "priority",
        ):
            if key in annotation and not isinstance(annotation[key], str):
                raise ContractError(
                    "Annotation {}.{} must be a string.".format(identifier, key)
                )
            if isinstance(annotation.get(key), str):
                annotation[key] = annotation[key].strip()

        priority = annotation.get("priority")
        if priority and priority not in {"high", "medium", "low"}:
            raise ContractError(
                "Annotation {}.priority must be high, medium, or low.".format(identifier)
            )
        if "selected" in annotation and not isinstance(annotation["selected"], bool):
            raise ContractError(
                "Annotation {}.selected must be true or false.".format(identifier)
            )
        if "confidence" in annotation:
            confidence = annotation["confidence"]
            if isinstance(confidence, bool) or not isinstance(confidence, (int, float)):
                raise ContractError(
                    "Annotation {}.confidence must be a number from 0 to 1.".format(identifier)
                )
            if not math.isfinite(float(confidence)) or not 0 <= float(confidence) <= 1:
                raise ContractError(
                    "Annotation {}.confidence must be a finite number from 0 to 1.".format(
                        identifier
                    )
                )
            annotation["confidence"] = float(confidence)

        if annotation.get("motif"):
            if not annotation.get("evidence") or not annotation.get("observed_from"):
                raise ContractError(
                    "Annotation {} supplies a motif without both evidence and observed_from.".format(
                        identifier
                    )
                )
            observed = resolve_repo_local_path(str(annotation["observed_from"]))
            associated = {
                item["absolute_path"].resolve()
                for item in local_creatives(ads_by_id[identifier])
            }
            if observed is None or not observed.is_file() or observed.resolve() not in associated:
                raise ContractError(
                    "Annotation {}.observed_from must be an existing local creative "
                    "associated with that ad.".format(identifier)
                )
            annotation["observed_from"] = observed.relative_to(REPO_ROOT.resolve()).as_posix()
        validated[identifier] = annotation
    return validated


def _escape_table(value: Any) -> str:
    return str(value if value is not None else "").replace("|", "\\|").replace("\n", " ")


def _fenced_text(value: str) -> str:
    longest = 0
    current = 0
    for character in value:
        if character == "`":
            current += 1
            longest = max(longest, current)
        else:
            current = 0
    fence = "`" * max(3, longest + 1)
    return "{}text\n{}\n{}".format(fence, value, fence)


def _markdown_file_link(path: Path, brief_path: Path) -> str:
    relative = Path(os.path.relpath(path, brief_path.parent)).as_posix()
    return quote(relative, safe="/._-")


def _append_copy_section(lines: List[str], ad: Mapping[str, Any]) -> None:
    lines.extend(["#### Full copy returned by Meta", ""])
    labels = {
        "bodies": "Body",
        "headlines": "Headline",
        "descriptions": "Description",
        "captions": "Link caption",
    }
    for kind in ("bodies", "headlines", "descriptions", "captions"):
        variants = copy_variants(ad, kind)
        lines.append("**{} variants ({})**".format(labels[kind], len(variants)))
        lines.append("")
        if not variants:
            lines.extend(["_None returned._", ""])
            continue
        for index, variant in enumerate(variants, 1):
            lines.append("_{} {}_".format(labels[kind], index))
            lines.append("")
            lines.append(_fenced_text(variant))
            lines.append("")


def _append_annotation(
    lines: List[str], annotation: Optional[Mapping[str, Any]]
) -> None:
    lines.extend(["#### Optional annotation", ""])
    if not annotation:
        lines.extend(
            [
                "**Motif:** Not annotated. Inspect a local creative before naming a motif.",
                "",
            ]
        )
        return
    if annotation.get("motif"):
        lines.append("**Agent-observed motif:** {}".format(annotation["motif"]))
        lines.append("")
        lines.append("**Visible evidence:** {}".format(annotation["evidence"]))
        lines.append("")
        lines.append("**Observed from:** `{}`".format(annotation["observed_from"]))
        lines.append("")
    else:
        lines.extend(
            [
                "**Motif:** Not annotated. No visual motif is inferred from metadata or copy.",
                "",
            ]
        )
    if annotation.get("why_relevant"):
        lines.extend(["**Why relevant (annotation):** {}".format(annotation["why_relevant"]), ""])
    if annotation.get("adaptation_notes"):
        lines.extend(
            ["**Adaptation notes (annotation):** {}".format(annotation["adaptation_notes"]), ""]
        )
    labels = []
    if annotation.get("priority"):
        labels.append("priority={}".format(annotation["priority"]))
    if "confidence" in annotation:
        labels.append("confidence={:.2f}".format(annotation["confidence"]))
    if annotation.get("selected"):
        labels.append("selected=true")
    if labels:
        lines.extend(["_Annotation metadata: {}_".format(", ".join(labels)), ""])


def _append_handoffs(lines: List[str], ad: Mapping[str, Any], brief_path: Path) -> None:
    lines.extend(["#### Local creative handoff", ""])
    creatives = local_creatives(ad)
    if not creatives:
        lines.extend(
            [
                "No clone-ready local file is present. Run `extract_creatives.py --download`; "
                "remote URLs are not handed to generation skills.",
                "",
            ]
        )
        return
    for creative in creatives:
        repo_path = creative["path"]
        absolute_path = creative["absolute_path"]
        link = _markdown_file_link(absolute_path, brief_path)
        label = creative["media_type"].title()
        lines.append("- **{}:** [`{}`]({})".format(label, repo_path, link))
        if creative["media_type"] == "image":
            lines.append(
                "  - Handoff: invoke [`image-ad-clone`](../../../skills/image-ad-clone/SKILL.md) "
                "with local source `{}`. Analyze the file itself before describing its motif.".format(
                    repo_path
                )
            )
        else:
            lines.append(
                "  - Handoff: invoke [`arcads clone-ad`](../../../skills/arcads-external-api/"
                "prompting/clone-ad/SKILL.md) with local source `{}`. Preserve only verified "
                "structure/style; adapt claims and branding.".format(repo_path)
            )
    lines.append("")


def render_brief(
    ranked_ads: Sequence[Mapping[str, Any]],
    annotations: Mapping[str, Mapping[str, Any]],
    top: int,
    as_of: date,
    brief_path: Path,
) -> str:
    """Render a factual Markdown brief with no inferred creative motifs."""
    pages = {
        (str(ad.get("page_id") or ""), str(ad.get("page_name") or ""))
        for ad in ranked_ads
    }
    local_file_count = sum(len(local_creatives(ad)) for ad in ranked_ads)
    lines: List[str] = [
        "# Competitor Ad Research Brief",
        "",
        "_Generated {} · as-of date {}_".format(utc_now_iso(), as_of.isoformat()),
        "",
        "## Interpretation guardrail",
        "",
        "The score below measures **adaptation leverage from observable metadata**. "
        "Commercial Meta Ad Library longevity is only a proxy for sustained deployment, "
        "**not performance**. The commercial library does not establish spend, conversions, "
        "ROAS, profitability, or why an ad remained available. A long-running ad may be "
        "evergreen, duplicated, low-spend, or simply left active.",
        "",
        "Creative motifs appear only when an annotation names the exact local file inspected "
        "and supplies visible evidence. Unannotated ads remain explicitly unannotated.",
        "",
        "## Coverage",
        "",
        "- Unique Ad Library IDs: **{}**".format(len(ranked_ads)),
        "- Resolved pages represented: **{}**".format(len(pages)),
        "- Clone-ready local creative files: **{}**".format(local_file_count),
        "- Objective score maximum: **100**; annotations do not alter it.",
        "",
        "## Objective leverage ranking",
        "",
        "| Rank | Score | Page | Ad Library ID | Longevity proxy | Status signal | Platforms | Local files |",
        "|---:|---:|---|---|---:|---|---:|---:|",
    ]
    for ad in ranked_ads:
        ranking = ad["ranking"]
        signals = ranking["signals"]
        lines.append(
            "| {rank} | {score:.1f} | {page} | [{identifier}]({url}) | {days}d | "
            "{status} | {platforms} | {files} |".format(
                rank=ranking["rank"],
                score=ranking["objective_leverage_score"],
                page=_escape_table(ad.get("page_name") or ad.get("page_id") or "Unknown"),
                identifier=_escape_table(ad_library_id(ad)),
                url="https://www.facebook.com/ads/library/?id={}".format(
                    ad_library_id(ad)
                ),
                days=signals["longevity_days"],
                status="active/not stopped"
                if signals["active_or_not_stopped"]
                else "stopped",
                platforms=len(signals["platforms"]),
                files=signals["local_creative_files"],
            )
        )
    lines.extend(
        [
            "",
            "### Score formula",
            "",
            "| Observable component | Max points |",
            "|---|---:|",
            "| Commercial Ad Library longevity proxy (linear, capped at 365 days) | 45 |",
            "| Active/not-stopped status signal | 15 |",
            "| Publisher-platform breadth (capped at 4) | 15 |",
            "| Copy completeness across body/headline/description/caption | 15 |",
            "| Creative readiness (local file > remote URL > snapshot only) | 10 |",
            "",
            "## Clone-ready detail",
            "",
        ]
    )

    expanded_ids = [ad_library_id(ad) for ad in ranked_ads[:top]]
    selected_ids = [
        identifier
        for identifier, annotation in annotations.items()
        if annotation.get("selected") and identifier not in expanded_ids
    ]
    expanded_id_set = set(expanded_ids + selected_ids)
    expanded = [ad for ad in ranked_ads if ad_library_id(ad) in expanded_id_set]
    for ad in expanded:
        identifier = ad_library_id(ad)
        ranking = ad["ranking"]
        signals = ranking["signals"]
        lines.extend(
            [
                "### #{} — {} — ad {}".format(
                    ranking["rank"],
                    ad.get("page_name") or ad.get("page_id") or "Unknown page",
                    identifier,
                ),
                "",
                "- **Objective leverage score:** {:.1f}/100".format(
                    ranking["objective_leverage_score"]
                ),
                "- **Commercial-library longevity proxy:** {} days (not performance)".format(
                    signals["longevity_days"]
                ),
                "- **Delivery dates:** {} → {}".format(
                    ad.get("ad_delivery_start_time") or "unknown",
                    ad.get("ad_delivery_stop_time") or "not stopped in returned data",
                ),
                "- **Platforms:** {}".format(
                    ", ".join(signals["platforms"]) if signals["platforms"] else "none returned"
                ),
                "- **Ad Library:** {}".format(
                    "https://www.facebook.com/ads/library/?id={}".format(identifier)
                ),
                "",
            ]
        )
        _append_annotation(lines, annotations.get(identifier))
        _append_handoffs(lines, ad, brief_path)
        _append_copy_section(lines, ad)
    return "\n".join(lines).rstrip() + "\n"


def annotation_template(
    ranked_ads: Sequence[Mapping[str, Any]], top: int
) -> Dict[str, Any]:
    """Create blank evidence slots; never pre-populate a motif."""
    records: Dict[str, Any] = {}
    for ad in ranked_ads[:top]:
        local = local_creatives(ad)
        if not local:
            continue
        identifier = ad_library_id(ad)
        records[identifier] = {
            "observed_from": local[0]["path"],
            "motif": "",
            "evidence": "",
            "why_relevant": "",
            "adaptation_notes": "",
            "priority": "",
            "confidence": None,
            "selected": False,
        }
    return {
        "schema_version": 1,
        "instructions": (
            "Open observed_from before editing. Name a motif only when visible; describe "
            "the concrete evidence. Empty motif fields remain unannotated."
        ),
        "ads": records,
    }


def _parse_as_of(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ContractError("--as-of must be a valid YYYY-MM-DD date.") from exc


def run(args: argparse.Namespace) -> Tuple[Path, Path, Dict[str, Any]]:
    """Execute the fully offline ranking/report workflow."""
    if args.top < 1:
        raise ContractError("--top must be at least 1.")
    as_of = _parse_as_of(args.as_of)
    run_dir = run_directory(args.run, create=False)
    if not run_dir.is_dir():
        raise ContractError("Run directory does not exist: {}.".format(display_path(run_dir)))
    default_creatives = run_dir / "ads_with_creatives.json"
    input_path = args.input or (
        default_creatives if default_creatives.exists() else run_dir / "ads.json"
    )
    ranked_path = run_dir / "ranked_ads.json"
    brief_path = run_dir / "BRIEF.md"
    template_path = run_dir / "annotations.template.json"
    outputs = [ranked_path, brief_path]
    if args.emit_annotation_template:
        outputs.append(template_path)
    existing = [path for path in outputs if path.exists()]
    if existing and not args.overwrite:
        raise ContractError(
            "{} already exists; pass --overwrite to replace ranking outputs.".format(
                display_path(existing[0])
            )
        )

    metadata, ads = unpack_dataset(read_json(input_path))
    for ad in ads:
        ad["ad_snapshot_url"] = strip_sensitive_query(
            str(ad.get("ad_snapshot_url") or "")
        )
        ad["ad_library_url"] = "https://www.facebook.com/ads/library/?id={}".format(
            ad_library_id(ad)
        )
    ranked = rank_ads(ads, as_of)
    annotations: Dict[str, Dict[str, Any]] = {}
    if args.annotations:
        annotations = validate_annotations(read_json(args.annotations), ranked)

    payload = dict(metadata)
    payload.update(
        {
            "schema_version": 1,
            "ranking": {
                "generated_at": utc_now_iso(),
                "as_of": as_of.isoformat(),
                "name": "objective_adaptation_leverage",
                "maximum_score": 100,
                "weights": SCORE_WEIGHTS,
                "longevity_disclaimer": (
                    "Commercial Ad Library longevity is a proxy for sustained deployment, "
                    "not performance."
                ),
                "annotations_affect_score": False,
                "annotation_source": display_path(args.annotations)
                if args.annotations
                else None,
            },
            "ads": ranked,
        }
    )
    if annotations:
        for ad in payload["ads"]:
            identifier = ad_library_id(ad)
            if identifier in annotations:
                ad["annotation"] = annotations[identifier]

    write_json(ranked_path, payload)
    brief_path.write_text(
        render_brief(ranked, annotations, args.top, as_of, brief_path),
        encoding="utf-8",
    )
    if args.emit_annotation_template:
        write_json(template_path, annotation_template(ranked, args.top))
    return ranked_path, brief_path, payload


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        ranked_path, brief_path, payload = run(args)
    except ContractError as exc:
        parser.exit(2, "error: {}\n".format(exc))
    print(
        "Ranked {} unique ads in {}.".format(
            len(payload["ads"]), display_path(ranked_path)
        ),
        flush=True,
    )
    print("Wrote clone handoff brief to {}.".format(display_path(brief_path)), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
