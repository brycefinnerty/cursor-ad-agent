import contextlib
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

TEST_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = TEST_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))


def load_script(filename, module_name):
    path = SCRIPTS_DIR / filename
    spec = importlib.util.spec_from_file_location(module_name, str(path))
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


structure = load_script(
    "create-campaign-structure.py",
    "_test_meta_structure",
)
status_tool = load_script(
    "set-entity-status.py",
    "_test_meta_status",
)
destinations = load_script(
    "list-meta-destinations.py",
    "_test_meta_destinations",
)


class StructureCliTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.output = Path(self.temporary.name) / "outputs"

    def tearDown(self):
        self.temporary.cleanup()

    def result_payload(self):
        matches = list(self.output.rglob("campaign_structure_results.json"))
        self.assertEqual(len(matches), 1)
        return json.loads(matches[0].read_text(encoding="utf-8"))

    def test_cbo_dry_run_builds_paused_structure_without_api_calls(self):
        args = [
            "--dry-run",
            "--ad-account",
            "999",
            "--campaign-name",
            "CBO Campaign",
            "--adset-name",
            "Broad US",
            "--budget-mode",
            "CBO",
            "--daily-budget",
            "10000",
            "--country",
            "US",
            "--age-min",
            "21",
            "--age-max",
            "60",
            "--gender",
            "all",
            "--pixel-id",
            "pixel-1",
        ]
        with patch.dict(
            os.environ,
            {"OUTPUT_BASE": str(self.output)},
            clear=True,
        ), patch.object(
            structure.meta_api,
            "_request_json",
            side_effect=AssertionError("network helper called"),
        ), patch.object(
            structure.meta_api,
            "get_access_token",
        ) as get_token, patch.object(
            structure.meta_api,
            "create_campaign",
        ) as create_campaign, patch.object(
            structure.meta_api,
            "create_ad_set",
        ) as create_adset, contextlib.redirect_stdout(io.StringIO()):
            exit_code = structure.main(args)

        self.assertEqual(exit_code, 0)
        get_token.assert_not_called()
        create_campaign.assert_not_called()
        create_adset.assert_not_called()
        payload = self.result_payload()
        self.assertTrue(payload["dry_run"])
        self.assertEqual(payload["ad_account_id"], "act_999")
        self.assertEqual(payload["campaign"]["payload"]["status"], "PAUSED")
        self.assertEqual(
            payload["campaign"]["payload"]["daily_budget"],
            10000,
        )
        self.assertEqual(payload["adset"]["payload"]["status"], "PAUSED")
        self.assertNotIn("daily_budget", payload["adset"]["payload"])
        self.assertEqual(
            payload["adset"]["payload"]["promoted_object"],
            {"pixel_id": "pixel-1", "custom_event_type": "PURCHASE"},
        )
        self.assertEqual(
            payload["adset"]["payload"]["targeting"],
            {
                "geo_locations": {
                    "countries": ["US"],
                    "location_types": ["home", "recent"],
                },
                "age_min": 21,
                "age_max": 60,
            },
        )

    def test_abo_existing_campaign_places_budget_on_adset(self):
        args = [
            "--dry-run",
            "--campaign-id",
            "existing-campaign",
            "--adset-name",
            "Broad Women",
            "--budget-mode",
            "ABO",
            "--daily-budget",
            "5000",
            "--country",
            "US,CA",
            "--gender",
            "female",
            "--pixel-id",
            "pixel-2",
        ]
        with patch.dict(
            os.environ,
            {"OUTPUT_BASE": str(self.output)},
            clear=True,
        ), patch.object(
            structure.meta_api,
            "_request_json",
            side_effect=AssertionError("network helper called"),
        ), contextlib.redirect_stdout(io.StringIO()):
            exit_code = structure.main(args)

        self.assertEqual(exit_code, 0)
        payload = self.result_payload()
        self.assertIsNone(payload["campaign"])
        adset = payload["adset"]["payload"]
        self.assertEqual(adset["campaign_id"], "existing-campaign")
        self.assertEqual(adset["daily_budget"], 5000)
        self.assertEqual(adset["targeting"]["genders"], [2])
        self.assertEqual(
            adset["targeting"]["geo_locations"]["countries"],
            ["US", "CA"],
        )

    def test_structure_cli_has_no_active_or_status_option(self):
        args = [
            "--dry-run",
            "--campaign-name",
            "Unsafe",
            "--budget-mode",
            "CBO",
            "--daily-budget",
            "1000",
            "--status",
            "ACTIVE",
        ]
        with patch.object(
            structure.meta_api,
            "_request_json",
            side_effect=AssertionError("network helper called"),
        ), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                structure.main(args)


class StatusGateTests(unittest.TestCase):
    VERIFIED_G9 = {
        "receipt_id": "g9-001",
        "gate_id": "G9",
        "decision": "approved",
        "scope_file": "outputs/ad-agent/orchestrator/run-activate/scopes/g9.json",
        "scope_sha256": "sha256:" + ("a" * 64),
    }

    def test_default_is_dry_run_for_all_supported_entity_types(self):
        for entity_type in ("ad", "adset", "campaign"):
            with self.subTest(entity_type=entity_type), patch.object(
                status_tool.meta_api,
                "get_access_token",
            ) as get_token, patch.object(
                status_tool.meta_api,
                "update_entity_status",
            ) as update, contextlib.redirect_stdout(io.StringIO()):
                exit_code = status_tool.main([
                    "--entity-type",
                    entity_type,
                    "--entity-id",
                    "123",
                    "--status",
                    "ACTIVE",
                ])
            self.assertEqual(exit_code, 0)
            get_token.assert_not_called()
            update.assert_not_called()

    def test_active_execute_requires_exact_confirmation_before_api(self):
        for confirmation in (None, "activate", "ACTIVATE "):
            args = [
                "--entity-type",
                "ad",
                "--entity-id",
                "123",
                "--status",
                "ACTIVE",
                "--execute",
            ]
            if confirmation is not None:
                args.extend(["--confirm", confirmation])
            with self.subTest(confirmation=confirmation), patch.object(
                status_tool.meta_api,
                "get_access_token",
            ) as get_token, patch.object(
                status_tool.meta_api,
                "update_entity_status",
            ) as update, contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit):
                    status_tool.main(args)
            get_token.assert_not_called()
            update.assert_not_called()

    def test_exact_active_confirmation_executes_once(self):
        with patch.object(
            status_tool.meta_api,
            "get_access_token",
            return_value="fixture-token",
        ) as get_token, patch.object(
            status_tool.meta_api,
            "update_entity_status",
            return_value=True,
        ) as update, contextlib.redirect_stdout(io.StringIO()):
            exit_code = status_tool.main([
                "--entity-type",
                "adset",
                "--entity-id",
                "123",
                "--status",
                "ACTIVE",
                "--execute",
                "--confirm",
                "ACTIVATE",
            ])

        self.assertEqual(exit_code, 0)
        get_token.assert_called_once_with()
        update.assert_called_once_with("adset", "123", "ACTIVE")

    def test_paused_execute_needs_no_activation_phrase(self):
        with patch.object(
            status_tool.meta_api,
            "get_access_token",
            return_value="fixture-token",
        ), patch.object(
            status_tool.meta_api,
            "update_entity_status",
            return_value=True,
        ) as update, contextlib.redirect_stdout(io.StringIO()):
            exit_code = status_tool.main([
                "--entity-type",
                "campaign",
                "--entity-id",
                "456",
                "--status",
                "PAUSED",
                "--execute",
            ])

        self.assertEqual(exit_code, 0)
        update.assert_called_once_with("campaign", "456", "PAUSED")

    def test_lineage_file_requires_run_id(self):
        with patch.object(
            status_tool.meta_api,
            "get_access_token",
        ) as get_token, patch.object(
            status_tool.meta_api,
            "update_entity_status",
        ) as update, contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                status_tool.main([
                    "--entity-type",
                    "ad",
                    "--entity-id",
                    "123",
                    "--status",
                    "ACTIVE",
                    "--execute",
                    "--confirm",
                    "ACTIVATE",
                    "--lineage-file",
                    "/tmp/lineage.jsonl",
                ])
        get_token.assert_not_called()
        update.assert_not_called()

    def test_orchestrated_active_requires_receipt_before_api(self):
        with patch.object(
            status_tool.meta_api,
            "get_access_token",
        ) as get_token, patch.object(
            status_tool.meta_api,
            "update_entity_status",
        ) as update, contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                status_tool.main([
                    "--entity-type",
                    "ad",
                    "--entity-id",
                    "123",
                    "--status",
                    "ACTIVE",
                    "--execute",
                    "--confirm",
                    "ACTIVATE",
                    "--run-id",
                    "run-activate",
                ])
        get_token.assert_not_called()
        update.assert_not_called()

    def test_invalid_g9_receipt_fails_closed_before_api(self):
        error_output = io.StringIO()
        with patch.object(
            status_tool,
            "verify_activation_gate",
            side_effect=status_tool.gate_receipt.GateContractError(
                "Receipt is invalid."
            ),
        ) as verify, patch.object(
            status_tool.meta_api,
            "get_access_token",
        ) as get_token, patch.object(
            status_tool.meta_api,
            "update_entity_status",
        ) as update, contextlib.redirect_stderr(error_output):
            exit_code = status_tool.main([
                "--entity-type",
                "ad",
                "--entity-id",
                "123",
                "--status",
                "ACTIVE",
                "--execute",
                "--confirm",
                "ACTIVATE",
                "--run-id",
                "run-activate",
                "--gate-receipt-id",
                "missing-g9",
            ])

        self.assertEqual(exit_code, 2)
        verify.assert_called_once()
        get_token.assert_not_called()
        update.assert_not_called()
        self.assertIn("G9 receipt verification failed", error_output.getvalue())

    def test_successful_active_activation_appends_lineage_event(self):
        append_event = Mock(return_value={"event_id": "activation-event-1"})
        with tempfile.TemporaryDirectory() as temporary:
            lineage_file = Path(temporary) / "lineage.jsonl"
            output = io.StringIO()
            with patch.object(
                status_tool.meta_api,
                "get_access_token",
                return_value="fixture-token",
            ), patch.object(
                status_tool,
                "verify_activation_gate",
                return_value=self.VERIFIED_G9,
            ) as verify, patch.object(
                status_tool.meta_api,
                "update_entity_status",
                return_value=True,
            ) as update, patch.object(
                status_tool.ad_agent_lineage,
                "append_event",
                append_event,
            ), contextlib.redirect_stdout(output):
                exit_code = status_tool.main([
                    "--entity-type",
                    "ad",
                    "--entity-id",
                    "ad-123",
                    "--status",
                    "ACTIVE",
                    "--execute",
                    "--confirm",
                    "ACTIVATE",
                    "--run-id",
                    "run-activate",
                    "--gate-receipt-id",
                    "g9-001",
                    "--lineage-file",
                    str(lineage_file),
                ])

            self.assertEqual(exit_code, 0)
            verify.assert_called_once()
            update.assert_called_once_with("ad", "ad-123", "ACTIVE")
            append_event.assert_called_once()
            self.assertEqual(append_event.call_args.args[0], "run-activate")
            self.assertEqual(append_event.call_args.args[1], "ad.activated")
            self.assertEqual(append_event.call_args.args[3], lineage_file)
            event_data = append_event.call_args.args[2]
            self.assertEqual(event_data["schema_version"], 1)
            self.assertEqual(event_data["activation_gate_receipt_id"], "g9-001")
            self.assertEqual(
                event_data["budget_review_scope_path"],
                self.VERIFIED_G9["scope_file"],
            )
            self.assertTrue(event_data["hierarchy_reviewed"])
            self.assertEqual(
                event_data["entity_changes"],
                [{
                    "entity_type": "ad",
                    "entity_id": "ad-123",
                    "requested_status": "ACTIVE",
                    "success": True,
                }],
            )
            payload = json.loads(output.getvalue())
            self.assertEqual(payload["lineage"]["state"], "appended")
            self.assertEqual(
                payload["lineage"]["event"],
                {"event_id": "activation-event-1", "entity_id": "ad-123"},
            )
            self.assertEqual(payload["gate_receipt"]["state"], "verified")

    def test_orchestrated_active_accepts_real_approved_g9_receipt(self):
        append_event = Mock(return_value={"event_id": "activation-event-real"})
        with tempfile.TemporaryDirectory() as temporary:
            workspace = Path(temporary)
            run_id = "real-g9-run"
            scoped = status_tool.gate_receipt.create_scope(
                workspace,
                run_id,
                "G9",
                [],
                ["entity_id=ad-789"],
                None,
            )
            recorded = status_tool.gate_receipt.record_receipt(
                workspace,
                run_id,
                "G9",
                "approved",
                "ACTIVATE",
                scoped["scope_file"],
                scoped["scope_sha256"],
                None,
                None,
            )
            with patch.object(
                status_tool,
                "REPO_ROOT",
                workspace,
            ), patch.object(
                status_tool.meta_api,
                "get_access_token",
                return_value="fixture-token",
            ), patch.object(
                status_tool.meta_api,
                "update_entity_status",
                return_value=True,
            ) as update, patch.object(
                status_tool.ad_agent_lineage,
                "append_event",
                append_event,
            ), contextlib.redirect_stdout(io.StringIO()):
                exit_code = status_tool.main([
                    "--entity-type",
                    "ad",
                    "--entity-id",
                    "ad-789",
                    "--status",
                    "ACTIVE",
                    "--execute",
                    "--confirm",
                    "ACTIVATE",
                    "--run-id",
                    run_id,
                    "--gate-receipt-id",
                    recorded["receipt_id"],
                    "--lineage-file",
                    str(workspace / "lineage.jsonl"),
                ])

        self.assertEqual(exit_code, 0)
        update.assert_called_once_with("ad", "ad-789", "ACTIVE")
        event_data = append_event.call_args.args[2]
        self.assertEqual(
            event_data["activation_gate_receipt_id"],
            recorded["receipt_id"],
        )
        self.assertEqual(
            event_data["budget_review_scope_path"],
            scoped["scope_file"],
        )

    def test_lineage_failure_after_activation_returns_nonzero_reconcile_warning(self):
        output = io.StringIO()
        error_output = io.StringIO()
        with patch.object(
            status_tool,
            "verify_activation_gate",
            return_value=self.VERIFIED_G9,
        ), patch.object(
            status_tool.meta_api,
            "get_access_token",
            return_value="fixture-token",
        ), patch.object(
            status_tool.meta_api,
            "update_entity_status",
            return_value=True,
        ) as update, patch.object(
            status_tool.ad_agent_lineage,
            "append_event",
            side_effect=OSError("disk unavailable"),
        ), contextlib.redirect_stdout(output), contextlib.redirect_stderr(error_output):
            exit_code = status_tool.main([
                "--entity-type",
                "ad",
                "--entity-id",
                "ad-123",
                "--status",
                "ACTIVE",
                "--execute",
                "--confirm",
                "ACTIVATE",
                "--run-id",
                "run-activate",
                "--gate-receipt-id",
                "g9-001",
            ])

        self.assertEqual(exit_code, 2)
        update.assert_called_once_with("ad", "ad-123", "ACTIVE")
        payload = json.loads(output.getvalue())
        self.assertTrue(payload["success"])
        self.assertEqual(payload["lineage"]["state"], "failed")
        self.assertTrue(payload["reconciliation_required"])
        self.assertIn(
            "activation may have succeeded; reconcile before retry",
            payload["message"].casefold(),
        )
        warning = error_output.getvalue().casefold()
        self.assertIn(
            "activation may have succeeded; reconcile before retry",
            warning,
        )
        self.assertIn("do not resend", warning)

    def test_active_without_run_id_skips_lineage(self):
        append_event = Mock()
        with patch.object(
            status_tool.meta_api,
            "get_access_token",
            return_value="fixture-token",
        ), patch.object(
            status_tool.meta_api,
            "update_entity_status",
            return_value=True,
        ), patch.object(
            status_tool.ad_agent_lineage,
            "append_event",
            append_event,
        ), contextlib.redirect_stdout(io.StringIO()) as output:
            exit_code = status_tool.main([
                "--entity-type",
                "ad",
                "--entity-id",
                "ad-legacy",
                "--status",
                "ACTIVE",
                "--execute",
                "--confirm",
                "ACTIVATE",
            ])

        self.assertEqual(exit_code, 0)
        append_event.assert_not_called()
        payload = json.loads(output.getvalue())
        self.assertEqual(payload["lineage"]["state"], "skipped_no_run_id")

    def test_paused_execute_does_not_append_activation_lineage(self):
        append_event = Mock()
        with patch.object(
            status_tool.meta_api,
            "get_access_token",
            return_value="fixture-token",
        ), patch.object(
            status_tool.meta_api,
            "update_entity_status",
            return_value=True,
        ), patch.object(
            status_tool.ad_agent_lineage,
            "append_event",
            append_event,
        ), contextlib.redirect_stdout(io.StringIO()) as output:
            exit_code = status_tool.main([
                "--entity-type",
                "ad",
                "--entity-id",
                "ad-456",
                "--status",
                "PAUSED",
                "--execute",
                "--run-id",
                "run-pause",
            ])

        self.assertEqual(exit_code, 0)
        append_event.assert_not_called()
        payload = json.loads(output.getvalue())
        self.assertEqual(payload["lineage"]["state"], "skipped_not_active")


class DestinationListingTests(unittest.TestCase):
    def test_listing_is_read_only_and_uses_selected_account(self):
        accounts = [{"id": "act_999", "name": "Fixture Account"}]
        campaigns = [{"id": "campaign-1", "name": "Fixture Campaign"}]
        adsets = [{"id": "adset-1", "name": "Fixture Ad Set"}]
        output = io.StringIO()
        with patch.dict(os.environ, {}, clear=True), patch.object(
            destinations.meta_api,
            "get_access_token",
            return_value="fixture-token",
        ) as get_token, patch.object(
            destinations.meta_api,
            "list_ad_accounts",
            return_value=accounts,
        ) as list_accounts, patch.object(
            destinations.meta_api,
            "list_campaigns",
            return_value=campaigns,
        ) as list_campaigns, patch.object(
            destinations.meta_api,
            "list_ad_sets",
            return_value=adsets,
        ) as list_adsets, contextlib.redirect_stdout(output):
            exit_code = destinations.main(["--ad-account", "999"])

        self.assertEqual(exit_code, 0)
        get_token.assert_called_once_with()
        list_accounts.assert_called_once_with(limit=100)
        self.assertEqual(
            list_campaigns.call_args.kwargs["ad_account"],
            "act_999",
        )
        self.assertEqual(
            list_adsets.call_args.kwargs["ad_account"],
            "act_999",
        )
        payload = json.loads(output.getvalue())
        self.assertTrue(payload["read_only"])
        self.assertEqual(payload["accounts"], accounts)
        self.assertEqual(payload["campaigns"], campaigns)
        self.assertEqual(payload["adsets"], adsets)


if __name__ == "__main__":
    unittest.main()
