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
FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"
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


deploy = load_script("deploy-ad.py", "_test_meta_deploy")


class DeployCliTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.output = self.root / "outputs"
        self.image_one = self.root / "creative-one.png"
        self.image_two = self.root / "creative-two.png"
        self.video = self.root / "creative.mp4"
        self.image_one.write_bytes(b"image-one")
        self.image_two.write_bytes(b"image-two")
        self.video.write_bytes(b"video")
        self.copy_file = FIXTURES_DIR / "copy.json"

    def tearDown(self):
        self.temporary.cleanup()

    def result_payload(self):
        matches = list(self.output.rglob("deployment_results.json"))
        self.assertEqual(len(matches), 1)
        return matches[0], json.loads(matches[0].read_text(encoding="utf-8"))

    def test_dry_run_makes_zero_api_calls_and_skips_lineage(self):
        output = io.StringIO()
        args = [
            "--dry-run",
            "--ad-account",
            "999",
            "--adset-id",
            "adset-1",
            "--copy-file",
            str(self.copy_file),
            "--link",
            "https://example.com/offer",
            "--page-id",
            "page-1",
            "--image",
            str(self.image_one),
            "--video",
            str(self.video),
            "--run-id",
            "run-1",
            "--concept-id",
            "concept-1",
            "--source-id",
            "source-1",
            "--arcads-asset-id",
            "arcads-1",
            "--hypothesis",
            "A specific proof-led hook will improve qualified clicks.",
        ]
        with patch.dict(
            os.environ,
            {"OUTPUT_BASE": str(self.output)},
            clear=True,
        ), patch.object(
            deploy.meta_api,
            "_request_json",
            side_effect=AssertionError("network helper called"),
        ), patch.object(
            deploy.meta_api,
            "upload_image",
        ) as upload_image, patch.object(
            deploy.meta_api,
            "upload_video",
        ) as upload_video, patch.object(
            deploy.meta_api,
            "create_ad",
        ) as create_ad, patch.object(
            deploy.ad_agent_lineage,
            "append_event",
        ) as append_event, contextlib.redirect_stdout(output):
            exit_code = deploy.main(args)

        self.assertEqual(exit_code, 0)
        upload_image.assert_not_called()
        upload_video.assert_not_called()
        create_ad.assert_not_called()
        append_event.assert_not_called()
        _path, payload = self.result_payload()
        self.assertTrue(payload["dry_run"])
        self.assertEqual(payload["status"], "PAUSED")
        self.assertEqual(payload["ad_account_id"], "act_999")
        self.assertEqual(payload["run_id"], "run-1")
        self.assertEqual(payload["lineage"]["state"], "skipped_dry_run")
        self.assertEqual(payload["provenance"]["concept_id"], "concept-1")
        self.assertEqual(len(payload["ads"]), 2)
        self.assertTrue(all(ad["result"] == "planned" for ad in payload["ads"]))
        self.assertEqual(payload["ads"][1]["upload_mode"], "simple")

    def test_existing_dry_run_cli_remains_compatible(self):
        args = [
            "--dry-run",
            "--adset-id",
            "adset-legacy",
            "--copy-file",
            str(self.copy_file),
            "--link",
            "https://example.com",
            "--page-id",
            "page-legacy",
            "--image",
            str(self.image_one),
        ]
        with patch.dict(
            os.environ,
            {"OUTPUT_BASE": str(self.output)},
            clear=True,
        ), patch.object(
            deploy.meta_api,
            "_request_json",
            side_effect=AssertionError("network helper called"),
        ), contextlib.redirect_stdout(io.StringIO()):
            exit_code = deploy.main(args)

        self.assertEqual(exit_code, 0)
        _path, payload = self.result_payload()
        self.assertIsNone(payload["run_id"])
        self.assertEqual(payload["ads"][0]["ad_id"], "dry_run")

    def test_real_created_ads_append_one_lineage_event_each(self):
        append_event = Mock(
            side_effect=[
                {"event_id": "event-1"},
                {"event_id": "event-2"},
            ]
        )
        lineage_file = self.root / "lineage.jsonl"
        args = [
            "--ad-account",
            "999",
            "--adset-id",
            "adset-1",
            "--copy-file",
            str(self.copy_file),
            "--link",
            "https://example.com/offer",
            "--page-id",
            "page-1",
            "--pixel-id",
            "pixel-1",
            "--image",
            str(self.image_one),
            "--image",
            str(self.image_two),
            "--run-id",
            "run-real",
            "--concept-id",
            "concept-real",
            "--source-id",
            "research-real",
            "--arcads-asset-id",
            "arcads-real",
            "--hypothesis",
            "Two distinct visual treatments test the same proof.",
            "--lineage-file",
            str(lineage_file),
        ]
        with patch.dict(
            os.environ,
            {
                "OUTPUT_BASE": str(self.output),
                "META_ACCESS_TOKEN": "fixture-secret-token",
            },
            clear=True,
        ), patch.object(
            deploy.meta_api,
            "_request_json",
            side_effect=AssertionError("unexpected low-level request"),
        ), patch.object(
            deploy.meta_api,
            "get_access_token",
            return_value="fixture-secret-token",
        ), patch.object(
            deploy.meta_api,
            "get_ad_account_id",
            return_value="act_999",
        ), patch.object(
            deploy.meta_api,
            "upload_image",
            side_effect=["hash-1", "hash-2"],
        ) as upload_image, patch.object(
            deploy.meta_api,
            "create_ad",
            side_effect=["111111111111111", "222222222222222"],
        ) as create_ad, patch.object(
            deploy.ad_agent_lineage,
            "append_event",
            append_event,
        ), contextlib.redirect_stdout(io.StringIO()):
            exit_code = deploy.main(args)

        self.assertEqual(exit_code, 0)
        self.assertEqual(upload_image.call_count, 2)
        self.assertTrue(
            all(
                call.kwargs["ad_account"] == "999"
                for call in upload_image.call_args_list
            )
        )
        self.assertEqual(create_ad.call_count, 2)
        self.assertTrue(
            all(call.kwargs["status"] == "PAUSED" for call in create_ad.call_args_list)
        )
        self.assertTrue(
            all(
                call.kwargs["ad_account"] == "999"
                for call in create_ad.call_args_list
            )
        )
        self.assertEqual(append_event.call_count, 2)
        expected_ids = ["111111111111111", "222222222222222"]
        for expected_id, call in zip(expected_ids, append_event.call_args_list):
            self.assertEqual(call.args[0], "run-real")
            self.assertEqual(call.args[1], "ad.deployed")
            self.assertEqual(call.args[3], lineage_file)
            self.assertEqual(call.args[2]["concept_id"], "concept-real")
            self.assertEqual(call.args[2]["ad_id"], expected_id)

        result_path, payload = self.result_payload()
        self.assertEqual(payload["lineage"]["state"], "appended")
        self.assertEqual(
            payload["lineage"]["events"],
            [
                {"event_id": "event-1", "ad_id": "111111111111111"},
                {"event_id": "event-2", "ad_id": "222222222222222"},
            ],
        )
        self.assertEqual(
            append_event.call_args_list[0].args[2]["deployment_results_path"],
            str(result_path.resolve()),
        )
        self.assertNotIn("fixture-secret-token", result_path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
