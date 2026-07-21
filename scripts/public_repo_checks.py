#!/usr/bin/env python3
"""Deterministic, credential-free checks for a public repository checkout."""

from __future__ import annotations

import argparse
import ast
import os
import re
import subprocess
import sys
import tokenize
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple
from urllib.parse import unquote, urlsplit


MAX_TEXT_BYTES = 2 * 1024 * 1024
MAX_PYTHON_LINES = 999
SKIPPED_DIRECTORY_NAMES = {
    ".git",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".venv",
    "__pycache__",
    "node_modules",
    "venv",
}
SKIPPED_TOP_LEVEL = {
    "generated",
    "iterations",
    "output",
    "outputs",
}
GENERATED_MARKDOWN_TARGETS = {
    "MASTER_CONTEXT.md": "MASTER_CONTEXT.template.md",
}
INLINE_LINK_RE = re.compile(r"!?\[[^\]\n]*\]\((?P<target><[^>\n]+>|[^)\n]+)\)")
REFERENCE_LINK_RE = re.compile(
    r"^\s{0,3}\[[^\]\n]+\]:\s*(?P<target><[^>\n]+>|\S+)",
    re.MULTILINE,
)
FENCE_RE = re.compile(r"^\s{0,3}(?P<fence>`{3,}|~{3,})")
INLINE_CODE_RE = re.compile(r"`+[^`\n]*`+")
HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
SENSITIVE_ASSIGNMENT_RE = re.compile(
    r"^\s*(?:export\s+)?"
    r"(?P<name>[A-Z][A-Z0-9_]*(?:API_KEY|ACCESS_TOKEN|AUTH_TOKEN|BASIC_AUTH|"
    r"CLIENT_SECRET|PRIVATE_KEY|PASSWORD|SECRET|TOKEN))"
    r"\s*[:=]\s*(?P<value>.+?)\s*$",
    re.MULTILINE,
)
PLACEHOLDER_MARKERS = (
    "${{",
    "$(",
    "$env",
    "changeme",
    "dummy",
    "example",
    "fake",
    "fixture",
    "none",
    "offline",
    "os.getenv",
    "placeholder",
    "redacted",
    "replace",
    "test",
    "your_",
)


@dataclass(frozen=True)
class SecretRule:
    name: str
    pattern: re.Pattern[str]


@dataclass(frozen=True)
class Finding:
    location: str
    rule: str


SECRET_RULES = (
    SecretRule("private-key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
    SecretRule("aws-access-key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    SecretRule("github-token", re.compile(r"\bgh[pousr]_[A-Za-z0-9_]{20,}\b")),
    SecretRule(
        "github-fine-grained-token",
        re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
    ),
    SecretRule("google-api-key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    SecretRule("slack-token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{16,}\b")),
    SecretRule("stripe-live-key", re.compile(r"\b[rs]k_live_[A-Za-z0-9]{16,}\b")),
    SecretRule(
        "openai-key",
        re.compile(r"\bsk-(?!ant-)(?:proj-)?[A-Za-z0-9_-]{20,}\b"),
    ),
    SecretRule("anthropic-key", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}\b")),
    SecretRule("npm-token", re.compile(r"\bnpm_[A-Za-z0-9]{20,}\b")),
    SecretRule("meta-token", re.compile(r"\bEAA[A-Za-z0-9]{30,}\b")),
)


def run_git(
    root: Path,
    arguments: Sequence[str],
    *,
    input_bytes: Optional[bytes] = None,
) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        ["git", "-C", str(root), *arguments],
        input=input_bytes,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )


def is_git_checkout(root: Path) -> bool:
    result = run_git(root, ["rev-parse", "--is-inside-work-tree"])
    return result.returncode == 0 and result.stdout.strip() == b"true"


def should_skip(path: PurePosixPath) -> bool:
    parts = path.parts
    if not parts:
        return True
    if any(part in SKIPPED_DIRECTORY_NAMES for part in parts):
        return True
    if parts[0] in SKIPPED_TOP_LEVEL:
        return True
    if (
        parts[0] == "references"
        and len(parts) > 1
        and path.as_posix() != "references/README.md"
    ):
        return True
    if parts[0] == ".cursor" and len(parts) > 1:
        if parts[1] == "skills" or parts[1].startswith(".skills-"):
            return True
    name = parts[-1]
    if name == "MASTER_CONTEXT.md" or name == ".env":
        return True
    if name.startswith(".env.") and name != ".env.example":
        return True
    return False


def git_visible_files(root: Path) -> List[Tuple[PurePosixPath, Path]]:
    result = run_git(
        root,
        ["ls-files", "-z", "--cached", "--others", "--exclude-standard"],
    )
    if result.returncode != 0:
        raise RuntimeError("git ls-files failed")
    files: List[Tuple[PurePosixPath, Path]] = []
    for raw_path in result.stdout.split(b"\0"):
        if not raw_path:
            continue
        relative_text = raw_path.decode("utf-8", errors="surrogateescape")
        relative = PurePosixPath(relative_text)
        candidate = root / relative
        if candidate.is_file():
            files.append((relative, candidate))
    return files


def repository_files(root: Path) -> List[Path]:
    files: Set[Path] = set()
    if is_git_checkout(root):
        for relative, candidate in git_visible_files(root):
            if not should_skip(relative):
                files.add(candidate)
    else:
        for directory, directory_names, file_names in os.walk(root):
            directory_path = Path(directory)
            relative_directory = directory_path.relative_to(root)
            directory_names[:] = [
                name
                for name in directory_names
                if not should_skip(
                    PurePosixPath((relative_directory / name).as_posix())
                )
            ]
            for name in file_names:
                candidate = directory_path / name
                relative = PurePosixPath(candidate.relative_to(root).as_posix())
                if not should_skip(relative) and candidate.is_file():
                    files.add(candidate)
    return sorted(files, key=lambda path: path.relative_to(root).as_posix())


def repository_secret_files(root: Path, source_files: Sequence[Path]) -> List[Path]:
    if not is_git_checkout(root):
        return list(source_files)
    return sorted(
        (candidate for _relative, candidate in git_visible_files(root)),
        key=lambda path: path.relative_to(root).as_posix(),
    )


def display_path(root: Path, path: Path) -> str:
    return path.relative_to(root).as_posix()


def read_source(path: Path) -> str:
    with tokenize.open(str(path)) as handle:
        return handle.read()


def check_python(root: Path, files: Sequence[Path]) -> Tuple[int, List[str]]:
    python_files = [path for path in files if path.suffix == ".py"]
    failures: List[str] = []
    for path in python_files:
        relative = display_path(root, path)
        try:
            source = read_source(path)
            compile(source, relative, "exec", dont_inherit=True)
            ast.parse(source, filename=relative, feature_version=(3, 9))
        except (OSError, SyntaxError, UnicodeError) as exc:
            failures.append("{}: Python compile/3.9 parse failed ({})".format(relative, type(exc).__name__))
            continue
        line_count = len(source.splitlines())
        if line_count > MAX_PYTHON_LINES:
            failures.append(
                "{}: {} lines exceeds the {}-line module limit".format(
                    relative,
                    line_count,
                    MAX_PYTHON_LINES,
                )
            )
    return len(python_files), failures


def check_shell(root: Path, files: Sequence[Path]) -> Tuple[int, List[str]]:
    shell_files = [path for path in files if path.suffix == ".sh"]
    failures: List[str] = []
    for path in shell_files:
        completed = subprocess.run(
            ["bash", "-n", str(path)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        if completed.returncode != 0:
            failures.append("{}: Bash syntax check failed".format(display_path(root, path)))
    return len(shell_files), failures


def strip_markdown_code(text: str) -> str:
    text = HTML_COMMENT_RE.sub("", text)
    output: List[str] = []
    active_fence: Optional[str] = None
    for line in text.splitlines():
        match = FENCE_RE.match(line)
        if match:
            fence = match.group("fence")
            if active_fence is None:
                active_fence = fence
            elif fence[0] == active_fence[0] and len(fence) >= len(active_fence):
                active_fence = None
            output.append("")
            continue
        if active_fence is not None:
            output.append("")
        else:
            output.append(INLINE_CODE_RE.sub("", line))
    return "\n".join(output)


def link_target(raw_target: str) -> Optional[str]:
    target = raw_target.strip()
    if target.startswith("<") and target.endswith(">"):
        target = target[1:-1].strip()
    else:
        title_match = re.match(r"^(?P<path>\S+?)(?:\s+[\"'(].*)?$", target)
        if title_match:
            target = title_match.group("path")
    target = target.replace(r"\(", "(").replace(r"\)", ")").replace(r"\ ", " ")
    if not target or target.startswith("#") or target.startswith("//"):
        return None
    parsed = urlsplit(target)
    if parsed.scheme or parsed.netloc:
        return None
    path_only = target.split("#", 1)[0].split("?", 1)[0]
    if not path_only or any(marker in path_only for marker in ("{", "}", "$", "*")):
        return None
    return unquote(path_only)


def case_sensitive_exists(root: Path, candidate: Path) -> bool:
    if not candidate.exists():
        return False
    try:
        relative = candidate.relative_to(root)
    except ValueError:
        return False
    current = root
    for part in relative.parts:
        try:
            names = {entry.name for entry in current.iterdir()}
        except OSError:
            return False
        if part not in names:
            return False
        current = current / part
    return True


def markdown_target_exists(root: Path, markdown_path: Path, target: str) -> bool:
    if target.startswith("/"):
        candidate = (root / target.lstrip("/")).resolve()
    else:
        candidate = (markdown_path.parent / target).resolve()
    root_resolved = root.resolve()
    try:
        relative = candidate.relative_to(root_resolved).as_posix()
    except ValueError:
        return False
    if case_sensitive_exists(root_resolved, candidate):
        return True
    fallback = GENERATED_MARKDOWN_TARGETS.get(relative)
    return bool(fallback and case_sensitive_exists(root_resolved, root_resolved / fallback))


def check_markdown_links(root: Path, files: Sequence[Path]) -> Tuple[int, List[str]]:
    markdown_files = [path for path in files if path.suffix.casefold() in {".md", ".mdc"}]
    failures: List[str] = []
    for path in markdown_files:
        relative = display_path(root, path)
        try:
            source = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            failures.append("{}: Markdown read failed ({})".format(relative, type(exc).__name__))
            continue
        rendered = strip_markdown_code(source)
        matches = list(INLINE_LINK_RE.finditer(rendered))
        matches.extend(REFERENCE_LINK_RE.finditer(rendered))
        for match in sorted(matches, key=lambda item: item.start()):
            target = link_target(match.group("target"))
            if target is None:
                continue
            if markdown_target_exists(root, path, target):
                continue
            line_number = rendered.count("\n", 0, match.start()) + 1
            failures.append(
                "{}:{}: missing relative link target {}".format(
                    relative,
                    line_number,
                    target,
                )
            )
    return len(markdown_files), failures


def text_from_bytes(content: bytes) -> Optional[str]:
    if len(content) > MAX_TEXT_BYTES or b"\0" in content:
        return None
    return content.decode("utf-8", errors="replace")


def line_number(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def assignment_is_placeholder(value: str) -> bool:
    cleaned = value.strip().rstrip(",").strip()
    if cleaned[:1] in {"'", '"'}:
        quote = cleaned[0]
        closing = cleaned.find(quote, 1)
        cleaned = cleaned[1:closing] if closing > 0 else cleaned[1:]
    else:
        cleaned = cleaned.split(" #", 1)[0].strip()
    lowered = cleaned.casefold()
    if not cleaned:
        return True
    if cleaned.startswith("$") or cleaned.startswith("<") or cleaned.endswith("..."):
        return True
    if any(marker in lowered for marker in PLACEHOLDER_MARKERS):
        return True
    return len(cleaned) < 8


def secret_findings(text: str, location: str) -> List[Finding]:
    findings: List[Finding] = []
    seen: Set[Tuple[str, int]] = set()
    for rule in SECRET_RULES:
        for match in rule.pattern.finditer(text):
            at_line = line_number(text, match.start())
            key = (rule.name, at_line)
            if key not in seen:
                findings.append(Finding("{}:{}".format(location, at_line), rule.name))
                seen.add(key)
    for match in SENSITIVE_ASSIGNMENT_RE.finditer(text):
        value = match.group("value")
        if assignment_is_placeholder(value):
            continue
        at_line = line_number(text, match.start())
        rule_name = "literal-secret-assignment:{}".format(match.group("name"))
        key = (rule_name, at_line)
        if key not in seen:
            findings.append(Finding("{}:{}".format(location, at_line), rule_name))
            seen.add(key)
    return findings


def check_worktree_secrets(root: Path, files: Sequence[Path]) -> Tuple[int, List[Finding]]:
    scanned = 0
    findings: List[Finding] = []
    for path in files:
        try:
            text = text_from_bytes(path.read_bytes())
        except OSError:
            continue
        if text is None:
            continue
        scanned += 1
        findings.extend(secret_findings(text, display_path(root, path)))
    return scanned, findings


def history_blob_records(root: Path) -> Tuple[List[Tuple[str, str, bytes]], Optional[str]]:
    objects = run_git(root, ["rev-list", "--objects", "--all"])
    if objects.returncode != 0:
        return [], "git rev-list failed"
    object_paths: Dict[str, str] = {}
    object_ids: List[str] = []
    for raw_line in objects.stdout.decode("utf-8", errors="replace").splitlines():
        object_id, separator, path = raw_line.partition(" ")
        if not object_id or object_id in object_paths:
            continue
        object_ids.append(object_id)
        object_paths[object_id] = path if separator else "(unpathed object)"
    if not object_ids:
        return [], None
    batch_input = ("\n".join(object_ids) + "\n").encode("ascii")
    batch = run_git(root, ["cat-file", "--batch"], input_bytes=batch_input)
    if batch.returncode != 0:
        return [], "git cat-file --batch failed"

    records: List[Tuple[str, str, bytes]] = []
    payload = batch.stdout
    cursor = 0
    for requested_id in object_ids:
        header_end = payload.find(b"\n", cursor)
        if header_end < 0:
            return [], "git cat-file returned a truncated header"
        header = payload[cursor:header_end].decode("ascii", errors="replace")
        cursor = header_end + 1
        fields = header.split()
        if len(fields) < 3 or fields[1] == "missing":
            return [], "git cat-file returned an unexpected object header"
        try:
            size = int(fields[2])
        except ValueError:
            return [], "git cat-file returned an invalid object size"
        content = payload[cursor : cursor + size]
        cursor += size + 1
        if fields[1] == "blob":
            records.append(
                (
                    requested_id,
                    object_paths.get(requested_id, "(unknown path)"),
                    content,
                )
            )
    return records, None


def check_history_secrets(root: Path) -> Tuple[int, List[Finding], Optional[str]]:
    records, error = history_blob_records(root)
    if error:
        return 0, [], error
    findings: List[Finding] = []
    seen: Set[Tuple[str, str]] = set()
    scanned = 0
    for object_id, path, content in records:
        text = text_from_bytes(content)
        if text is None:
            continue
        scanned += 1
        for finding in secret_findings(text, path):
            key = (object_id, finding.rule)
            if key in seen:
                continue
            seen.add(key)
            findings.append(
                Finding(
                    "history:{}:{}".format(object_id[:12], finding.location),
                    finding.rule,
                )
            )
    return scanned, findings, None


def print_failures(title: str, failures: Iterable[str]) -> int:
    collected = list(failures)
    if not collected:
        return 0
    print("{}: FAIL ({} finding{})".format(title, len(collected), "" if len(collected) == 1 else "s"))
    for failure in collected:
        print("  - {}".format(failure))
    return len(collected)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Run Python 3.9 compile, shell syntax, Markdown relative-link, "
            "module-size, and credential-safe secret-history checks."
        )
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=Path(__file__).resolve().parents[1],
        help="Repository root (defaults to this script's parent repository)",
    )
    parser.add_argument(
        "--no-history",
        action="store_true",
        help="Skip Git-history secret scanning (working-tree scan still runs)",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    root = args.root.resolve()
    try:
        files = repository_files(root)
        secret_files = repository_secret_files(root, files)
    except RuntimeError as exc:
        print("Public repository checks: FAIL ({})".format(exc), file=sys.stderr)
        return 1

    failure_count = 0
    python_count, python_failures = check_python(root, files)
    failure_count += print_failures("Python compile/3.9 compatibility", python_failures)
    if not python_failures:
        print("Python compile/3.9 compatibility: PASS ({} files)".format(python_count))

    shell_count, shell_failures = check_shell(root, files)
    failure_count += print_failures("Bash syntax", shell_failures)
    if not shell_failures:
        print("Bash syntax: PASS ({} files)".format(shell_count))

    markdown_count, markdown_failures = check_markdown_links(root, files)
    failure_count += print_failures("Markdown relative links", markdown_failures)
    if not markdown_failures:
        print("Markdown relative links: PASS ({} files)".format(markdown_count))

    worktree_count, worktree_findings = check_worktree_secrets(root, secret_files)
    failure_count += print_failures(
        "Working-tree secret scan",
        (
            "{} [{}]".format(finding.location, finding.rule)
            for finding in worktree_findings
        ),
    )
    if not worktree_findings:
        print("Working-tree secret scan: PASS ({} text files)".format(worktree_count))

    if args.no_history or not is_git_checkout(root):
        print("Git-history secret scan: SKIP (no Git history requested/available)")
    else:
        history_count, history_findings, history_error = check_history_secrets(root)
        if history_error:
            failure_count += print_failures(
                "Git-history secret scan",
                [history_error],
            )
        else:
            failure_count += print_failures(
                "Git-history secret scan",
                (
                    "{} [{}]".format(finding.location, finding.rule)
                    for finding in history_findings
                ),
            )
            if not history_findings:
                print("Git-history secret scan: PASS ({} text blobs)".format(history_count))

    if failure_count:
        print("Public repository checks: FAIL ({} total findings)".format(failure_count))
        return 1
    print("Public repository checks: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
