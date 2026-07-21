#!/usr/bin/env python3
"""Focused tests for deterministic public-repository checks."""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


SCRIPTS_DIR = Path(__file__).resolve().parents[1]
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import public_repo_checks as checks  # noqa: E402


class FileInventoryTests(unittest.TestCase):
    def test_local_and_generated_artifacts_are_excluded_without_git(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            included = (
                root / "scripts" / "example.py",
                root / ".env.example",
                root / "references" / "README.md",
            )
            excluded = (
                root / ".env",
                root / "MASTER_CONTEXT.md",
                root / "outputs" / "result.json",
                root / "references" / "private.png",
                root / ".cursor" / "skills" / "generated" / "SKILL.md",
            )
            for path in (*included, *excluded):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("fixture\n", encoding="utf-8")

            discovered = set(checks.repository_files(root))

            self.assertTrue(set(included).issubset(discovered))
            self.assertTrue(set(excluded).isdisjoint(discovered))


class MarkdownLinkTests(unittest.TestCase):
    def test_valid_links_pass_and_code_examples_are_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            docs = root / "docs"
            docs.mkdir()
            (docs / "target.md").write_text("# Target\n", encoding="utf-8")
            source = docs / "source.md"
            source.write_text(
                "[target](target.md#heading)\n"
                "[external](https://example.com)\n"
                "```\n[example](missing.md)\n```\n",
                encoding="utf-8",
            )

            count, failures = checks.check_markdown_links(root, [source])

            self.assertEqual(count, 1)
            self.assertEqual(failures, [])

    def test_missing_relative_link_reports_path_without_file_contents(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source.md"
            source.write_text("[private label](missing.md)\n", encoding="utf-8")

            _count, failures = checks.check_markdown_links(root, [source])

            self.assertEqual(len(failures), 1)
            self.assertIn("source.md:1", failures[0])
            self.assertIn("missing.md", failures[0])
            self.assertNotIn("private label", failures[0])

    def test_generated_master_context_uses_public_template_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "MASTER_CONTEXT.template.md").write_text(
                "# Template\n",
                encoding="utf-8",
            )
            source = root / "AGENTS.md"
            source.write_text(
                "[context](MASTER_CONTEXT.md)\n",
                encoding="utf-8",
            )

            _count, failures = checks.check_markdown_links(root, [source])

            self.assertEqual(failures, [])


class SecretScanTests(unittest.TestCase):
    def test_force_tracked_ignored_file_is_scanned_before_commit(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            subprocess.run(
                ["git", "init", "-q", str(root)],
                check=True,
                stdout=subprocess.DEVNULL,
            )
            (root / ".gitignore").write_text(".env\n", encoding="utf-8")
            secret = "AK" + "IA" + ("C" * 16)
            env_file = root / ".env"
            env_file.write_text(
                "AWS_ACCESS_TOKEN={}\n".format(secret),
                encoding="utf-8",
            )
            subprocess.run(
                ["git", "-C", str(root), "add", "-f", ".env"],
                check=True,
            )

            source_files = checks.repository_files(root)
            secret_files = checks.repository_secret_files(root, source_files)
            _scanned, findings = checks.check_worktree_secrets(
                root,
                secret_files,
            )

            self.assertIn(env_file, secret_files)
            self.assertTrue(findings)
            self.assertNotIn(secret, repr(findings))

    def test_high_confidence_secret_is_detected_without_echoing_value(self) -> None:
        secret = "AK" + "IA" + ("A" * 16)
        findings = checks.secret_findings(
            "AWS_ACCESS_TOKEN={}\n".format(secret),
            "fixture.env",
        )

        self.assertTrue(findings)
        rendered = repr(findings)
        self.assertIn("aws-access-key", rendered)
        self.assertNotIn(secret, rendered)

    def test_placeholder_assignment_is_ignored(self) -> None:
        findings = checks.secret_findings(
            "ARCADS_API_KEY='your_key_here'\n",
            ".env.example",
        )

        self.assertEqual(findings, [])

    def test_removed_secret_is_still_detected_in_git_history(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            subprocess.run(
                ["git", "init", "-q", str(root)],
                check=True,
                stdout=subprocess.DEVNULL,
            )
            secret = "AK" + "IA" + ("B" * 16)
            tracked = root / "config.env"
            tracked.write_text(
                "AWS_ACCESS_TOKEN={}\n".format(secret),
                encoding="utf-8",
            )
            subprocess.run(["git", "-C", str(root), "add", "config.env"], check=True)
            subprocess.run(
                [
                    "git",
                    "-C",
                    str(root),
                    "-c",
                    "user.name=CI Fixture",
                    "-c",
                    "user.email=ci@example.invalid",
                    "commit",
                    "-qm",
                    "add fixture",
                ],
                check=True,
            )
            tracked.write_text("AWS_ACCESS_TOKEN=your_token_here\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(root), "add", "config.env"], check=True)
            subprocess.run(
                [
                    "git",
                    "-C",
                    str(root),
                    "-c",
                    "user.name=CI Fixture",
                    "-c",
                    "user.email=ci@example.invalid",
                    "commit",
                    "-qm",
                    "remove fixture",
                ],
                check=True,
            )

            scanned, findings, error = checks.check_history_secrets(root)

            self.assertIsNone(error)
            self.assertGreater(scanned, 0)
            self.assertTrue(findings)
            self.assertNotIn(secret, repr(findings))


class PythonCompatibilityTests(unittest.TestCase):
    def test_python_310_syntax_is_rejected_by_python_39_parser(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "future_syntax.py"
            source.write_text(
                "match value:\n"
                "    case _:\n"
                "        pass\n",
                encoding="utf-8",
            )

            count, failures = checks.check_python(root, [source])

            self.assertEqual(count, 1)
            self.assertEqual(len(failures), 1)
            self.assertIn("Python compile/3.9 parse failed", failures[0])


if __name__ == "__main__":
    unittest.main()
