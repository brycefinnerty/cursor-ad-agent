#!/usr/bin/env python3
"""Offline contract tests for meta-performance-loop."""

from __future__ import annotations

import ast
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence
from unittest import mock


SKILL_DIR = Path(__file__).resolve().parents[1]
SCRIPT_DIR = SKILL_DIR / "scripts"
FIXTURES = Path(__file__).resolve().parent / "fixtures"
REPO_ROOT = SKILL_DIR.parents[1]
sys.path.insert(0, str(SCRIPT_DIR))

import poll_meta_performance as poller  # noqa: E402
from lib import sources as source_helpers  # noqa: E402


class FakeResponse:
    """Minimal requests response used by the fake session."""

    def __init__(
        self,
        payload: Mapping[str, Any],
        status_code: int = 200,
        headers: Optional[Mapping[str, str]] = None,
    ) -> None:
        self._payload = dict(payload)
        self.status_code = status_code
        self.headers = dict(headers or {})

    def json(self) -> Dict[str, Any]:
        return json.loads(json.dumps(self._payload))


class FakeSession:
    """Queue-backed GET-only requests session (``request`` + ``get``)."""

    def __init__(self, responses: Sequence[FakeResponse]) -> None:
        self.responses = list(responses)
        self.calls: List[Dict[str, Any]] = []

    def request(
        self,
        method: str,
        url: str,
        data: Any = None,
        params: Optional[Mapping[str, str]] = None,
        files: Any = None,
        headers: Optional[Mapping[str, str]] = None,
        timeout: Optional[float] = None,
    ) -> FakeResponse:
        if str(method).upper() != "GET":
            raise AssertionError(
                "FakeSession expected GET-only Insights traffic; got {!r}".format(
                    method
                )
            )
        if data is not None or files is not None:
            raise AssertionError("FakeSession Insights GET must not send body/files")
        return self.get(url, params=params, headers=headers, timeout=timeout)

    def get(
        self,
        url: str,
        params: Optional[Mapping[str, str]] = None,
        headers: Optional[Mapping[str, str]] = None,
        timeout: Optional[float] = None,
    ) -> FakeResponse:
        self.calls.append(
            {
                "url": url,
                "params": dict(params) if params is not None else None,
                "headers": dict(headers or {}),
                "timeout": timeout,
            }
        )
        if not self.responses:
            raise AssertionError("FakeSession received an unexpected GET")
        return self.responses.pop(0)


def fixture_json(name: str) -> Dict[str, Any]:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def fixture_thresholds() -> poller.Thresholds:
    return poller.Thresholds(
        min_spend=50.0,
        winner_roas=2.0,
        loser_roas=1.0,
        winner_min_purchases=2.0,
        frequency_watch_above=2.0,
        ctr_watch_below=0.75,
    )


def fixture_source() -> poller.SourceSelection:
    return poller.load_deployment_source(FIXTURES / "deployment_results.json")


def fixture_metrics(name: str = "meta_primary.json") -> List[Dict[str, Any]]:
    source = fixture_source()
    payload = fixture_json(name)
    return poller.derive_ad_metrics(
        payload["data"],
        source.ad_ids,
        "purchase",
        source.ad_names,
    )


class SourceAndLineageTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.ledger = Path(self.temporary.name) / "lineage.jsonl"
        shutil.copyfile(FIXTURES / "lineage.jsonl", self.ledger)
        self.lineage = poller.load_lineage_module()

    def test_deployment_results_ignores_dry_run_and_preserves_names(self) -> None:
        source = fixture_source()
        self.assertEqual(source.kind, "deployment_results")
        self.assertEqual(source.inferred_run_id, "fixture-run")
        self.assertEqual(len(source.ad_ids), 4)
        self.assertNotIn("dry_run", source.ad_ids)
        self.assertEqual(source.ad_names[source.ad_ids[0]], "Fixture Winner")

    def test_explicit_ids_support_repeat_and_comma_forms(self) -> None:
        source = poller.load_explicit_source(
            ["111111111111111,222222222222222", "111111111111111"]
        )
        self.assertEqual(
            source.ad_ids,
            ("111111111111111", "222222222222222"),
        )

    def test_lineage_run_resolves_only_deployed_ads(self) -> None:
        source = poller.load_lineage_source(
            "fixture-run", self.lineage, self.ledger
        )
        self.assertEqual(source.kind, "lineage_run")
        self.assertEqual(len(source.ad_ids), 4)
        self.assertEqual(source.inferred_run_id, "fixture-run")

    def test_explicit_ids_auto_associate_from_ad_deployed_events(self) -> None:
        source = poller.load_explicit_source(
            ["111111111111111", "444444444444444"]
        )
        targets = poller.resolve_lineage_targets(
            source, None, self.lineage, self.ledger
        )
        self.assertEqual(
            targets,
            {
                "fixture-run": [
                    "111111111111111",
                    "444444444444444",
                ]
            },
        )

    def test_unmatched_explicit_id_is_refused_before_polling(self) -> None:
        source = poller.load_explicit_source(["555555555555555"])
        with self.assertRaisesRegex(poller.ContractError, "No ad.deployed"):
            poller.resolve_lineage_targets(
                source, None, self.lineage, self.ledger
            )

    def test_conflicting_source_and_requested_run_is_refused(self) -> None:
        source = fixture_source()
        with self.assertRaisesRegex(poller.ContractError, "conflicts"):
            poller.resolve_lineage_targets(
                source, "another-run", self.lineage, self.ledger
            )

    def test_non_numeric_ad_id_is_refused(self) -> None:
        with self.assertRaisesRegex(poller.ContractError, "digits only"):
            poller.load_explicit_source(["not-an-id"])

    def test_lineage_traversal_path_is_rejected_before_json_read(self) -> None:
        run_id = "traversal-run"
        self.lineage.append_event(
            run_id,
            "ad.deployed",
            {"deployment_results_path": "../outside/deployment_results.json"},
            self.ledger,
        )
        with mock.patch.object(
            source_helpers,
            "read_json",
            side_effect=AssertionError("JSON read must not occur"),
        ) as read_json:
            with self.assertRaisesRegex(poller.ContractError, "traversal"):
                poller.load_lineage_source(run_id, self.lineage, self.ledger)
        read_json.assert_not_called()

    def test_lineage_absolute_path_is_rejected_before_json_read(self) -> None:
        run_id = "absolute-run"
        absolute_path = str(
            Path(self.temporary.name).resolve() / "deployment_results.json"
        )
        self.lineage.append_event(
            run_id,
            "ad.deployed",
            {"deployment_results_path": absolute_path},
            self.ledger,
        )
        with mock.patch.object(
            source_helpers,
            "read_json",
            side_effect=AssertionError("JSON read must not occur"),
        ) as read_json:
            with self.assertRaisesRegex(
                poller.ContractError,
                "repository-relative",
            ):
                poller.load_lineage_source(run_id, self.lineage, self.ledger)
        read_json.assert_not_called()

    def test_lineage_symlink_escape_is_rejected(self) -> None:
        root = Path(self.temporary.name) / "repository"
        outside = Path(self.temporary.name) / "outside"
        root.mkdir()
        outside.mkdir()
        (root / "linked-output").symlink_to(outside, target_is_directory=True)
        with self.assertRaisesRegex(poller.ContractError, "outside"):
            source_helpers.resolve_lineage_deployment_path(
                "linked-output/deployment_results.json",
                repository_root=root,
            )

    def test_lineage_repository_relative_deployment_path_is_allowed(self) -> None:
        root = Path(self.temporary.name) / "repository"
        deployment_path = root / "outputs" / "meta-ads" / "deployment_results.json"
        deployment_path.parent.mkdir(parents=True)
        deployment_path.write_text(
            json.dumps(
                {
                    "run_id": "contained-run",
                    "results": [{"ad_id": "777777777777777"}],
                }
            ),
            encoding="utf-8",
        )
        self.lineage.append_event(
            "contained-run",
            "ad.deployed",
            {
                "deployment_results_path": (
                    "outputs/meta-ads/deployment_results.json"
                )
            },
            self.ledger,
        )
        with mock.patch.object(source_helpers, "REPO_ROOT", root):
            source = poller.load_lineage_source(
                "contained-run",
                self.lineage,
                self.ledger,
            )
        self.assertEqual(source.ad_ids, ("777777777777777",))

    def test_explicit_deployment_source_path_remains_operator_trusted(self) -> None:
        deployment_path = (
            Path(self.temporary.name) / "operator-selected" / "deployment.json"
        )
        deployment_path.parent.mkdir()
        deployment_path.write_text(
            json.dumps({"results": [{"ad_id": "888888888888888"}]}),
            encoding="utf-8",
        )
        source = poller.load_deployment_source(deployment_path.resolve())
        self.assertEqual(source.ad_ids, ("888888888888888",))


class MockedMetaApiTests(unittest.TestCase):
    def test_mocked_get_uses_bearer_header_and_exact_action_type(self) -> None:
        secret = "offline-secret-token"
        session = FakeSession([FakeResponse(fixture_json("meta_primary.json"))])
        client = poller.MetaInsightsClient(
            access_token=secret,
            api_version="v23.0",
            session=session,
            sleeper=lambda _seconds: None,
        )
        source = fixture_source()
        rows = client.fetch_window(
            "act_123456789",
            source.ad_ids,
            poller.DateWindow("primary", preset="last_7d"),
        )
        metrics = poller.derive_ad_metrics(
            rows, source.ad_ids, "purchase", source.ad_names
        )

        self.assertEqual(len(session.calls), 1)
        call = session.calls[0]
        self.assertEqual(
            call["url"],
            "https://graph.facebook.com/v23.0/act_123456789/insights",
        )
        self.assertEqual(call["headers"]["Authorization"], "Bearer " + secret)
        self.assertNotIn("access_token", call["params"])
        self.assertNotIn(secret, json.dumps(call["params"]))

        winner = metrics[0]
        self.assertEqual(winner["purchases"], 3.0)
        self.assertEqual(winner["revenue"], 300.0)
        self.assertEqual(winner["roas"], 3.0)
        self.assertEqual(winner["cpa"], 33.3333)
        self.assertEqual(winner["ctr"], 2.0)
        self.assertEqual(winner["cpm"], 10.0)
        self.assertEqual(winner["frequency"], 1.25)

    def test_transient_rate_limit_retries_with_finite_attempts(self) -> None:
        waits: List[float] = []
        session = FakeSession(
            [
                FakeResponse(
                    {
                        "error": {
                            "message": "rate limited",
                            "code": 4,
                            "is_transient": True,
                        }
                    },
                    status_code=429,
                    headers={"Retry-After": "0"},
                ),
                FakeResponse({"data": []}),
            ]
        )
        client = poller.MetaInsightsClient(
            access_token="secret",
            api_version="v23.0",
            max_retries=2,
            session=session,
            sleeper=waits.append,
        )
        rows = client.fetch_window(
            "act_123",
            ["111111111111111"],
            poller.DateWindow("primary", preset="today"),
        )
        self.assertEqual(rows, [])
        self.assertEqual(len(session.calls), 2)
        self.assertEqual(waits, [0.0])

    def test_api_error_redacts_token(self) -> None:
        secret = "do-not-log-this-token"
        session = FakeSession(
            [
                FakeResponse(
                    {
                        "error": {
                            "message": "bad token {}".format(secret),
                            "code": 190,
                        }
                    },
                    status_code=400,
                )
            ]
        )
        client = poller.MetaInsightsClient(
            access_token=secret,
            api_version="v23.0",
            max_retries=1,
            session=session,
        )
        with self.assertRaises(poller.MetaApiError) as raised:
            client.fetch_window(
                "act_123",
                ["111111111111111"],
                poller.DateWindow("primary", preset="today"),
            )
        self.assertNotIn(secret, str(raised.exception))
        self.assertIn("[REDACTED]", str(raised.exception))


class ClassificationTests(unittest.TestCase):
    def test_all_and_only_four_statuses_are_produced(self) -> None:
        statuses = [
            poller.classify_ad(metric, fixture_thresholds())[0]
            for metric in fixture_metrics()
        ]
        self.assertEqual(
            statuses,
            ["winner", "loser", "watch", "insufficient-data"],
        )
        self.assertEqual(set(statuses), set(poller.STATUS_VALUES))

    def test_threshold_citations_are_true_for_fixture_data(self) -> None:
        operators = {
            "<": lambda left, right: left < right,
            "<=": lambda left, right: left <= right,
            ">": lambda left, right: left > right,
            ">=": lambda left, right: left >= right,
        }
        for metric in fixture_metrics():
            _status, _reasons, citations = poller.classify_ad(
                metric, fixture_thresholds()
            )
            for citation in citations:
                if "threshold" not in citation:
                    continue
                self.assertTrue(
                    operators[citation["operator"]](
                        float(citation["value"]), float(citation["threshold"])
                    ),
                    citation,
                )

    def test_missing_row_is_zero_volume_and_insufficient(self) -> None:
        source = poller.SourceSelection(
            kind="explicit_ad_ids",
            label="test",
            ad_ids=("999999999999999",),
            ad_names={},
        )
        metrics = poller.derive_ad_metrics(
            [], source.ad_ids, "purchase", source.ad_names
        )
        status, _reasons, _citations = poller.classify_ad(
            metrics[0], fixture_thresholds()
        )
        self.assertEqual(metrics[0]["spend"], 0.0)
        self.assertIsNone(metrics[0]["roas"])
        self.assertEqual(status, "insufficient-data")


class EndToEndOfflineTests(unittest.TestCase):
    def test_poll_writes_reports_history_and_lineage_without_secret(self) -> None:
        secret = "fixture-token-must-never-persist"
        with tempfile.TemporaryDirectory() as temporary:
            temporary_root = Path(temporary)
            output_root = temporary_root / "outputs" / "meta-performance"
            ledger = temporary_root / "outputs" / "ad-agent" / "lineage.jsonl"
            ledger.parent.mkdir(parents=True)
            shutil.copyfile(FIXTURES / "lineage.jsonl", ledger)

            lineage = poller.load_lineage_module()
            source = fixture_source()
            targets = poller.resolve_lineage_targets(
                source, None, lineage, ledger
            )
            session = FakeSession(
                [
                    FakeResponse(fixture_json("meta_primary.json")),
                    FakeResponse(fixture_json("meta_comparison.json")),
                ]
            )
            client = poller.MetaInsightsClient(
                access_token=secret,
                api_version="v23.0",
                session=session,
                sleeper=lambda _seconds: None,
            )
            snapshot, lineage_events = poller.poll_once(
                client=client,
                source=source,
                lineage_targets=targets,
                lineage_module=lineage,
                ledger_path=ledger,
                output_root=output_root,
                account_id="act_123456789",
                api_version="v23.0",
                action_type="purchase",
                primary_window=poller.DateWindow(
                    "primary", preset="last_7d"
                ),
                comparison_window=poller.DateWindow(
                    "comparison", preset="yesterday"
                ),
                thresholds=fixture_thresholds(),
                captured_at="2026-07-12T12:00:00+00:00",
                snapshot_id="00000000-1111-2222-3333-444444444444",
            )

            self.assertEqual(
                snapshot["status_counts"],
                {
                    "insufficient-data": 1,
                    "winner": 1,
                    "loser": 1,
                    "watch": 1,
                },
            )
            self.assertEqual(snapshot["lineage"]["ledger"], str(ledger))
            self.assertEqual(len(lineage_events), 1)
            self.assertEqual(lineage_events[0]["run_id"], "fixture-run")

            history_lines = (
                output_root / "history.jsonl"
            ).read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(history_lines), 1)
            self.assertEqual(
                json.loads(history_lines[0])["snapshot_id"],
                snapshot["snapshot_id"],
            )
            self.assertTrue((output_root / "latest.json").is_file())
            latest_markdown = (output_root / "latest.md").read_text(
                encoding="utf-8"
            )
            self.assertIn("Data citations", latest_markdown)
            self.assertIn("read-only", latest_markdown)

            events = lineage.read_events(ledger, "fixture-run")
            performance_events = [
                event
                for event in events
                if event.get("event_type") == "performance.snapshot"
            ]
            self.assertEqual(len(performance_events), 1)
            event_data = performance_events[0]["data"]
            self.assertEqual(event_data["snapshot_id"], snapshot["snapshot_id"])
            self.assertTrue(event_data["read_only"])
            self.assertEqual(len(event_data["windows"]["primary"]["ads"]), 4)

            for recommendation in snapshot["next_test_recommendations"]:
                self.assertTrue(recommendation["citations"])

            persisted = "\n".join(
                path.read_text(encoding="utf-8")
                for path in temporary_root.rglob("*")
                if path.is_file()
            )
            self.assertNotIn(secret, persisted)


class CliAndPackagingTests(unittest.TestCase):
    def test_help_is_offline_and_lists_all_source_modes(self) -> None:
        environment = dict(os.environ)
        environment.pop("META_ACCESS_TOKEN", None)
        environment.pop("META_AD_ACCOUNT_ID", None)
        environment["PYTHONDONTWRITEBYTECODE"] = "1"
        completed = subprocess.run(
            [
                sys.executable,
                str(SCRIPT_DIR / "poll_meta_performance.py"),
                "--help",
            ],
            cwd=str(REPO_ROOT),
            env=environment,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("usage:", completed.stdout.casefold())
        self.assertIn("--deployment-results", completed.stdout)
        self.assertIn("--ad-id", completed.stdout)
        self.assertIn("--run-id", completed.stdout)
        self.assertIn("--watch-iterations", completed.stdout)

    def test_skill_is_under_500_lines_and_has_triggers(self) -> None:
        skill = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
        self.assertLess(len(skill.splitlines()), 500)
        self.assertIn("  Polls deployed Meta", skill)
        self.assertIn("Use when", skill)
        self.assertIn("Does not trigger", skill)

    def test_requirements_are_requests_and_dotenv_only(self) -> None:
        requirements = {
            line.strip()
            for line in (SKILL_DIR / "requirements.txt")
            .read_text(encoding="utf-8")
            .splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        }
        self.assertEqual(requirements, {"requests", "python-dotenv"})

    def test_retry_policy_is_not_duplicated_in_poller_common(self) -> None:
        common_tree = ast.parse(
            (SCRIPT_DIR / "lib" / "common.py").read_text(encoding="utf-8")
        )
        assigned_names = {
            target.id
            for node in common_tree.body
            if isinstance(node, (ast.Assign, ast.AnnAssign))
            for target in (
                node.targets if isinstance(node, ast.Assign) else [node.target]
            )
            if isinstance(target, ast.Name)
        }
        self.assertTrue(
            {
                "TRANSIENT_HTTP_STATUSES",
                "TRANSIENT_META_CODES",
            }.isdisjoint(assigned_names)
        )

        transport_source = (
            REPO_ROOT / "scripts" / "lib" / "meta_graph.py"
        ).read_text(encoding="utf-8")
        self.assertIn("RETRYABLE_HTTP_STATUSES", transport_source)
        self.assertIn("RETRYABLE_GRAPH_CODES", transport_source)

    def test_exactly_one_polling_script_and_it_is_executable(self) -> None:
        scripts = sorted(SCRIPT_DIR.glob("*.py"))
        self.assertEqual(
            [path.name for path in scripts],
            ["poll_meta_performance.py"],
        )
        self.assertTrue(os.access(scripts[0], os.X_OK))

    def test_script_parses_as_python_39(self) -> None:
        sources = [
            SCRIPT_DIR / "poll_meta_performance.py",
            *sorted((SCRIPT_DIR / "lib").rglob("*.py")),
        ]
        for path in sources:
            source = path.read_text(encoding="utf-8")
            ast.parse(source, feature_version=(3, 9))

    def test_script_has_no_http_mutation_call_surface(self) -> None:
        sources = [
            SCRIPT_DIR / "poll_meta_performance.py",
            *sorted((SCRIPT_DIR / "lib").glob("*.py")),
        ]
        found_get = False
        for path in sources:
            source = path.read_text(encoding="utf-8")
            tree = ast.parse(source)
            forbidden = []
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                    if node.func.attr.casefold() in {"post", "put", "patch", "delete"}:
                        forbidden.append(node.func.attr)
            self.assertEqual(forbidden, [], str(path))
            if "meta_graph.get_json(" in source or "self._session.get(" in source:
                found_get = True
        self.assertTrue(found_get)

    def test_files_have_no_hard_coded_personal_paths(self) -> None:
        forbidden = ("/" + "Users" + "/", "/" + "Volumes" + "/")
        for path in SKILL_DIR.rglob("*"):
            if not path.is_file() or path.suffix not in {
                ".md",
                ".py",
                ".txt",
                ".json",
                ".jsonl",
            }:
                continue
            text = path.read_text(encoding="utf-8")
            for needle in forbidden:
                self.assertNotIn(needle, text, str(path))


if __name__ == "__main__":
    unittest.main()
