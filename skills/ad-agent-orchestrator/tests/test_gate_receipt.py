import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path


SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
_SPEC = importlib.util.spec_from_file_location(
    "gate_receipt", SCRIPTS_DIR / "gate_receipt.py"
)
gate_receipt = importlib.util.module_from_spec(_SPEC)
assert _SPEC.loader is not None
sys.modules["gate_receipt"] = gate_receipt
_SPEC.loader.exec_module(gate_receipt)


class GateReceiptTests(unittest.TestCase):
    def setUp(self):
        self._temp_dir = tempfile.TemporaryDirectory()
        self.workspace = Path(self._temp_dir.name)
        self.run_id = "test-run-1"

    def tearDown(self):
        self._temp_dir.cleanup()

    def _write_artifact(self, relative_path: str, content: bytes) -> Path:
        path = self.workspace / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def _create_scope(
        self,
        gate: str = "G1",
        *,
        artifact_paths=None,
        raw_values=None,
        command=None,
    ) -> dict:
        return gate_receipt.create_scope(
            self.workspace,
            self.run_id,
            gate,
            artifact_paths or [],
            raw_values or [],
            command,
        )

    def _record_receipt(
        self,
        gate: str,
        decision: str,
        confirmation: str,
        *,
        scope_file=None,
        scope_sha256=None,
        reason=None,
    ) -> dict:
        return gate_receipt.record_receipt(
            self.workspace,
            self.run_id,
            gate,
            decision,
            confirmation,
            scope_file,
            scope_sha256,
            reason,
            None,
        )

    def test_scope_hashing_is_deterministic(self):
        first = self._create_scope(raw_values=["plan=alpha"])
        second = self._create_scope(raw_values=["plan=alpha"])
        self.assertEqual(first["scope_sha256"], second["scope_sha256"])
        self.assertTrue(first["scope_sha256"].startswith("sha256:"))

    def test_scope_hashing_changes_with_values(self):
        alpha = self._create_scope(raw_values=["plan=alpha"])
        beta = self._create_scope(raw_values=["plan=beta"])
        self.assertNotEqual(alpha["scope_sha256"], beta["scope_sha256"])

    def test_scope_hashing_includes_artifact_content(self):
        artifact = self._write_artifact("artifacts/brief.txt", b"version-one")
        scoped = self._create_scope(artifact_paths=[str(artifact.relative_to(self.workspace))])
        manifest_path = self.workspace / scoped["scope_file"]
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(len(manifest["artifacts"]), 1)
        self.assertEqual(manifest["artifacts"][0]["size_bytes"], len(b"version-one"))
        self.assertEqual(scoped["scope_sha256"], "sha256:{}".format(
            gate_receipt.sha256_bytes(gate_receipt.canonical_json_bytes(manifest))
        ))

    def test_artifact_drift_detected_on_modify(self):
        artifact = self._write_artifact("artifacts/plan.json", b'{"cells":1}')
        scoped = self._create_scope(artifact_paths=[str(artifact.relative_to(self.workspace))])
        artifact.write_bytes(b'{"cells":2}')
        with self.assertRaises(gate_receipt.GateDriftError):
            gate_receipt.verify_scope(
                self.workspace,
                self.run_id,
                "G1",
                scoped["scope_file"],
                scoped["scope_sha256"],
            )

    def test_artifact_drift_detected_on_delete(self):
        artifact = self._write_artifact("artifacts/plan.json", b'{"cells":1}')
        scoped = self._create_scope(artifact_paths=[str(artifact.relative_to(self.workspace))])
        artifact.unlink()
        with self.assertRaises(gate_receipt.GateDriftError):
            gate_receipt.verify_scope(
                self.workspace,
                self.run_id,
                "G1",
                scoped["scope_file"],
                scoped["scope_sha256"],
            )

    def test_validate_run_id_uses_lineage_rule_as_gate_error(self):
        self.assertEqual(
            gate_receipt.validate_run_id("20260712-202500-offline-mode-hook-test"),
            "20260712-202500-offline-mode-hook-test",
        )
        with self.assertRaises(gate_receipt.GateContractError):
            gate_receipt.validate_run_id("../../outside")
        with self.assertRaises(gate_receipt.GateContractError):
            gate_receipt.validate_run_id(".")
        self.assertFalse(hasattr(gate_receipt, "RUN_ID_RE"))

    def test_sensitive_value_key_rejected(self):
        with self.assertRaises(gate_receipt.GateContractError):
            self._create_scope(raw_values=["api_key=not-allowed"])

    def test_sensitive_artifact_path_rejected(self):
        env_file = self._write_artifact(".env", b"SECRET=1")
        with self.assertRaises(gate_receipt.GateContractError):
            self._create_scope(artifact_paths=[str(env_file.relative_to(self.workspace))])

    def test_credential_text_in_command_rejected(self):
        with self.assertRaises(gate_receipt.GateContractError):
            self._create_scope(command="curl -H 'Authorization: Bearer eyJsecret'")

    def test_g9_approved_requires_exact_activate(self):
        scoped = self._create_scope(gate="G9", raw_values=["budget=100"])
        with self.assertRaises(gate_receipt.GateContractError) as ctx:
            self._record_receipt(
                "G9",
                "approved",
                "activate",
                scope_file=scoped["scope_file"],
                scope_sha256=scoped["scope_sha256"],
            )
        self.assertIn("ACTIVATE", str(ctx.exception))

    def test_g9_approved_accepts_activate(self):
        scoped = self._create_scope(gate="G9", raw_values=["budget=100"])
        result = self._record_receipt(
            "G9",
            "approved",
            "ACTIVATE",
            scope_file=scoped["scope_file"],
            scope_sha256=scoped["scope_sha256"],
        )
        self.assertTrue(result["scope_verified"])
        self.assertTrue((self.workspace / result["gates_file"]).is_file())

    def test_verify_specific_approved_g9_receipt(self):
        scoped = self._create_scope(gate="G9", raw_values=["entity_id=123"])
        recorded = self._record_receipt(
            "G9",
            "approved",
            "ACTIVATE",
            scope_file=scoped["scope_file"],
            scope_sha256=scoped["scope_sha256"],
        )
        verified = gate_receipt.verify_approved_receipt(
            self.workspace,
            self.run_id,
            "G9",
            recorded["receipt_id"],
        )
        self.assertEqual(verified["receipt_id"], recorded["receipt_id"])
        self.assertEqual(verified["gate_id"], "G9")
        self.assertEqual(verified["decision"], "approved")
        self.assertEqual(verified["scope_file"], scoped["scope_file"])

    def test_verify_specific_receipt_rejects_missing_id(self):
        scoped = self._create_scope(gate="G9", raw_values=["entity_id=123"])
        self._record_receipt(
            "G9",
            "approved",
            "ACTIVATE",
            scope_file=scoped["scope_file"],
            scope_sha256=scoped["scope_sha256"],
        )
        with self.assertRaisesRegex(gate_receipt.GateContractError, "not found"):
            gate_receipt.verify_approved_receipt(
                self.workspace,
                self.run_id,
                "G9",
                "missing-receipt",
            )

    def test_verify_specific_receipt_rejects_wrong_gate(self):
        scoped = self._create_scope(gate="G8", raw_values=["entity_id=123"])
        recorded = self._record_receipt(
            "G8",
            "approved",
            "deploy paused",
            scope_file=scoped["scope_file"],
            scope_sha256=scoped["scope_sha256"],
        )
        with self.assertRaisesRegex(gate_receipt.GateContractError, "not G9"):
            gate_receipt.verify_approved_receipt(
                self.workspace,
                self.run_id,
                "G9",
                recorded["receipt_id"],
            )

    def test_verify_specific_receipt_rejects_unapproved_decision(self):
        recorded = self._record_receipt(
            "G9",
            "rejected",
            "do not activate",
            reason="budget needs review",
        )
        with self.assertRaisesRegex(gate_receipt.GateContractError, "not approved"):
            gate_receipt.verify_approved_receipt(
                self.workspace,
                self.run_id,
                "G9",
                recorded["receipt_id"],
            )

    def test_verify_specific_receipt_detects_scope_drift(self):
        artifact = self._write_artifact("artifacts/activation.json", b'{"id":"123"}')
        scoped = self._create_scope(
            gate="G9",
            artifact_paths=[str(artifact.relative_to(self.workspace))],
        )
        recorded = self._record_receipt(
            "G9",
            "approved",
            "ACTIVATE",
            scope_file=scoped["scope_file"],
            scope_sha256=scoped["scope_sha256"],
        )
        artifact.write_bytes(b'{"id":"456"}')
        with self.assertRaises(gate_receipt.GateDriftError):
            gate_receipt.verify_approved_receipt(
                self.workspace,
                self.run_id,
                "G9",
                recorded["receipt_id"],
            )

    def test_verify_specific_receipt_rejects_stale_g9_decision(self):
        first_scope = self._create_scope(gate="G9", raw_values=["entity_id=123"])
        first = self._record_receipt(
            "G9",
            "approved",
            "ACTIVATE",
            scope_file=first_scope["scope_file"],
            scope_sha256=first_scope["scope_sha256"],
        )
        second_scope = self._create_scope(gate="G9", raw_values=["entity_id=456"])
        self._record_receipt(
            "G9",
            "approved",
            "ACTIVATE",
            scope_file=second_scope["scope_file"],
            scope_sha256=second_scope["scope_sha256"],
        )
        with self.assertRaisesRegex(gate_receipt.GateDriftError, "not the latest"):
            gate_receipt.verify_approved_receipt(
                self.workspace,
                self.run_id,
                "G9",
                first["receipt_id"],
            )

    def test_record_receipt_appends_to_gates_jsonl(self):
        scoped = self._create_scope(gate="G2", raw_values=["matrix=2x2"])
        result = self._record_receipt(
            "G2",
            "approved",
            "looks good",
            scope_file=scoped["scope_file"],
            scope_sha256=scoped["scope_sha256"],
        )
        gates_path = self.workspace / result["gates_file"]
        lines = [line for line in gates_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertEqual(len(lines), 1)
        receipt = json.loads(lines[0])
        self.assertEqual(receipt["receipt_id"], result["receipt_id"])
        self.assertEqual(receipt["gate_id"], "G2")
        self.assertEqual(receipt["decision"], "approved")
        self.assertEqual(receipt["confirmation"], "looks good")

    def test_record_multiple_receipts_append(self):
        scope_g1 = self._create_scope(gate="G1", raw_values=["research=on"])
        scope_g2 = self._create_scope(gate="G2", raw_values=["matrix=2x2"])
        first = self._record_receipt(
            "G1",
            "approved",
            "approved g1",
            scope_file=scope_g1["scope_file"],
            scope_sha256=scope_g1["scope_sha256"],
        )
        second = self._record_receipt(
            "G2",
            "approved",
            "approved g2",
            scope_file=scope_g2["scope_file"],
            scope_sha256=scope_g2["scope_sha256"],
        )
        gates_path = self.workspace / first["gates_file"]
        self.assertEqual(gates_path, self.workspace / second["gates_file"])
        lines = [line for line in gates_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertEqual(len(lines), 2)
        gate_ids = {json.loads(line)["gate_id"] for line in lines}
        self.assertEqual(gate_ids, {"G1", "G2"})

    def test_rejected_receipt_requires_reason(self):
        with self.assertRaises(gate_receipt.GateContractError):
            self._record_receipt("G3", "rejected", "no thanks")

    def test_verify_receipts_latest_valid(self):
        scoped = self._create_scope(gate="G6", raw_values=["copy=final"])
        self._record_receipt(
            "G6",
            "approved",
            "copy approved",
            scope_file=scoped["scope_file"],
            scope_sha256=scoped["scope_sha256"],
        )
        summary, valid = gate_receipt.verify_receipts(self.workspace, self.run_id, "latest")
        self.assertTrue(valid)
        self.assertEqual(summary["receipts_checked"], 1)
        self.assertTrue(summary["results"][0]["valid"])

    def test_verify_receipts_detects_artifact_drift(self):
        artifact = self._write_artifact("artifacts/copy.txt", b"original copy")
        scoped = self._create_scope(
            gate="G6",
            artifact_paths=[str(artifact.relative_to(self.workspace))],
        )
        self._record_receipt(
            "G6",
            "approved",
            "copy approved",
            scope_file=scoped["scope_file"],
            scope_sha256=scoped["scope_sha256"],
        )
        artifact.write_bytes(b"changed copy")
        summary, valid = gate_receipt.verify_receipts(self.workspace, self.run_id, "latest")
        self.assertFalse(valid)
        self.assertEqual(summary["receipts_checked"], 1)
        self.assertFalse(summary["results"][0]["valid"])
        self.assertTrue(summary["results"][0]["errors"])

    def test_verify_receipts_all_mode_checks_every_receipt(self):
        scope_g1 = self._create_scope(gate="G1", raw_values=["research=on"])
        scope_g2 = self._create_scope(gate="G2", raw_values=["matrix=2x2"])
        self._record_receipt(
            "G1",
            "approved",
            "approved g1",
            scope_file=scope_g1["scope_file"],
            scope_sha256=scope_g1["scope_sha256"],
        )
        self._record_receipt(
            "G2",
            "approved",
            "approved g2",
            scope_file=scope_g2["scope_file"],
            scope_sha256=scope_g2["scope_sha256"],
        )
        summary, valid = gate_receipt.verify_receipts(self.workspace, self.run_id, "all")
        self.assertTrue(valid)
        self.assertEqual(summary["receipts_checked"], 2)
        self.assertTrue(all(result["valid"] for result in summary["results"]))

    def test_gate_receipt_tests_are_offline(self):
        text = Path(__file__).read_text(encoding="utf-8")
        forbidden = ("requests", "urllib", "http.client", "subprocess", "socket")
        for module in forbidden:
            with self.subTest(module=module):
                self.assertNotIn(f"import {module}", text)


if __name__ == "__main__":
    unittest.main()
