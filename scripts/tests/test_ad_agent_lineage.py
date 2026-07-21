#!/usr/bin/env python3
"""Offline unit tests for scripts/lib/ad_agent_lineage.py."""

from __future__ import annotations

import fcntl
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

LIB_DIR = Path(__file__).resolve().parents[1] / "lib"
SCRIPTS_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = SCRIPTS_DIR.parent
MODULE_PATH = LIB_DIR / "ad_agent_lineage.py"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import _bootstrap  # noqa: E402
import ad_agent_lineage as lineage  # noqa: E402


def run_cli(
    *args: str,
    ledger: Path | None = None,
    runs_dir: Path | None = None,
) -> subprocess.CompletedProcess[str]:
    command = [sys.executable, str(MODULE_PATH)]
    if ledger is not None:
        command.extend(["--ledger", str(ledger)])
    if runs_dir is not None:
        command.extend(["--runs-dir", str(runs_dir)])
    command.extend(args)
    environment = dict(os.environ)
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    return subprocess.run(
        command,
        cwd=str(REPO_ROOT),
        env=environment,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )


class LineageTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        root = Path(self.temporary.name)
        self.ledger = root / "lineage.jsonl"
        self.runs_dir = root / "runs"


class HelperFunctionTests(unittest.TestCase):
    def test_slugify_normalizes_product_names(self) -> None:
        self.assertEqual(lineage.slugify("Acme Labs Pro!"), "acme-labs-pro")

    def test_make_run_id_includes_timestamp_and_slug(self) -> None:
        run_id = lineage.make_run_id("Acme Labs")
        self.assertRegex(run_id, r"^\d{8}-\d{6}-acme-labs$")


class AppendEventTests(LineageTestCase):
    def test_append_event_writes_required_fields(self) -> None:
        event = lineage.append_event(
            "test-run",
            "run.created",
            {"product": "Widget"},
            self.ledger,
        )
        self.assertEqual(event["run_id"], "test-run")
        self.assertEqual(event["event_type"], "run.created")
        self.assertIn("event_id", event)
        self.assertIn("recorded_at", event)
        stored = json.loads(self.ledger.read_text(encoding="utf-8").strip())
        self.assertEqual(stored["data"], {"product": "Widget"})

    def test_append_event_rejects_unknown_type(self) -> None:
        with self.assertRaisesRegex(ValueError, "Unsupported event type"):
            lineage.append_event("test-run", "bogus.type", {}, self.ledger)

    def test_append_event_rejects_blank_run_id(self) -> None:
        with self.assertRaisesRegex(ValueError, "run_id is required"):
            lineage.append_event("   ", "run.created", {}, self.ledger)

    def test_append_event_rejects_non_object_data(self) -> None:
        with self.assertRaisesRegex(TypeError, "event data must be a JSON object"):
            lineage.append_event("test-run", "run.created", [], self.ledger)  # type: ignore[arg-type]

    def test_append_event_rejects_nested_sensitive_key_before_write(self) -> None:
        with self.assertRaisesRegex(ValueError, "Sensitive key names"):
            lineage.append_event(
                "test-run",
                "run.created",
                {
                    "product": "Widget",
                    "integration": {
                        "credentials": {
                            "api_key": "not-for-lineage",
                        }
                    },
                },
                self.ledger,
            )
        self.assertFalse(self.ledger.exists())

    def test_append_event_rejects_credential_like_text_before_write(self) -> None:
        fake_token = "ghp_" + ("a" * 24)
        with self.assertRaisesRegex(ValueError, "Credential-like text"):
            lineage.append_event(
                "test-run",
                "run.created",
                {"notes": "debug token was {}".format(fake_token)},
                self.ledger,
            )
        self.assertFalse(self.ledger.exists())

    def test_append_event_accepts_normal_ids_urls_and_paths(self) -> None:
        payload = {
            "ad_id": "120012345678901",
            "asset_id": "7c0bb8ac-7359-4f93-b986-b59c09c33140",
            "destination": "https://example.com/offers/summer?utm_source=meta",
            "deployment_results_path": (
                "outputs/meta-ads/2026-07-12/deployment_results.json"
            ),
            "artifact_paths": [
                "outputs/ad-agent/orchestrator/run-1/scopes/g9.json",
                "references/products/widget.png",
            ],
        }
        event = lineage.append_event(
            "test-run",
            "ad.deployed",
            payload,
            self.ledger,
        )
        self.assertEqual(event["data"], payload)


class ReadEventsTests(LineageTestCase):
    def test_read_events_returns_empty_for_missing_ledger(self) -> None:
        self.assertEqual(lineage.read_events(self.ledger), [])

    def test_read_events_filters_by_run_id(self) -> None:
        lineage.append_event("run-a", "run.created", {"product": "A"}, self.ledger)
        lineage.append_event("run-b", "run.created", {"product": "B"}, self.ledger)
        lineage.append_event(
            "run-a",
            "research.completed",
            {"report": "a.json"},
            self.ledger,
        )
        filtered = lineage.read_events(self.ledger, "run-a")
        self.assertEqual(len(filtered), 2)
        self.assertTrue(all(event["run_id"] == "run-a" for event in filtered))

    def test_read_events_raises_on_invalid_json(self) -> None:
        self.ledger.write_text('{"valid": true}\nnot-json\n', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, r"Invalid JSON in .* line 2"):
            lineage.read_events(self.ledger)


class CompileRunTests(LineageTestCase):
    def test_compile_run_groups_events_by_type(self) -> None:
        lineage.append_event(
            "compile-run",
            "run.created",
            {"product": "Widget", "objective": "CONVERSIONS"},
            self.ledger,
        )
        lineage.append_event(
            "compile-run",
            "concept.created",
            {"concept_id": "c1"},
            self.ledger,
        )
        lineage.append_event(
            "compile-run",
            "asset.generated",
            {"asset_id": "a1"},
            self.ledger,
        )
        compiled = lineage.compile_run(lineage.read_events(self.ledger, "compile-run"))
        self.assertEqual(compiled["run_id"], "compile-run")
        self.assertEqual(compiled["run"]["product"], "Widget")
        self.assertEqual(len(compiled["concepts"]), 1)
        self.assertEqual(len(compiled["assets"]), 1)
        self.assertFalse(compiled["completed"])

    def test_compile_run_marks_completed_when_terminal_event_exists(self) -> None:
        lineage.append_event("done-run", "run.created", {"product": "X"}, self.ledger)
        lineage.append_event("done-run", "run.completed", {"status": "ok"}, self.ledger)
        compiled = lineage.compile_run(lineage.read_events(self.ledger, "done-run"))
        self.assertTrue(compiled["completed"])


class WriteManifestTests(LineageTestCase):
    def test_write_manifest_creates_json_for_run(self) -> None:
        lineage.append_event("manifest-run", "run.created", {"product": "X"}, self.ledger)
        destination = lineage.write_manifest(
            "manifest-run",
            self.ledger,
            self.runs_dir,
        )
        self.assertEqual(destination.resolve(), (self.runs_dir / "manifest-run.json").resolve())
        payload = json.loads(destination.read_text(encoding="utf-8"))
        self.assertEqual(payload["run_id"], "manifest-run")
        self.assertFalse(destination.with_suffix(".json.tmp").exists())

    def test_write_manifest_raises_when_run_missing(self) -> None:
        with self.assertRaisesRegex(ValueError, "No events found for run_id=missing"):
            lineage.write_manifest("missing", self.ledger, self.runs_dir)

    def test_write_manifest_rejects_secret_in_legacy_ledger(self) -> None:
        legacy_event = {
            "event_id": "legacy-event",
            "run_id": "legacy-run",
            "event_type": "run.created",
            "recorded_at": "2026-07-12T12:00:00+00:00",
            "data": {
                "product": "Widget",
                "metadata": {"client_secret": "must-not-persist"},
            },
        }
        self.ledger.write_text(
            json.dumps(legacy_event) + "\n",
            encoding="utf-8",
        )
        with self.assertRaisesRegex(ValueError, "Sensitive key names"):
            lineage.write_manifest("legacy-run", self.ledger, self.runs_dir)
        self.assertFalse((self.runs_dir / "legacy-run.json").exists())


class LoadDataTests(LineageTestCase):
    def test_load_data_parses_inline_json(self) -> None:
        self.assertEqual(lineage.load_data('{"foo": 1}', None), {"foo": 1})

    def test_load_data_parses_file_json(self) -> None:
        data_file = Path(self.temporary.name) / "payload.json"
        data_file.write_text('{"from": "file"}', encoding="utf-8")
        self.assertEqual(lineage.load_data(None, data_file), {"from": "file"})

    def test_load_data_rejects_both_sources(self) -> None:
        data_file = Path(self.temporary.name) / "payload.json"
        data_file.write_text("{}", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Use either --data or --data-file"):
            lineage.load_data("{}", data_file)

    def test_load_data_rejects_non_object_json(self) -> None:
        with self.assertRaisesRegex(ValueError, "Event data must be a JSON object"):
            lineage.load_data("[1, 2, 3]", None)


class FileLockingTests(LineageTestCase):
    def test_append_event_acquires_and_releases_exclusive_lock(self) -> None:
        with mock.patch("ad_agent_lineage.fcntl.flock") as flock_mock:
            lineage.append_event("lock-run", "run.created", {}, self.ledger)
            self.assertEqual(len(flock_mock.call_args_list), 2)
            self.assertEqual(flock_mock.call_args_list[0][0][1], fcntl.LOCK_EX)
            self.assertEqual(flock_mock.call_args_list[1][0][1], fcntl.LOCK_UN)

    def test_concurrent_appends_preserve_valid_jsonl(self) -> None:
        run_id = "concurrent-run"
        lineage.append_event(run_id, "run.created", {"product": "X"}, self.ledger)
        errors: list[BaseException] = []
        barrier = threading.Barrier(8)

        def worker(index: int) -> None:
            try:
                barrier.wait(timeout=5)
                lineage.append_event(
                    run_id,
                    "concept.created",
                    {"concept_id": f"c{index}"},
                    self.ledger,
                )
            except BaseException as exc:  # pragma: no cover - surfaced via errors list
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(index,)) for index in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        self.assertEqual(errors, [])
        for line in self.ledger.read_text(encoding="utf-8").splitlines():
            json.loads(line)
        concept_events = [
            event
            for event in lineage.read_events(self.ledger, run_id)
            if event["event_type"] == "concept.created"
        ]
        self.assertEqual(len(concept_events), 8)


class CliInitTests(LineageTestCase):
    def test_init_creates_run_and_manifest(self) -> None:
        completed = run_cli(
            "init",
            "--product",
            "Test Product",
            "--objective",
            "CONVERSIONS",
            "--run-id",
            "cli-init-run",
            "--hypothesis",
            "Hook test",
            ledger=self.ledger,
            runs_dir=self.runs_dir,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        payload = json.loads(completed.stdout)
        self.assertEqual(payload["run_id"], "cli-init-run")
        manifest_path = Path(payload["manifest"])
        self.assertTrue(manifest_path.exists())
        events = lineage.read_events(self.ledger, "cli-init-run")
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["event_type"], "run.created")
        self.assertEqual(events[0]["data"]["hypothesis"], "Hook test")

    def test_init_omits_null_optional_fields(self) -> None:
        completed = run_cli(
            "init",
            "--product",
            "Slim Run",
            "--objective",
            "TRAFFIC",
            "--run-id",
            "cli-slim-run",
            ledger=self.ledger,
            runs_dir=self.runs_dir,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        event = lineage.read_events(self.ledger, "cli-slim-run")[0]
        self.assertEqual(
            set(event["data"].keys()),
            {"product", "objective"},
        )


class CliEventTests(LineageTestCase):
    def setUp(self) -> None:
        super().setUp()
        lineage.append_event(
            "cli-event-run",
            "run.created",
            {"product": "Widget"},
            self.ledger,
        )

    def test_event_appends_lifecycle_event_and_refreshes_manifest(self) -> None:
        completed = run_cli(
            "event",
            "--run-id",
            "cli-event-run",
            "--type",
            "research.completed",
            "--data",
            '{"report_path":"research/report.json"}',
            ledger=self.ledger,
            runs_dir=self.runs_dir,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        payload = json.loads(completed.stdout)
        manifest = json.loads(Path(payload["manifest"]).read_text(encoding="utf-8"))
        self.assertEqual(len(manifest["research"]), 1)
        self.assertEqual(
            manifest["research"][0]["data"]["report_path"],
            "research/report.json",
        )

    def test_event_rejects_invalid_inline_json(self) -> None:
        completed = run_cli(
            "event",
            "--run-id",
            "cli-event-run",
            "--type",
            "concept.created",
            "--data",
            "not-json",
            ledger=self.ledger,
            runs_dir=self.runs_dir,
        )
        self.assertEqual(completed.returncode, 2)
        self.assertIn("error:", completed.stderr.casefold())

    def test_event_cli_rejects_secret_data_without_appending(self) -> None:
        completed = run_cli(
            "event",
            "--run-id",
            "cli-event-run",
            "--type",
            "research.completed",
            "--data",
            '{"details":{"access_token":"must-not-persist"}}',
            ledger=self.ledger,
            runs_dir=self.runs_dir,
        )
        self.assertEqual(completed.returncode, 2)
        self.assertIn("Sensitive key names", completed.stderr)
        events = lineage.read_events(self.ledger, "cli-event-run")
        self.assertEqual(len(events), 1)
        self.assertNotIn("must-not-persist", self.ledger.read_text(encoding="utf-8"))


class CliShowTests(LineageTestCase):
    def setUp(self) -> None:
        super().setUp()
        lineage.append_event("show-a", "run.created", {"product": "A"}, self.ledger)
        lineage.append_event("show-b", "run.created", {"product": "B"}, self.ledger)

    def test_show_without_run_id_lists_all_events(self) -> None:
        completed = run_cli("show", ledger=self.ledger)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        events = json.loads(completed.stdout)
        self.assertEqual(len(events), 2)

    def test_show_with_run_id_returns_compiled_run(self) -> None:
        completed = run_cli("show", "--run-id", "show-a", ledger=self.ledger)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        compiled = json.loads(completed.stdout)
        self.assertEqual(compiled["run_id"], "show-a")
        self.assertEqual(compiled["run"]["product"], "A")

    def test_show_reports_invalid_json_in_ledger(self) -> None:
        self.ledger.write_text("broken-json-line\n", encoding="utf-8")
        completed = run_cli("show", ledger=self.ledger)
        self.assertEqual(completed.returncode, 2)
        self.assertIn("Invalid JSON", completed.stderr)


class CliManifestTests(LineageTestCase):
    def test_manifest_writes_run_snapshot(self) -> None:
        lineage.append_event(
            "manifest-cli-run",
            "run.created",
            {"product": "Widget"},
            self.ledger,
        )
        completed = run_cli(
            "manifest",
            "--run-id",
            "manifest-cli-run",
            ledger=self.ledger,
            runs_dir=self.runs_dir,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        manifest_path = Path(completed.stdout.strip())
        self.assertTrue(manifest_path.exists())
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(payload["run_id"], "manifest-cli-run")


class DuplicateResumeTests(LineageTestCase):
    def test_resume_reuses_explicit_run_id_and_appends_more_events(self) -> None:
        run_id = "resume-run"
        first = run_cli(
            "init",
            "--product",
            "Resume Product",
            "--objective",
            "CONVERSIONS",
            "--run-id",
            run_id,
            ledger=self.ledger,
            runs_dir=self.runs_dir,
        )
        self.assertEqual(first.returncode, 0, first.stderr)

        second = run_cli(
            "init",
            "--product",
            "Resume Product",
            "--objective",
            "CONVERSIONS",
            "--run-id",
            run_id,
            ledger=self.ledger,
            runs_dir=self.runs_dir,
        )
        self.assertEqual(second.returncode, 0, second.stderr)

        event = run_cli(
            "event",
            "--run-id",
            run_id,
            "--type",
            "research.completed",
            "--data",
            '{"report_path":"research/resume.json"}',
            ledger=self.ledger,
            runs_dir=self.runs_dir,
        )
        self.assertEqual(event.returncode, 0, event.stderr)

        events = lineage.read_events(self.ledger, run_id)
        created_events = [
            item for item in events if item["event_type"] == "run.created"
        ]
        self.assertEqual(len(created_events), 2)
        compiled = lineage.compile_run(events)
        self.assertEqual(len(compiled["research"]), 1)

    def test_manifest_recompile_includes_new_events_after_resume(self) -> None:
        run_id = "recompile-run"
        run_cli(
            "init",
            "--product",
            "Widget",
            "--objective",
            "CONVERSIONS",
            "--run-id",
            run_id,
            ledger=self.ledger,
            runs_dir=self.runs_dir,
        )
        first_manifest = json.loads(
            (self.runs_dir / f"{run_id}.json").read_text(encoding="utf-8")
        )
        self.assertEqual(len(first_manifest["concepts"]), 0)

        run_cli(
            "event",
            "--run-id",
            run_id,
            "--type",
            "concept.created",
            "--data",
            '{"concept_id":"c-resume"}',
            ledger=self.ledger,
            runs_dir=self.runs_dir,
        )
        completed = run_cli(
            "manifest",
            "--run-id",
            run_id,
            ledger=self.ledger,
            runs_dir=self.runs_dir,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        refreshed = json.loads(
            (self.runs_dir / f"{run_id}.json").read_text(encoding="utf-8")
        )
        self.assertEqual(len(refreshed["concepts"]), 1)
        self.assertEqual(refreshed["concepts"][0]["data"]["concept_id"], "c-resume")

    def test_show_resume_view_matches_latest_manifest_state(self) -> None:
        run_id = "show-resume-run"
        run_cli(
            "init",
            "--product",
            "Widget",
            "--objective",
            "CONVERSIONS",
            "--run-id",
            run_id,
            ledger=self.ledger,
            runs_dir=self.runs_dir,
        )
        run_cli(
            "event",
            "--run-id",
            run_id,
            "--type",
            "copy.approved",
            "--data",
            '{"copy_id":"copy-1"}',
            ledger=self.ledger,
            runs_dir=self.runs_dir,
        )
        completed = run_cli("show", "--run-id", run_id, ledger=self.ledger)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        compiled = json.loads(completed.stdout)
        self.assertEqual(len(compiled["copy"]), 1)
        self.assertEqual(compiled["copy"][0]["data"]["copy_id"], "copy-1")


class RunIdValidationTests(unittest.TestCase):
    def test_validate_run_id_rejects_path_traversal(self) -> None:
        with self.assertRaises(ValueError):
            lineage.validate_run_id("../../outside")

    def test_validate_run_id_accepts_orchestrator_format(self) -> None:
        run_id = lineage.validate_run_id("20260712-202500-offline-mode-hook-test")
        self.assertEqual(run_id, "20260712-202500-offline-mode-hook-test")

    def test_manifest_path_for_run_stays_under_runs_dir(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            runs_dir = Path(temp) / "runs"
            destination = lineage.manifest_path_for_run("safe-run", runs_dir)
            self.assertEqual(destination.parent.resolve(), runs_dir.resolve())

    def test_init_cli_rejects_malicious_run_id(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            completed = run_cli(
                "init",
                "--product",
                "Widget",
                "--objective",
                "CONVERSIONS",
                "--run-id",
                "../escape",
                ledger=root / "lineage.jsonl",
                runs_dir=root / "runs",
            )
            self.assertEqual(completed.returncode, 2)
            self.assertIn("Run ID", completed.stderr)


class CliHelpTests(unittest.TestCase):
    def test_help_is_offline(self) -> None:
        completed = run_cli("--help")
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("usage:", completed.stdout.casefold())


class BootstrapImportTests(unittest.TestCase):
    def test_bootstrap_exposes_append_and_read(self) -> None:
        self.assertTrue(callable(lineage.append_event))
        self.assertTrue(callable(lineage.read_events))
        self.assertEqual(Path(_bootstrap.__file__).resolve().parent, SCRIPTS_DIR)


if __name__ == "__main__":
    unittest.main()
