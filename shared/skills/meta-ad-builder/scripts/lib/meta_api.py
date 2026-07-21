"""Shared, safety-first Meta Marketing API helpers (compatibility facade).

Credentials are read from the environment and are never included in log
messages. Account-scoped helpers accept an optional ``ad_account`` override;
otherwise they use ``META_AD_ACCOUNT_ID``.

Implementation is split across:

- ``meta_http`` — env/account helpers + Graph transport facade
- ``meta_upload`` — image/video upload
- ``meta_structure`` — campaign/adset/ad create + status
- ``meta_listing`` — accounts/campaigns/adsets

Canonical retry/redact/pagination transport: ``scripts/lib/meta_graph.py``.
"""

from __future__ import annotations

from . import meta_http
from . import meta_listing
from . import meta_structure
from . import meta_upload

# Bound for tests that patch ``meta_api.requests`` / ``meta_api.time``.
requests = meta_http.graph.requests
time = meta_http.graph.time

# Transport / env constants and helpers
DEFAULT_API_VERSION = meta_http.DEFAULT_API_VERSION
API_VERSION = meta_http.API_VERSION
BASE_URL = meta_http.BASE_URL
DEFAULT_MAX_ATTEMPTS = meta_http.DEFAULT_MAX_ATTEMPTS
MAX_ALLOWED_ATTEMPTS = meta_http.MAX_ALLOWED_ATTEMPTS
RETRYABLE_HTTP_STATUSES = meta_http.RETRYABLE_HTTP_STATUSES
RETRYABLE_GRAPH_CODES = meta_http.RETRYABLE_GRAPH_CODES
SAFE_ERROR_KEYS = meta_http.SAFE_ERROR_KEYS
JSON_FORM_FIELDS = meta_http.JSON_FORM_FIELDS
MetaGraphError = meta_http.MetaGraphError

get_base_url = meta_http.get_base_url
get_access_token = meta_http.get_access_token
normalize_ad_account_id = meta_http.normalize_ad_account_id
get_ad_account_id = meta_http.get_ad_account_id
resolve_output_dir = meta_http.resolve_output_dir
_bounded_attempts = meta_http._bounded_attempts
_redact = meta_http._redact
_safe_error = meta_http._safe_error
_print_api_error = meta_http._print_api_error
_rewind_files = meta_http._rewind_files
_retry_delay = meta_http._retry_delay
_is_retryable = meta_http._is_retryable
_request_json = meta_http._request_json
request_json = meta_http.request_json
_encode_form_payload = meta_http._encode_form_payload
encode_form_payload = meta_http.encode_form_payload

# Upload
VIDEO_CHUNK_THRESHOLD_MB = meta_upload.VIDEO_CHUNK_THRESHOLD_MB
VIDEO_CHUNK_THRESHOLD_BYTES = meta_upload.VIDEO_CHUNK_THRESHOLD_BYTES
choose_video_upload_mode = meta_upload.choose_video_upload_mode
get_video_upload_mode = meta_upload.get_video_upload_mode
upload_image = meta_upload.upload_image
upload_video_simple = meta_upload.upload_video_simple
upload_video_chunked = meta_upload.upload_video_chunked
upload_video = meta_upload.upload_video
wait_for_video_processing = meta_upload.wait_for_video_processing

# Structure / status
ENTITY_TYPES = meta_structure.ENTITY_TYPES
ENTITY_STATUSES = meta_structure.ENTITY_STATUSES
create_ad = meta_structure.create_ad
build_campaign_payload = meta_structure.build_campaign_payload
create_campaign = meta_structure.create_campaign
build_ad_set_payload = meta_structure.build_ad_set_payload
create_ad_set = meta_structure.create_ad_set
create_adset = meta_structure.create_adset
update_entity_status = meta_structure.update_entity_status
set_entity_status = meta_structure.set_entity_status

# Listing
_list_edge = meta_listing._list_edge
_status_filter = meta_listing._status_filter
list_ad_accounts = meta_listing.list_ad_accounts
list_campaigns = meta_listing.list_campaigns
list_ad_sets = meta_listing.list_ad_sets
list_adsets = meta_listing.list_adsets

__all__ = [
    "API_VERSION",
    "BASE_URL",
    "DEFAULT_API_VERSION",
    "DEFAULT_MAX_ATTEMPTS",
    "ENTITY_STATUSES",
    "ENTITY_TYPES",
    "JSON_FORM_FIELDS",
    "MAX_ALLOWED_ATTEMPTS",
    "MetaGraphError",
    "RETRYABLE_GRAPH_CODES",
    "RETRYABLE_HTTP_STATUSES",
    "SAFE_ERROR_KEYS",
    "VIDEO_CHUNK_THRESHOLD_BYTES",
    "VIDEO_CHUNK_THRESHOLD_MB",
    "build_ad_set_payload",
    "build_campaign_payload",
    "choose_video_upload_mode",
    "create_ad",
    "create_ad_set",
    "create_adset",
    "create_campaign",
    "encode_form_payload",
    "get_access_token",
    "get_ad_account_id",
    "get_base_url",
    "get_video_upload_mode",
    "list_ad_accounts",
    "list_ad_sets",
    "list_adsets",
    "list_campaigns",
    "normalize_ad_account_id",
    "request_json",
    "resolve_output_dir",
    "set_entity_status",
    "update_entity_status",
    "upload_image",
    "upload_video",
    "upload_video_chunked",
    "upload_video_simple",
    "wait_for_video_processing",
]
