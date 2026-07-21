"""Image and video upload helpers for the Meta Marketing API."""

from __future__ import annotations

import base64
import time
from pathlib import Path
from typing import Any, Optional

from . import meta_http

DEFAULT_MAX_ATTEMPTS = meta_http.DEFAULT_MAX_ATTEMPTS
VIDEO_CHUNK_THRESHOLD_MB = 90
VIDEO_CHUNK_THRESHOLD_BYTES = VIDEO_CHUNK_THRESHOLD_MB * 1024 * 1024


def choose_video_upload_mode(file_size_bytes: int) -> str:
    """Select chunked upload only when a file is larger than 90 MiB."""

    if file_size_bytes < 0:
        raise ValueError("file_size_bytes cannot be negative")
    return "chunked" if file_size_bytes > VIDEO_CHUNK_THRESHOLD_BYTES else "simple"


def get_video_upload_mode(path: Any) -> str:
    return choose_video_upload_mode(Path(path).stat().st_size)


def upload_image(
    path: Any,
    name: Optional[str] = None,
    *,
    ad_account: Optional[str] = None,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
) -> Optional[str]:
    """Upload an image to ``/adimages`` and return its image hash."""

    image_path = Path(path)
    if not image_path.is_file():
        print(f"  ERROR: image not found: {image_path}")
        return None
    image_b64 = base64.b64encode(image_path.read_bytes()).decode("ascii")
    url = f"{meta_http.get_base_url()}/{meta_http.get_ad_account_id(ad_account)}/adimages"
    result = meta_http.request_json(
        "POST",
        url,
        data={
            "access_token": meta_http.get_access_token(),
            "bytes": image_b64,
            "name": (name or image_path.stem)[:90],
        },
        timeout=120,
        max_attempts=max_attempts,
        action="uploading image",
    )
    images = result.get("images") if result else None
    if not isinstance(images, dict) or not images:
        meta_http._print_api_error(
            "uploading image", {"message": "Response had no images"}
        )
        return None
    first_image = next(iter(images.values()))
    image_hash = first_image.get("hash") if isinstance(first_image, dict) else None
    if not image_hash:
        meta_http._print_api_error(
            "uploading image", {"message": "Response had no image hash"}
        )
        return None
    print(f"  Uploaded image. hash={image_hash}")
    return str(image_hash)


def upload_video_simple(
    path: Any,
    *,
    ad_account: Optional[str] = None,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
) -> Optional[str]:
    """Upload a smaller video in one multipart request."""

    video_path = Path(path)
    url = f"{meta_http.get_base_url()}/{meta_http.get_ad_account_id(ad_account)}/advideos"
    with video_path.open("rb") as handle:
        result = meta_http.request_json(
            "POST",
            url,
            data={
                "access_token": meta_http.get_access_token(),
                "name": video_path.name.strip(),
            },
            files={"source": (video_path.name, handle, "video/mp4")},
            timeout=900,
            max_attempts=max_attempts,
            action="uploading video",
        )
    video_id = result.get("id") if result else None
    if not video_id:
        meta_http._print_api_error(
            "uploading video", {"message": "Response had no video ID"}
        )
        return None
    print(f"  Video uploaded (simple): {video_id}")
    return str(video_id)


def upload_video_chunked(
    path: Any,
    *,
    ad_account: Optional[str] = None,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
) -> Optional[str]:
    """Upload a large video with Meta's start/transfer/finish protocol."""

    video_path = Path(path)
    file_size = video_path.stat().st_size
    url = f"{meta_http.get_base_url()}/{meta_http.get_ad_account_id(ad_account)}/advideos"
    token = meta_http.get_access_token()
    started = meta_http.request_json(
        "POST",
        url,
        data={
            "access_token": token,
            "upload_phase": "start",
            "file_size": file_size,
        },
        timeout=120,
        max_attempts=max_attempts,
        action="starting chunked video upload",
    )
    if not started:
        return None
    required = ("upload_session_id", "video_id", "start_offset", "end_offset")
    if any(key not in started for key in required):
        meta_http._print_api_error(
            "starting chunked video upload",
            {"message": "Response omitted required upload offsets"},
        )
        return None

    session_id = str(started["upload_session_id"])
    video_id = str(started["video_id"])
    try:
        start = int(started["start_offset"])
        end = int(started["end_offset"])
    except (TypeError, ValueError):
        meta_http._print_api_error(
            "starting chunked video upload",
            {"message": "Response contained invalid upload offsets"},
        )
        return None

    seen_offsets = set()
    with video_path.open("rb") as handle:
        while start < file_size:
            if start in seen_offsets or end <= start:
                meta_http._print_api_error(
                    "transferring chunked video",
                    {"message": "Meta returned non-advancing upload offsets"},
                )
                return None
            seen_offsets.add(start)
            handle.seek(start)
            chunk = handle.read(min(end, file_size) - start)
            if not chunk:
                meta_http._print_api_error(
                    "transferring chunked video",
                    {"message": "Could not read the requested file chunk"},
                )
                return None
            transferred = meta_http.request_json(
                "POST",
                url,
                data={
                    "access_token": token,
                    "upload_phase": "transfer",
                    "upload_session_id": session_id,
                    "start_offset": start,
                },
                files={
                    "video_file_chunk": (
                        video_path.name.strip(),
                        chunk,
                        "video/mp4",
                    )
                },
                timeout=900,
                max_attempts=max_attempts,
                action="transferring chunked video",
            )
            if not transferred:
                return None
            try:
                next_start = int(transferred["start_offset"])
                next_end = int(transferred["end_offset"])
            except (KeyError, TypeError, ValueError):
                meta_http._print_api_error(
                    "transferring chunked video",
                    {"message": "Response contained invalid upload offsets"},
                )
                return None
            if next_start <= start and next_start < file_size:
                meta_http._print_api_error(
                    "transferring chunked video",
                    {"message": "Meta returned non-advancing upload offsets"},
                )
                return None
            start, end = next_start, next_end
            print(
                "    chunk done: "
                f"{min(start, file_size) / (1024 * 1024):.0f}/"
                f"{file_size / (1024 * 1024):.0f} MB"
            )

    finished = meta_http.request_json(
        "POST",
        url,
        data={
            "access_token": token,
            "upload_phase": "finish",
            "upload_session_id": session_id,
            "title": video_path.name.strip(),
        },
        timeout=120,
        max_attempts=max_attempts,
        action="finishing chunked video upload",
    )
    if finished is None:
        return None
    print(f"  Video uploaded (chunked): {video_id}")
    return video_id


def upload_video(
    path: Any,
    *,
    ad_account: Optional[str] = None,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
) -> Optional[str]:
    """Automatically choose simple or chunked upload for one video."""

    video_path = Path(path)
    if not video_path.is_file():
        print(f"  ERROR: video not found: {video_path}")
        return None
    size_mb = video_path.stat().st_size / (1024 * 1024)
    mode = get_video_upload_mode(video_path)
    print(f"  Uploading {video_path.name} ({size_mb:.1f} MB, {mode})...")
    if mode == "chunked":
        return upload_video_chunked(
            video_path,
            ad_account=ad_account,
            max_attempts=max_attempts,
        )
    return upload_video_simple(
        video_path,
        ad_account=ad_account,
        max_attempts=max_attempts,
    )


def wait_for_video_processing(
    video_id: str,
    max_wait: int = 420,
    *,
    poll_initial: int = 10,
    poll_max: int = 30,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
) -> Optional[str]:
    """Poll until both processing is complete and the video is ad-ready."""

    if max_wait <= 0:
        raise ValueError("max_wait must be positive")
    print("  Waiting for video processing...")
    url = f"{meta_http.get_base_url()}/{video_id}"
    token = meta_http.get_access_token()
    headers = meta_http.graph.bearer_headers(token)
    delay = max(1, poll_initial)
    elapsed = 0
    while elapsed < max_wait:
        actual_delay = min(delay, max_wait - elapsed)
        time.sleep(actual_delay)
        elapsed += actual_delay
        data = meta_http.request_json(
            "GET",
            url,
            params={"fields": "status,picture,thumbnails{uri,is_preferred}"},
            headers=headers,
            timeout=60,
            max_attempts=max_attempts,
            action="polling video processing",
            secret_values=[token],
        )
        if data is None:
            delay = min(poll_max, delay + 5)
            continue
        status = data.get("status") or {}
        phase = (status.get("processing_phase") or {}).get("status", "unknown")
        video_status = status.get("video_status", "unknown")
        print(f"    {elapsed}s: phase={phase}, video_status={video_status}")
        if phase == "complete" and video_status == "ready":
            thumbnails = (data.get("thumbnails") or {}).get("data") or []
            preferred = next(
                (thumb for thumb in thumbnails if thumb.get("is_preferred")),
                None,
            )
            fallback = thumbnails[0] if thumbnails else {}
            return (
                (preferred or fallback).get("uri")
                or data.get("picture")
            )
        delay = min(poll_max, delay + 5)

    print("  WARNING: video processing timed out. Falling back to picture.")
    fallback = meta_http.request_json(
        "GET",
        url,
        params={"fields": "picture"},
        headers=headers,
        timeout=60,
        max_attempts=max_attempts,
        action="fetching video thumbnail",
        secret_values=[token],
    )
    return fallback.get("picture") if fallback else None
