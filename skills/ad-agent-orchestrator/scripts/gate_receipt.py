#!/usr/bin/env python3
"""Create, record, and verify human approval gate receipts."""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import re
import sys
import tempfile
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Mapping, Optional, Sequence, Tuple

_REPO_LIB = next(
    (
        parent / "scripts" / "lib"
        for parent in Path(__file__).resolve().parents
        if (parent / "scripts" / "lib" / "public_data.py").is_file()
    ),
    None,
)
if _REPO_LIB is None:
    raise RuntimeError("Could not locate repository scripts/lib/public_data.py.")
if str(_REPO_LIB) not in sys.path:
    sys.path.append(str(_REPO_LIB))

from ad_agent_lineage import validate_run_id as _validate_lineage_run_id  # noqa: E402
from public_data import (  # noqa: E402
    PublicDataError,
    SENSITIVE_KEY_RE,
    validate_public_data as validate_shared_public_data,
)

SCHEMA_VERSION = 1
OUTPUT_ROOT = Path("outputs") / "ad-agent" / "orchestrator"
GATES = tuple("G{}".format(number) for number in range(1, 11))
DECISIONS = ("approved", "rejected", "not_applicable")
VALUE_KEY_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]{0,127}$")
SHA256_RE = re.compile(r"^(?:sha256:)?([0-9a-fA-F]{64})$")
SENSITIVE_PATH_RE = re.compile(
    r"(?:^|[._-])(?:secrets?|credentials?)(?:$|[._-])",
    re.IGNORECASE,
)


class GateContractError(ValueError):
    """Raised when an input violates the gate contract."""


class GateDriftError(GateContractError):
    """Raised when a recorded scope or artifact no longer matches."""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def canonical_json_bytes(value: Mapping[str, Any]) -> bytes:
    try:
        rendered = json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
            sort_keys=True,
        )
    except (TypeError, ValueError) as exc:
        raise GateContractError("Scope data must be finite JSON data.") from exc
    return (rendered + "\n").encode("utf-8")


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def normalize_sha256(value: str) -> str:
    match = SHA256_RE.fullmatch(value.strip())
    if not match:
        raise GateContractError("SHA-256 must contain exactly 64 hexadecimal digits.")
    return "sha256:{}".format(match.group(1).lower())


def validate_run_id(run_id: str) -> str:
    """Validate run IDs via the canonical lineage rule; map to gate errors."""

    try:
        return _validate_lineage_run_id(run_id)
    except ValueError as exc:
        raise GateContractError(str(exc)) from exc


def validate_gate(gate: str) -> str:
    if gate not in GATES:
        raise GateContractError("Gate must be one of G1 through G10.")
    return gate


def validate_artifact_path_is_public(path: Path) -> None:
    for part in path.parts:
        lowered = part.casefold()
        if (
            lowered == ".env"
            or lowered.startswith(".env.")
            or lowered in {"id_rsa", "id_ed25519"}
            or lowered.endswith(".key")
            or SENSITIVE_PATH_RE.search(lowered)
        ):
            raise GateContractError(
                "Environment, credential, and secret files cannot be scoped."
            )


def validate_public_data(value: Any, location: str) -> None:
    try:
        validate_shared_public_data(value, location)
    except PublicDataError as exc:
        raise GateContractError(str(exc)) from exc


def display_path(path: Path, workspace_root: Path) -> str:
    resolved = path.resolve()
    try:
        return resolved.relative_to(workspace_root).as_posix()
    except ValueError:
        return str(resolved)


def resolve_stored_path(path_text: str, workspace_root: Path) -> Path:
    candidate = Path(path_text)
    return candidate if candidate.is_absolute() else workspace_root / candidate


def hash_file(path: Path) -> Tuple[str, int]:
    if not path.is_file():
        raise GateContractError("Artifact is not an existing file: {}".format(path))
    before = path.stat()
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    after = path.stat()
    if (
        before.st_size != after.st_size
        or before.st_mtime_ns != after.st_mtime_ns
        or before.st_ino != after.st_ino
    ):
        raise GateContractError("Artifact changed while it was being hashed: {}".format(path))
    return digest.hexdigest(), after.st_size


def parse_json_or_string(raw: str) -> Any:
    def reject_constant(value: str) -> None:
        raise GateContractError("Non-finite JSON number is not allowed: {}".format(value))

    try:
        return json.loads(raw, parse_constant=reject_constant)
    except json.JSONDecodeError:
        return raw


def parse_values(raw_values: Sequence[str]) -> Dict[str, Any]:
    parsed: Dict[str, Any] = {}
    for raw in raw_values:
        if "=" not in raw:
            raise GateContractError("--value must use key=JSON-or-string syntax.")
        key, raw_value = raw.split("=", 1)
        key = key.strip()
        if not VALUE_KEY_RE.fullmatch(key):
            raise GateContractError(
                "Value keys must start with a letter and use letters, numbers, "
                "dots, underscores, or hyphens."
            )
        if key in parsed:
            raise GateContractError("Duplicate --value key: {}".format(key))
        if SENSITIVE_KEY_RE.search(key):
            raise GateContractError("Sensitive --value keys are not allowed.")
        value = parse_json_or_string(raw_value)
        validate_public_data(value, "value.{}".format(key))
        parsed[key] = value
    return parsed


def run_directory(workspace_root: Path, run_id: str) -> Path:
    return workspace_root / OUTPUT_ROOT / run_id


@contextmanager
def lock_run(
    run_dir: Path,
    *,
    exclusive: bool,
    create: bool,
) -> Iterator[None]:
    if create:
        run_dir.mkdir(parents=True, exist_ok=True)
    elif not run_dir.is_dir():
        raise GateContractError("Run directory does not exist: {}".format(run_dir))
    lock_path = run_dir / ".gate-receipt.lock"
    with lock_path.open("a+b") as handle:
        operation = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
        fcntl.flock(handle.fileno(), operation)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def atomic_write(path: Path, value: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        dir=str(path.parent),
        prefix=".{}.".format(path.name),
        suffix=".tmp",
    )
    temporary = Path(temporary_name)
    try:
        os.chmod(temporary, 0o600)
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(value)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(str(temporary), str(path))
    finally:
        if temporary.exists():
            temporary.unlink()


def build_artifact_records(
    raw_paths: Sequence[str],
    workspace_root: Path,
) -> List[Dict[str, Any]]:
    records_by_path: Dict[str, Dict[str, Any]] = {}
    for raw_path in raw_paths:
        candidate = Path(raw_path)
        validate_artifact_path_is_public(candidate)
        resolved = (
            candidate.resolve(strict=True)
            if candidate.is_absolute()
            else (workspace_root / candidate).resolve(strict=True)
        )
        validate_artifact_path_is_public(resolved)
        digest, size = hash_file(resolved)
        stored_path = display_path(resolved, workspace_root)
        records_by_path[stored_path] = {
            "path": stored_path,
            "sha256": "sha256:{}".format(digest),
            "size_bytes": size,
        }
    return [records_by_path[path] for path in sorted(records_by_path)]


def verify_artifact_record(
    record: Mapping[str, Any],
    workspace_root: Path,
) -> None:
    path_text = record.get("path")
    digest_text = record.get("sha256")
    expected_size = record.get("size_bytes")
    if not isinstance(path_text, str) or not path_text:
        raise GateDriftError("Scope artifact path is missing or invalid.")
    if not isinstance(digest_text, str):
        raise GateDriftError("Scope artifact SHA-256 is missing or invalid.")
    if not isinstance(expected_size, int) or expected_size < 0:
        raise GateDriftError("Scope artifact size is missing or invalid.")
    path = resolve_stored_path(path_text, workspace_root)
    validate_artifact_path_is_public(path)
    try:
        resolved = path.resolve(strict=True)
    except FileNotFoundError as exc:
        raise GateDriftError("Scoped artifact is missing: {}".format(path_text)) from exc
    if not resolved.is_file():
        raise GateDriftError("Scoped artifact is not a file: {}".format(path_text))
    try:
        actual_digest, actual_size = hash_file(resolved)
    except GateContractError as exc:
        raise GateDriftError(str(exc)) from exc
    expected_digest = normalize_sha256(digest_text)
    if "sha256:{}".format(actual_digest) != expected_digest:
        raise GateDriftError("Scoped artifact hash drifted: {}".format(path_text))
    if actual_size != expected_size:
        raise GateDriftError("Scoped artifact size drifted: {}".format(path_text))


def scope_manifest_path(
    scopes_dir: Path,
    gate: str,
    digest: str,
) -> Path:
    return scopes_dir / "{}-{}.json".format(gate.casefold(), digest)


def create_scope(
    workspace_root: Path,
    run_id: str,
    gate: str,
    artifact_paths: Sequence[str],
    raw_values: Sequence[str],
    command: Optional[str],
) -> Dict[str, str]:
    run_id = validate_run_id(run_id)
    gate = validate_gate(gate)
    if command is not None:
        if not command.strip():
            raise GateContractError("--command cannot be empty.")
        validate_public_data(command, "command")
    values = parse_values(raw_values)
    if not artifact_paths and not values and command is None:
        raise GateContractError(
            "A scope requires at least one --artifact, --value, or --command."
        )
    artifacts = build_artifact_records(artifact_paths, workspace_root)
    manifest: Dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "run_id": run_id,
        "gate_id": gate,
        "artifacts": artifacts,
        "values": values,
        "command": command,
    }
    validate_public_data(values, "values")
    rendered = canonical_json_bytes(manifest)
    digest = sha256_bytes(rendered)
    run_dir = run_directory(workspace_root, run_id)
    scopes_dir = run_dir / "scopes"
    destination = scope_manifest_path(scopes_dir, gate, digest)
    with lock_run(run_dir, exclusive=True, create=True):
        for artifact in artifacts:
            verify_artifact_record(artifact, workspace_root)
        atomic_write(destination, rendered)
    return {
        "scope_file": display_path(destination, workspace_root),
        "scope_sha256": "sha256:{}".format(digest),
    }


def load_scope_manifest(path: Path) -> Tuple[Dict[str, Any], bytes]:
    try:
        raw = path.read_bytes()
    except FileNotFoundError as exc:
        raise GateDriftError("Scope manifest is missing: {}".format(path)) from exc
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise GateDriftError("Scope manifest is not valid UTF-8 JSON.") from exc
    if not isinstance(value, dict):
        raise GateDriftError("Scope manifest must contain one JSON object.")
    if canonical_json_bytes(value) != raw:
        raise GateDriftError("Scope manifest is not in canonical deterministic form.")
    return value, raw


def verify_scope(
    workspace_root: Path,
    run_id: str,
    gate: str,
    raw_scope_path: str,
    expected_scope_sha256: str,
) -> Dict[str, Any]:
    run_id = validate_run_id(run_id)
    gate = validate_gate(gate)
    run_dir = run_directory(workspace_root, run_id)
    scopes_dir = (run_dir / "scopes").resolve()
    candidate = resolve_stored_path(raw_scope_path, workspace_root)
    try:
        scope_path = candidate.resolve(strict=True)
    except FileNotFoundError as exc:
        raise GateDriftError("Scope manifest is missing: {}".format(raw_scope_path)) from exc
    if scope_path.parent != scopes_dir:
        raise GateContractError(
            "Scope manifest must be directly inside this run's scopes directory."
        )
    manifest, raw = load_scope_manifest(scope_path)
    actual_digest = sha256_bytes(raw)
    expected_digest = normalize_sha256(expected_scope_sha256)
    if "sha256:{}".format(actual_digest) != expected_digest:
        raise GateDriftError("Scope manifest SHA-256 drifted.")
    expected_name = scope_manifest_path(scopes_dir, gate, actual_digest).name
    if scope_path.name != expected_name:
        raise GateDriftError("Scope manifest filename does not match its digest.")
    if manifest.get("schema_version") != SCHEMA_VERSION:
        raise GateDriftError("Unsupported scope schema version.")
    if manifest.get("run_id") != run_id:
        raise GateDriftError("Scope run_id does not match the receipt.")
    if manifest.get("gate_id") != gate:
        raise GateDriftError("Scope gate_id does not match the receipt.")
    artifacts = manifest.get("artifacts")
    values = manifest.get("values")
    command = manifest.get("command")
    if not isinstance(artifacts, list):
        raise GateDriftError("Scope artifacts must be a list.")
    if not isinstance(values, dict):
        raise GateDriftError("Scope values must be an object.")
    if command is not None and not isinstance(command, str):
        raise GateDriftError("Scope command must be a string or null.")
    validate_public_data(values, "scope.values")
    if command is not None:
        validate_public_data(command, "scope.command")
    paths: List[str] = []
    for artifact in artifacts:
        if not isinstance(artifact, dict):
            raise GateDriftError("Every scope artifact must be an object.")
        path_text = artifact.get("path")
        if isinstance(path_text, str):
            paths.append(path_text)
        verify_artifact_record(artifact, workspace_root)
    if paths != sorted(set(paths)):
        raise GateDriftError("Scope artifacts are not uniquely sorted by path.")
    return {
        "scope_file": display_path(scope_path, workspace_root),
        "scope_sha256": expected_digest,
        "artifact_count": len(artifacts),
    }


def append_jsonl(path: Path, value: Mapping[str, Any]) -> None:
    rendered = canonical_json_bytes(value)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("ab") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            handle.write(rendered)
            handle.flush()
            os.fsync(handle.fileno())
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def validate_receipt_decision(
    gate: str,
    decision: str,
    confirmation: str,
    reason: Optional[str],
) -> None:
    if decision not in DECISIONS:
        raise GateContractError("Decision must be approved, rejected, or not_applicable.")
    if not confirmation.strip():
        raise GateContractError("Human confirmation is required.")
    validate_public_data(confirmation, "confirmation")
    if reason is not None:
        validate_public_data(reason, "reason")
    if decision in {"rejected", "not_applicable"} and not (reason and reason.strip()):
        raise GateContractError("{} receipts require --reason.".format(decision))
    if gate == "G9" and decision == "approved" and confirmation != "ACTIVATE":
        raise GateContractError("G9 approved confirmation must be exactly ACTIVATE.")


def record_receipt(
    workspace_root: Path,
    run_id: str,
    gate: str,
    decision: str,
    confirmation: str,
    scope_file: Optional[str],
    scope_sha256: Optional[str],
    reason: Optional[str],
    supersedes: Optional[str],
) -> Dict[str, Any]:
    run_id = validate_run_id(run_id)
    gate = validate_gate(gate)
    validate_receipt_decision(gate, decision, confirmation, reason)
    if bool(scope_file) != bool(scope_sha256):
        raise GateContractError("--scope-file and --scope-sha256 must be used together.")
    if decision == "approved" and not scope_file:
        raise GateContractError("Approved receipts require a verified scope.")
    if supersedes is not None:
        if not supersedes.strip():
            raise GateContractError("--supersedes cannot be empty.")
        validate_public_data(supersedes, "supersedes")
    run_dir = run_directory(workspace_root, run_id)
    scope: Optional[Dict[str, str]] = None
    with lock_run(run_dir, exclusive=True, create=True):
        if scope_file and scope_sha256:
            verified = verify_scope(
                workspace_root,
                run_id,
                gate,
                scope_file,
                scope_sha256,
            )
            scope = {
                "manifest_path": verified["scope_file"],
                "sha256": verified["scope_sha256"],
            }
        receipt: Dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "receipt_id": str(uuid.uuid4()),
            "run_id": run_id,
            "gate_id": gate,
            "decision": decision,
            "decided_by": "human",
            "decided_at": utc_now(),
            "scope": scope,
            "confirmation": confirmation,
            "reason": reason,
            "supersedes": supersedes,
        }
        append_jsonl(run_dir / "gates.jsonl", receipt)
    return {
        "receipt_id": receipt["receipt_id"],
        "gates_file": display_path(run_dir / "gates.jsonl", workspace_root),
        "scope_verified": scope is not None,
    }


def read_receipts(gates_path: Path) -> List[Dict[str, Any]]:
    if not gates_path.is_file():
        raise GateContractError("Gate ledger does not exist: {}".format(gates_path))
    receipts: List[Dict[str, Any]] = []
    with gates_path.open("rb") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_SH)
        try:
            lines = handle.read().splitlines()
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    for line_number, raw in enumerate(lines, 1):
        if not raw.strip():
            continue
        try:
            value = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise GateDriftError(
                "Invalid gate receipt JSON on line {}.".format(line_number)
            ) from exc
        if not isinstance(value, dict):
            raise GateDriftError(
                "Gate receipt line {} must contain an object.".format(line_number)
            )
        receipts.append(value)
    if not receipts:
        raise GateContractError("Gate ledger contains no receipts.")
    return receipts


def validate_receipt_contract(receipt: Mapping[str, Any], run_id: str) -> None:
    if receipt.get("schema_version") != SCHEMA_VERSION:
        raise GateDriftError("Unsupported receipt schema version.")
    if receipt.get("run_id") != run_id:
        raise GateDriftError("Receipt run_id does not match the requested run.")
    gate = receipt.get("gate_id")
    decision = receipt.get("decision")
    confirmation = receipt.get("confirmation")
    reason = receipt.get("reason")
    if not isinstance(gate, str) or gate not in GATES:
        raise GateDriftError("Receipt gate_id is invalid.")
    if not isinstance(decision, str) or decision not in DECISIONS:
        raise GateDriftError("Receipt decision is invalid.")
    if not isinstance(confirmation, str):
        raise GateDriftError("Receipt confirmation is invalid.")
    if reason is not None and not isinstance(reason, str):
        raise GateDriftError("Receipt reason is invalid.")
    try:
        validate_receipt_decision(gate, decision, confirmation, reason)
    except GateContractError as exc:
        raise GateDriftError(str(exc)) from exc
    if receipt.get("decided_by") != "human":
        raise GateDriftError("Receipt decided_by must be human.")
    receipt_id = receipt.get("receipt_id")
    if not isinstance(receipt_id, str) or not receipt_id:
        raise GateDriftError("Receipt receipt_id is invalid.")
    supersedes = receipt.get("supersedes")
    if supersedes is not None and not isinstance(supersedes, str):
        raise GateDriftError("Receipt supersedes is invalid.")


def verify_approved_receipt(
    workspace_root: Path,
    run_id: str,
    gate: str,
    receipt_id: str,
) -> Dict[str, str]:
    """Verify one current approved receipt and its complete hashed scope."""

    run_id = validate_run_id(run_id)
    gate = validate_gate(gate)
    requested_receipt_id = receipt_id.strip()
    if not requested_receipt_id:
        raise GateContractError("Receipt ID cannot be empty.")

    run_dir = run_directory(workspace_root, run_id)
    with lock_run(run_dir, exclusive=False, create=False):
        receipts = read_receipts(run_dir / "gates.jsonl")
        matches = [
            receipt
            for receipt in receipts
            if receipt.get("receipt_id") == requested_receipt_id
        ]
        if not matches:
            raise GateContractError(
                "Receipt {!r} was not found for run {!r}.".format(
                    requested_receipt_id, run_id
                )
            )
        if len(matches) != 1:
            raise GateDriftError(
                "Receipt ID {!r} appears more than once.".format(
                    requested_receipt_id
                )
            )

        receipt = matches[0]
        validate_receipt_contract(receipt, run_id)
        if receipt.get("gate_id") != gate:
            raise GateContractError(
                "Receipt {!r} belongs to {}, not {}.".format(
                    requested_receipt_id, receipt.get("gate_id"), gate
                )
            )
        if receipt.get("decision") != "approved":
            raise GateContractError(
                "Receipt {!r} is not approved.".format(requested_receipt_id)
            )

        gate_receipts = [
            candidate
            for candidate in receipts
            if candidate.get("gate_id") == gate
        ]
        if (
            not gate_receipts
            or gate_receipts[-1].get("receipt_id") != requested_receipt_id
        ):
            raise GateDriftError(
                "Receipt {!r} is not the latest {} decision.".format(
                    requested_receipt_id, gate
                )
            )

        scope = receipt.get("scope")
        if not isinstance(scope, dict):
            raise GateDriftError("Approved receipt has no scope.")
        manifest_path = scope.get("manifest_path")
        digest = scope.get("sha256")
        if not isinstance(manifest_path, str) or not isinstance(digest, str):
            raise GateDriftError("Receipt scope path/hash is invalid.")
        verified_scope = verify_scope(
            workspace_root,
            run_id,
            gate,
            manifest_path,
            digest,
        )

    return {
        "receipt_id": requested_receipt_id,
        "gate_id": gate,
        "decision": "approved",
        "scope_file": str(verified_scope["scope_file"]),
        "scope_sha256": str(verified_scope["scope_sha256"]),
    }


def select_receipts(
    receipts: Sequence[Dict[str, Any]],
    mode: str,
) -> List[Dict[str, Any]]:
    if mode == "all":
        return list(receipts)
    latest: Dict[str, Dict[str, Any]] = {}
    for receipt in receipts:
        gate = receipt.get("gate_id")
        if isinstance(gate, str):
            latest[gate] = receipt
    return [latest[gate] for gate in GATES if gate in latest]


def verify_receipts(
    workspace_root: Path,
    run_id: str,
    mode: str,
) -> Tuple[Dict[str, Any], bool]:
    run_id = validate_run_id(run_id)
    run_dir = run_directory(workspace_root, run_id)
    with lock_run(run_dir, exclusive=False, create=False):
        receipts = read_receipts(run_dir / "gates.jsonl")
        selected = select_receipts(receipts, mode)
        results: List[Dict[str, Any]] = []
        all_valid = True
        for receipt in selected:
            errors: List[str] = []
            try:
                validate_receipt_contract(receipt, run_id)
                scope = receipt.get("scope")
                if scope is None:
                    if receipt.get("decision") == "approved":
                        raise GateDriftError("Approved receipt has no scope.")
                elif not isinstance(scope, dict):
                    raise GateDriftError("Receipt scope must be an object or null.")
                else:
                    manifest_path = scope.get("manifest_path")
                    digest = scope.get("sha256")
                    if not isinstance(manifest_path, str) or not isinstance(digest, str):
                        raise GateDriftError("Receipt scope path/hash is invalid.")
                    verify_scope(
                        workspace_root,
                        run_id,
                        str(receipt["gate_id"]),
                        manifest_path,
                        digest,
                    )
            except (GateContractError, OSError) as exc:
                errors.append(str(exc))
                all_valid = False
            results.append(
                {
                    "receipt_id": receipt.get("receipt_id"),
                    "gate_id": receipt.get("gate_id"),
                    "decision": receipt.get("decision"),
                    "valid": not errors,
                    "errors": errors,
                }
            )
    summary = {
        "run_id": run_id,
        "mode": mode,
        "receipts_checked": len(selected),
        "valid": all_valid,
        "results": results,
    }
    return summary, all_valid


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Create and verify hashed human approval gate receipts."
    )
    subparsers = parser.add_subparsers(dest="command_name", required=True)

    scope_parser = subparsers.add_parser(
        "scope",
        help="Create a deterministic hashed scope manifest.",
    )
    scope_parser.add_argument("--run-id", required=True)
    scope_parser.add_argument("--gate", required=True, choices=GATES)
    scope_parser.add_argument("--artifact", action="append", default=[])
    scope_parser.add_argument(
        "--value",
        action="append",
        default=[],
        help="Repeatable key=JSON-or-string scoped value.",
    )
    scope_parser.add_argument("--command", help="Exact non-secret command under review.")

    record_parser = subparsers.add_parser(
        "record",
        help="Append one human gate decision to gates.jsonl.",
    )
    record_parser.add_argument("--run-id", required=True)
    record_parser.add_argument("--gate", required=True, choices=GATES)
    record_parser.add_argument("--decision", required=True, choices=DECISIONS)
    record_parser.add_argument("--confirmation", required=True)
    record_parser.add_argument("--scope-file")
    record_parser.add_argument("--scope-sha256")
    record_parser.add_argument("--reason")
    record_parser.add_argument("--supersedes")

    verify_parser = subparsers.add_parser(
        "verify",
        help="Verify latest or all gate receipts and their artifacts.",
    )
    verify_parser.add_argument("--run-id", required=True)
    selection = verify_parser.add_mutually_exclusive_group()
    selection.add_argument("--latest", action="store_true", help="Verify latest per gate.")
    selection.add_argument("--all", action="store_true", help="Verify every receipt.")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    workspace_root = Path.cwd().resolve()
    try:
        if args.command_name == "scope":
            output = create_scope(
                workspace_root,
                args.run_id,
                args.gate,
                args.artifact,
                args.value,
                args.command,
            )
            print(json.dumps(output, sort_keys=True))
            return 0
        if args.command_name == "record":
            output = record_receipt(
                workspace_root,
                args.run_id,
                args.gate,
                args.decision,
                args.confirmation,
                args.scope_file,
                args.scope_sha256,
                args.reason,
                args.supersedes,
            )
            print(json.dumps(output, sort_keys=True))
            return 0
        if args.command_name == "verify":
            mode = "all" if args.all else "latest"
            output, valid = verify_receipts(workspace_root, args.run_id, mode)
            print(json.dumps(output, sort_keys=True))
            return 0 if valid else 1
    except GateDriftError as exc:
        print("error: {}".format(exc), file=sys.stderr)
        return 1
    except (GateContractError, OSError, json.JSONDecodeError) as exc:
        print("error: {}".format(exc), file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
