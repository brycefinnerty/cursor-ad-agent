"""Deployment, explicit, and lineage ad-ID source resolution."""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from .common import ContractError, REPO_ROOT, display_path, normalize_ad_id, stable_unique

_SCRIPTS_LIB = (REPO_ROOT / "scripts" / "lib").resolve()
if str(_SCRIPTS_LIB) not in sys.path:
    # Append so this skill's local ``lib/`` package stays preferred.
    sys.path.append(str(_SCRIPTS_LIB))

import ad_agent_lineage  # noqa: E402


@dataclass(frozen=True)
class SourceSelection:
    """Resolved ad IDs and provenance for one polling run."""

    kind: str
    label: str
    ad_ids: Tuple[str, ...]
    ad_names: Mapping[str, str]
    inferred_run_id: Optional[str] = None

    def as_dict(self) -> Dict[str, Any]:
        return {
            "type": self.kind,
            "label": self.label,
            "ad_ids": list(self.ad_ids),
        }


def extract_ad_ids(value: Any) -> List[str]:
    """Recursively collect exact ``ad_id``/``ad_ids`` fields."""

    found: List[str] = []
    if isinstance(value, Mapping):
        for key, item in value.items():
            normalized_key = str(key).casefold()
            if normalized_key == "ad_id":
                identifier = normalize_ad_id(item)
                if identifier:
                    found.append(identifier)
            elif normalized_key == "ad_ids":
                candidates = item if isinstance(item, (list, tuple, set)) else [item]
                for candidate in candidates:
                    identifier = normalize_ad_id(candidate)
                    if identifier:
                        found.append(identifier)
            else:
                found.extend(extract_ad_ids(item))
    elif isinstance(value, (list, tuple)):
        for item in value:
            found.extend(extract_ad_ids(item))
    return stable_unique(found)


def extract_ad_names(value: Any) -> Dict[str, str]:
    """Collect best-effort ad-name fallbacks from nested deployment data."""

    names: Dict[str, str] = {}
    if isinstance(value, Mapping):
        if "ad_id" in value:
            identifier = normalize_ad_id(value.get("ad_id"))
            name = value.get("ad_name") or value.get("name")
            if identifier and isinstance(name, str) and name.strip():
                names.setdefault(identifier, name.strip())
        for item in value.values():
            names.update(
                {
                    identifier: name
                    for identifier, name in extract_ad_names(item).items()
                    if identifier not in names
                }
            )
    elif isinstance(value, (list, tuple)):
        for item in value:
            for identifier, name in extract_ad_names(item).items():
                names.setdefault(identifier, name)
    return names


def read_json(path: Path) -> Any:
    """Read a JSON input with concise path-aware errors."""

    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ContractError("Input file does not exist: {}.".format(display_path(path))) from exc
    except json.JSONDecodeError as exc:
        raise ContractError(
            "Invalid JSON in {} at line {}, column {}.".format(
                display_path(path), exc.lineno, exc.colno
            )
        ) from exc


def load_deployment_source(path: Path) -> SourceSelection:
    """Resolve ad IDs from meta-ad-builder's deployment_results.json shape."""

    payload = read_json(path)
    if not isinstance(payload, (Mapping, list)):
        raise ContractError("deployment_results.json must contain an object or list.")
    ad_ids = extract_ad_ids(payload)
    if not ad_ids:
        raise ContractError(
            "{} contains no real ad IDs (dry_run entries are ignored).".format(display_path(path))
        )
    inferred_run_id = None
    if isinstance(payload, Mapping):
        raw_run_id = payload.get("run_id")
        if raw_run_id is not None and str(raw_run_id).strip():
            inferred_run_id = str(raw_run_id).strip()
    return SourceSelection(
        kind="deployment_results",
        label=display_path(path),
        ad_ids=tuple(ad_ids),
        ad_names=extract_ad_names(payload),
        inferred_run_id=inferred_run_id,
    )


def load_explicit_source(raw_values: Sequence[str]) -> SourceSelection:
    """Resolve repeatable or comma-separated explicit ad IDs."""

    candidates: List[str] = []
    for raw in raw_values:
        candidates.extend(part.strip() for part in raw.split(",") if part.strip())
    ad_ids = stable_unique(
        identifier
        for identifier in (normalize_ad_id(candidate) for candidate in candidates)
        if identifier
    )
    if not ad_ids:
        raise ContractError("At least one real --ad-id is required.")
    return SourceSelection(
        kind="explicit_ad_ids",
        label="explicit CLI ad IDs",
        ad_ids=tuple(ad_ids),
        ad_names={},
    )


def load_lineage_module() -> ModuleType:
    """Return the repository's canonical append-only lineage helper."""

    for required_name in ("append_event", "read_events"):
        if not callable(getattr(ad_agent_lineage, required_name, None)):
            raise ContractError("Lineage module is missing {}().".format(required_name))
    return ad_agent_lineage


def read_lineage_events(
    lineage_module: ModuleType,
    ledger_path: Path,
    run_id: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Read events through the canonical lineage helper."""

    try:
        events = lineage_module.read_events(ledger_path, run_id)
    except (OSError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise ContractError("Could not read lineage ledger: {}.".format(exc)) from exc
    if not isinstance(events, list):
        raise ContractError("Lineage read_events() returned a non-list value.")
    return events


def deployment_paths_in(value: Any) -> List[str]:
    """Find explicitly named deployment result paths in lineage event data."""

    paths: List[str] = []
    if isinstance(value, Mapping):
        for key, item in value.items():
            if str(key).casefold() in {
                "deployment_results",
                "deployment_results_path",
                "deployment_result_path",
            }:
                if isinstance(item, str) and item.strip():
                    paths.append(item.strip())
            else:
                paths.extend(deployment_paths_in(item))
    elif isinstance(value, (list, tuple)):
        for item in value:
            paths.extend(deployment_paths_in(item))
    return stable_unique(paths)


def resolve_lineage_deployment_path(
    raw_path: str,
    repository_root: Optional[Path] = None,
) -> Path:
    """Contain an untrusted lineage deployment path within the repository."""

    candidate = Path(raw_path).expanduser()
    if candidate.is_absolute():
        raise ContractError(
            "Lineage deployment_results paths must be repository-relative."
        )
    if ".." in candidate.parts:
        raise ContractError(
            "Lineage deployment_results paths cannot contain '..' traversal."
        )

    root = (repository_root or REPO_ROOT).resolve()
    resolved = (root / candidate).resolve()
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise ContractError(
            "Lineage deployment_results path resolves outside the repository."
        ) from exc
    return resolved


def load_lineage_source(
    run_id: str,
    lineage_module: ModuleType,
    ledger_path: Path,
) -> SourceSelection:
    """Resolve deployed ad IDs from one lineage run."""

    normalized_run_id = run_id.strip()
    if not normalized_run_id:
        raise ContractError("--run-id cannot be empty.")
    events = read_lineage_events(lineage_module, ledger_path, normalized_run_id)
    if not events:
        raise ContractError("No lineage events found for run_id={!r}.".format(normalized_run_id))

    ad_ids: List[str] = []
    names: Dict[str, str] = {}
    for event in events:
        if event.get("event_type") != "ad.deployed":
            continue
        data = event.get("data")
        event_ids = extract_ad_ids(data)
        ad_ids.extend(event_ids)
        for identifier, name in extract_ad_names(data).items():
            names.setdefault(identifier, name)
        if not event_ids:
            for raw_path in deployment_paths_in(data):
                deployment = load_deployment_source(
                    resolve_lineage_deployment_path(raw_path)
                )
                ad_ids.extend(deployment.ad_ids)
                for identifier, name in deployment.ad_names.items():
                    names.setdefault(identifier, name)

    ad_ids = stable_unique(ad_ids)
    if not ad_ids:
        raise ContractError(
            "run_id={!r} has no ad.deployed event containing ad IDs or a readable "
            "deployment_results path.".format(normalized_run_id)
        )
    return SourceSelection(
        kind="lineage_run",
        label="lineage run {}".format(normalized_run_id),
        ad_ids=tuple(ad_ids),
        ad_names=names,
        inferred_run_id=normalized_run_id,
    )


def resolve_lineage_targets(
    source: SourceSelection,
    requested_run_id: Optional[str],
    lineage_module: ModuleType,
    ledger_path: Path,
) -> Dict[str, List[str]]:
    """Map every selected ad to one or more existing lineage runs."""

    explicit_run_id = requested_run_id.strip() if requested_run_id else None
    if explicit_run_id and source.inferred_run_id and explicit_run_id != source.inferred_run_id:
        raise ContractError(
            "--lineage-run-id {!r} conflicts with source run_id {!r}.".format(
                explicit_run_id, source.inferred_run_id
            )
        )
    selected_run_id = explicit_run_id or source.inferred_run_id
    if selected_run_id:
        if not read_lineage_events(lineage_module, ledger_path, selected_run_id):
            raise ContractError(
                "Cannot append performance.snapshot: lineage run {!r} does not exist.".format(
                    selected_run_id
                )
            )
        return {selected_run_id: list(source.ad_ids)}

    selected_ids = set(source.ad_ids)
    targets: Dict[str, List[str]] = {}
    matched: Set[str] = set()
    for event in read_lineage_events(lineage_module, ledger_path):
        if event.get("event_type") != "ad.deployed":
            continue
        run_id = str(event.get("run_id") or "").strip()
        if not run_id:
            continue
        direct_event_ids = extract_ad_ids(event.get("data"))
        event_ids = [
            identifier
            for identifier in direct_event_ids
            if identifier in selected_ids
        ]
        if not direct_event_ids:
            for raw_path in deployment_paths_in(event.get("data")):
                deployment = load_deployment_source(
                    resolve_lineage_deployment_path(raw_path)
                )
                event_ids.extend(
                    identifier
                    for identifier in deployment.ad_ids
                    if identifier in selected_ids
                )
        event_ids = stable_unique(event_ids)
        if not event_ids:
            continue
        bucket = targets.setdefault(run_id, [])
        for identifier in event_ids:
            if identifier not in bucket:
                bucket.append(identifier)
            matched.add(identifier)

    unmatched = [identifier for identifier in source.ad_ids if identifier not in matched]
    if unmatched:
        raise ContractError(
            "No ad.deployed lineage association for ad ID(s) {}. Pass an existing "
            "--lineage-run-id so every snapshot can be appended to the ledger.".format(
                ", ".join(unmatched)
            )
        )
    return targets


def filter_snapshot_for_ad_ids(
    snapshot: Mapping[str, Any],
    ad_ids: Sequence[str],
) -> Dict[str, Any]:
    """Create compact lineage event data for one run's ads."""

    selected = set(ad_ids)
    primary = snapshot["windows"]["primary"]
    comparison = snapshot["windows"].get("comparison")
    return {
        "schema_version": snapshot["schema_version"],
        "snapshot_id": snapshot["snapshot_id"],
        "captured_at": snapshot["captured_at"],
        "source": snapshot["source"],
        "ad_account_id": snapshot["ad_account_id"],
        "api_version": snapshot["api_version"],
        "action_type": snapshot["action_type"],
        "thresholds": snapshot["thresholds"],
        "windows": {
            "primary": {
                "definition": primary["definition"],
                "ads": [
                    item for item in primary["ads"] if item.get("ad_id") in selected
                ],
            },
            "comparison": (
                {
                    "definition": comparison["definition"],
                    "ads": [
                        item
                        for item in comparison["ads"]
                        if item.get("ad_id") in selected
                    ],
                }
                if comparison
                else None
            ),
        },
        "next_test_recommendations": [
            item
            for item in snapshot["next_test_recommendations"]
            if item.get("ad_id") in selected
        ],
        "artifacts": snapshot["artifacts"],
        "read_only": True,
    }


def append_lineage_snapshots(
    snapshot: Mapping[str, Any],
    lineage_targets: Mapping[str, Sequence[str]],
    lineage_module: ModuleType,
    ledger_path: Path,
) -> List[Dict[str, str]]:
    """Append one canonical performance.snapshot event per associated run."""

    appended: List[Dict[str, str]] = []
    for run_id, ad_ids in lineage_targets.items():
        event_data = filter_snapshot_for_ad_ids(snapshot, ad_ids)
        try:
            event = lineage_module.append_event(
                run_id,
                "performance.snapshot",
                event_data,
                ledger_path,
            )
        except (OSError, TypeError, ValueError) as exc:
            raise ContractError(
                "Could not append performance.snapshot for run_id={!r}: {}.".format(
                    run_id, exc
                )
            ) from exc
        appended.append(
            {
                "run_id": run_id,
                "event_id": str(event.get("event_id") or ""),
            }
        )
    return appended
