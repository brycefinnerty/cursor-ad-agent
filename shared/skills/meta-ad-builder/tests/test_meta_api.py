import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

TEST_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = TEST_ROOT / "scripts"
FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from lib import meta_api
from lib import meta_http
from lib import meta_upload

META_RESPONSES = json.loads(
    (FIXTURES_DIR / "meta_responses.json").read_text(encoding="utf-8")
)


class FakeResponse:
    def __init__(self, status_code, payload, headers=None):
        self.status_code = status_code
        self._payload = payload
        self.headers = headers or {}

    def json(self):
        return self._payload


class MetaApiPayloadTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(
            os.environ,
            {
                "META_ACCESS_TOKEN": "fixture-secret-token",
                "META_AD_ACCOUNT_ID": "123456789",
                "META_API_VERSION": "v23.0",
            },
            clear=False,
        )
        self.env.start()

    def tearDown(self):
        self.env.stop()

    def test_account_override_is_normalized_per_call(self):
        self.assertEqual(meta_api.get_ad_account_id(), "act_123456789")
        self.assertEqual(
            meta_api.get_ad_account_id("987654321"),
            "act_987654321",
        )
        self.assertEqual(
            meta_api.get_ad_account_id("act_555"),
            "act_555",
        )

    def test_campaign_payloads_are_paused_and_budget_mode_aware(self):
        cbo = meta_api.build_campaign_payload(
            "CBO Test",
            "OUTCOME_SALES",
            budget_mode="CBO",
            daily_budget=10000,
        )
        self.assertEqual(cbo["status"], "PAUSED")
        self.assertEqual(cbo["daily_budget"], 10000)
        self.assertEqual(cbo["pacing_type"], ["standard"])
        self.assertNotIn("is_adset_budget_sharing_enabled", cbo)

        abo = meta_api.build_campaign_payload(
            "ABO Test",
            "OUTCOME_LEADS",
            budget_mode="ABO",
        )
        self.assertEqual(abo["status"], "PAUSED")
        self.assertNotIn("daily_budget", abo)
        self.assertFalse(abo["is_adset_budget_sharing_enabled"])

        with self.assertRaisesRegex(ValueError, "require"):
            meta_api.build_campaign_payload(
                "Bad CBO",
                "OUTCOME_SALES",
                budget_mode="CBO",
            )
        with self.assertRaisesRegex(ValueError, "belong"):
            meta_api.build_campaign_payload(
                "Bad ABO",
                "OUTCOME_SALES",
                budget_mode="ABO",
                daily_budget=1000,
            )

    def test_adset_payloads_handle_abo_cbo_and_promoted_object(self):
        targeting = {
            "geo_locations": {"countries": ["US"]},
            "age_min": 18,
            "age_max": 65,
        }
        abo = meta_api.build_ad_set_payload(
            "ABO Broad",
            "campaign-1",
            targeting,
            budget_mode="ABO",
            daily_budget=5000,
            pixel_id="pixel-1",
            conversion_event="PURCHASE",
        )
        self.assertEqual(abo["status"], "PAUSED")
        self.assertEqual(abo["daily_budget"], 5000)
        self.assertEqual(
            abo["promoted_object"],
            {"pixel_id": "pixel-1", "custom_event_type": "PURCHASE"},
        )

        cbo = meta_api.build_ad_set_payload(
            "CBO Broad",
            "campaign-2",
            targeting,
            budget_mode="CBO",
            optimization_goal="LANDING_PAGE_VIEWS",
        )
        self.assertEqual(cbo["status"], "PAUSED")
        self.assertNotIn("daily_budget", cbo)
        self.assertNotIn("promoted_object", cbo)

        with self.assertRaisesRegex(ValueError, "OFFSITE_CONVERSIONS"):
            meta_api.build_ad_set_payload(
                "Missing Pixel",
                "campaign-3",
                targeting,
                budget_mode="CBO",
            )

    def test_video_threshold_is_strictly_above_90_mib(self):
        threshold = meta_api.VIDEO_CHUNK_THRESHOLD_BYTES
        self.assertEqual(meta_api.choose_video_upload_mode(threshold - 1), "simple")
        self.assertEqual(meta_api.choose_video_upload_mode(threshold), "simple")
        self.assertEqual(meta_api.choose_video_upload_mode(threshold + 1), "chunked")

    def test_upload_video_dispatches_by_real_file_size(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            small = Path(temp_dir) / "small.mp4"
            large = Path(temp_dir) / "large.mp4"
            small.write_bytes(b"x")
            with large.open("wb") as handle:
                handle.truncate(meta_api.VIDEO_CHUNK_THRESHOLD_BYTES + 1)

            with patch.object(
                meta_upload,
                "upload_video_simple",
                return_value="simple-id",
            ) as simple, patch.object(
                meta_upload,
                "upload_video_chunked",
                return_value="chunked-id",
            ) as chunked:
                self.assertEqual(meta_api.upload_video(small), "simple-id")
                self.assertEqual(meta_api.upload_video(large), "chunked-id")

            simple.assert_called_once()
            chunked.assert_called_once()

    def test_chunked_upload_uses_start_transfer_finish_offsets(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            video = Path(temp_dir) / "video.mp4"
            video.write_bytes(b"0123456789")
            responses = [
                {
                    "upload_session_id": "session-1",
                    "video_id": "video-1",
                    "start_offset": "0",
                    "end_offset": "4",
                },
                {"start_offset": "4", "end_offset": "8"},
                {"start_offset": "8", "end_offset": "10"},
                {"start_offset": "10", "end_offset": "10"},
                {"success": True},
            ]
            with patch.object(
                meta_http,
                "request_json",
                side_effect=responses,
            ) as request:
                video_id = meta_api.upload_video_chunked(video)

        self.assertEqual(video_id, "video-1")
        phases = [call.kwargs["data"]["upload_phase"] for call in request.call_args_list]
        self.assertEqual(
            phases,
            ["start", "transfer", "transfer", "transfer", "finish"],
        )

    def test_video_processing_get_uses_bearer_header_without_query_token(self):
        ready = {
            "status": {
                "processing_phase": {"status": "complete"},
                "video_status": "ready",
            },
            "thumbnails": {
                "data": [
                    {
                        "uri": "https://example.invalid/preferred.jpg",
                        "is_preferred": True,
                    }
                ]
            },
        }
        with patch.object(
            meta_http,
            "request_json",
            return_value=ready,
        ) as request, patch.object(
            meta_upload.time,
            "sleep",
        ), contextlib.redirect_stdout(io.StringIO()):
            thumbnail = meta_api.wait_for_video_processing(
                "video-1",
                max_wait=1,
                poll_initial=1,
            )

        self.assertEqual(
            thumbnail,
            "https://example.invalid/preferred.jpg",
        )
        call = request.call_args
        self.assertEqual(call.args[0], "GET")
        self.assertNotIn("access_token", call.kwargs["params"])
        self.assertNotIn(
            "fixture-secret-token",
            json.dumps(call.kwargs["params"]),
        )
        self.assertEqual(
            call.kwargs["headers"]["Authorization"],
            "Bearer fixture-secret-token",
        )
        self.assertEqual(
            call.kwargs["secret_values"],
            ["fixture-secret-token"],
        )

    def test_video_thumbnail_fallback_get_has_no_query_token(self):
        with patch.object(
            meta_http,
            "request_json",
            side_effect=[
                None,
                {"picture": "https://example.invalid/fallback.jpg"},
            ],
        ) as request, patch.object(
            meta_upload.time,
            "sleep",
        ), contextlib.redirect_stdout(io.StringIO()):
            thumbnail = meta_api.wait_for_video_processing(
                "video-2",
                max_wait=1,
                poll_initial=1,
            )

        self.assertEqual(thumbnail, "https://example.invalid/fallback.jpg")
        self.assertEqual(request.call_count, 2)
        for call in request.call_args_list:
            self.assertEqual(call.args[0], "GET")
            self.assertNotIn("access_token", call.kwargs["params"])
            self.assertNotIn(
                "fixture-secret-token",
                json.dumps(call.kwargs["params"]),
            )
            self.assertEqual(
                call.kwargs["headers"]["Authorization"],
                "Bearer fixture-secret-token",
            )

    def test_retry_is_bounded_even_when_requested_attempts_are_unbounded(self):
        response = FakeResponse(500, META_RESPONSES["transient_error"])
        with patch.object(
            meta_api.requests,
            "request",
            return_value=response,
        ) as request, patch.object(meta_api.time, "sleep") as sleep:
            result = meta_api._request_json(
                "POST",
                "https://graph.facebook.com/v23.0/test",
                data={"access_token": "fixture-secret-token"},
                max_attempts=999,
                action="testing retries",
            )

        self.assertIsNone(result)
        self.assertEqual(request.call_count, meta_api.MAX_ALLOWED_ATTEMPTS)
        self.assertEqual(sleep.call_count, meta_api.MAX_ALLOWED_ATTEMPTS - 1)

    def test_empty_success_response_retries_within_bound(self):
        responses = [
            FakeResponse(200, {}),
            FakeResponse(200, {"id": "created-after-retry"}),
        ]
        with patch.object(
            meta_api.requests,
            "request",
            side_effect=responses,
        ) as request, patch.object(meta_api.time, "sleep") as sleep:
            result = meta_api._request_json(
                "POST",
                "https://graph.facebook.com/v23.0/test",
                max_attempts=2,
                action="testing empty response",
            )

        self.assertEqual(result, {"id": "created-after-retry"})
        self.assertEqual(request.call_count, 2)
        sleep.assert_called_once()

    def test_api_errors_redact_access_token(self):
        response = FakeResponse(
            400,
            {
                "error": {
                    "message": "bad fixture-secret-token",
                    "code": 100,
                }
            },
        )
        output = io.StringIO()
        with patch.object(
            meta_api.requests,
            "request",
            return_value=response,
        ), contextlib.redirect_stdout(output):
            result = meta_api._request_json(
                "POST",
                "https://graph.facebook.com/v23.0/test",
                data={"access_token": "fixture-secret-token"},
                max_attempts=1,
                action="testing redaction",
            )

        self.assertIsNone(result)
        self.assertNotIn("fixture-secret-token", output.getvalue())
        self.assertIn("[REDACTED]", output.getvalue())

    def test_campaign_creation_serializes_safe_payload_and_uses_override(self):
        with patch.object(
            meta_http,
            "request_json",
            return_value=META_RESPONSES["campaign_created"],
        ) as request:
            campaign_id = meta_api.create_campaign(
                "Campaign",
                "OUTCOME_SALES",
                budget_mode="CBO",
                daily_budget=10000,
                ad_account="999",
            )

        self.assertEqual(campaign_id, "120000000000001")
        call = request.call_args
        self.assertIn("/act_999/campaigns", call.args[1])
        self.assertEqual(call.kwargs["data"]["status"], "PAUSED")
        self.assertEqual(call.kwargs["data"]["special_ad_categories"], "[]")
        self.assertEqual(call.kwargs["data"]["pacing_type"], '["standard"]')

    def test_listing_follows_bounded_cursor_pagination(self):
        first = {
            "data": [{"id": "campaign-1"}],
            "paging": {
                "next": "https://example.invalid/with-token",
                "cursors": {"after": "cursor-1"},
            },
        }
        second = {"data": [{"id": "campaign-2"}], "paging": {}}
        with patch.object(
            meta_http.graph,
            "request_json",
            side_effect=[first, second],
        ) as request:
            rows = meta_api.list_campaigns(ad_account="999", limit=20)

        self.assertEqual([row["id"] for row in rows], ["campaign-1", "campaign-2"])
        self.assertNotIn("after", request.call_args_list[0].kwargs["params"])
        self.assertEqual(
            request.call_args_list[1].kwargs["params"]["after"],
            "cursor-1",
        )
        for call in request.call_args_list:
            self.assertFalse(call.kwargs.get("raise_on_error", True))
            self.assertNotIn("access_token", call.kwargs.get("params") or {})
            self.assertNotIn(
                "fixture-secret-token",
                json.dumps(call.kwargs.get("params") or {}),
            )
            self.assertEqual(
                call.kwargs["headers"]["Authorization"],
                "Bearer fixture-secret-token",
            )
            self.assertEqual(
                call.kwargs["secret_values"],
                ["fixture-secret-token"],
            )

    def test_listing_soft_fails_to_empty_on_transport_error(self):
        with patch.object(
            meta_http.graph,
            "request_json",
            return_value=None,
        ) as request:
            rows = meta_api.list_campaigns(ad_account="999", limit=10)

        self.assertEqual(rows, [])
        self.assertFalse(request.call_args.kwargs.get("raise_on_error", True))
        self.assertEqual(
            request.call_args.kwargs["headers"]["Authorization"],
            "Bearer fixture-secret-token",
        )

    def test_create_ad_rejects_non_paused_status(self) -> None:
        with self.assertRaises(ValueError) as context:
            meta_api.create_ad(
                "adset-1",
                "Test Ad",
                {"creative_id": "creative-1"},
                status="ACTIVE",
            )
        self.assertIn("PAUSED", str(context.exception))


if __name__ == "__main__":
    unittest.main()
