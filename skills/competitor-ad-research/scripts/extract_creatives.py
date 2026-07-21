#!/usr/bin/env python3
"""Optionally extract and download creative media from Meta ad snapshots."""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

try:
    import requests
except ImportError:
    requests = None  # type: ignore[assignment]

try:
    from dotenv import load_dotenv
except ImportError:
    load_dotenv = None  # type: ignore[assignment]

try:
    from selenium import webdriver
    from selenium.common.exceptions import TimeoutException
    from selenium.webdriver.chrome.options import Options
    from selenium.webdriver.chrome.service import Service
    from selenium.webdriver.support.ui import WebDriverWait

    SELENIUM_IMPORT_ERROR = ""
except ImportError as selenium_error:
    webdriver = None  # type: ignore[assignment]
    TimeoutException = Exception  # type: ignore[assignment,misc]
    Options = None  # type: ignore[assignment]
    Service = None  # type: ignore[assignment]
    WebDriverWait = None  # type: ignore[assignment]
    SELENIUM_IMPORT_ERROR = str(selenium_error)

try:
    from webdriver_manager.chrome import ChromeDriverManager

    WEBDRIVER_MANAGER_IMPORT_ERROR = ""
except ImportError as manager_error:
    ChromeDriverManager = None  # type: ignore[assignment]
    WEBDRIVER_MANAGER_IMPORT_ERROR = str(manager_error)

from _common import (
    ContractError,
    REPO_ROOT,
    ad_library_id,
    display_path,
    read_json,
    redact_secrets,
    run_directory,
    slugify,
    stable_unique,
    strip_sensitive_query,
    unpack_dataset,
    utc_now_iso,
    write_json,
)


ALLOWED_CDN_SUFFIXES = ("fbcdn.net", "cdninstagram.com")
MEDIA_SUFFIXES = {
    "image": {".jpg", ".jpeg", ".png", ".webp", ".gif"},
    "video": {".mp4", ".mov", ".webm", ".m4v"},
}
CONTENT_TYPE_EXTENSIONS = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "video/mp4": ".mp4",
    "video/quicktime": ".mov",
    "video/webm": ".webm",
}

DOM_MEDIA_JS = r"""
return (function () {
  const rows = [];
  for (const img of document.querySelectorAll("img")) {
    const src = img.currentSrc || img.src || "";
    if (src) {
      rows.push({
        url: src,
        media_type: "image",
        width: Number(img.naturalWidth || 0),
        height: Number(img.naturalHeight || 0),
        source: "snapshot_dom_img"
      });
    }
  }
  for (const video of document.querySelectorAll("video")) {
    const src = video.currentSrc || video.src || "";
    if (src) {
      rows.push({
        url: src,
        media_type: "video",
        width: Number(video.videoWidth || 0),
        height: Number(video.videoHeight || 0),
        source: "snapshot_dom_video"
      });
    }
    for (const child of video.querySelectorAll("source")) {
      const childSrc = child.src || "";
      if (childSrc) {
        rows.push({
          url: childSrc,
          media_type: "video",
          width: Number(video.videoWidth || 0),
          height: Number(video.videoHeight || 0),
          source: "snapshot_dom_source"
        });
      }
    }
    const poster = video.poster || "";
    if (poster) {
      rows.push({
        url: poster,
        media_type: "image",
        width: Number(video.videoWidth || 0),
        height: Number(video.videoHeight || 0),
        source: "snapshot_dom_poster"
      });
    }
  }
  return rows;
})();
"""


def build_parser() -> argparse.ArgumentParser:
    """Build the public CLI contract."""
    parser = argparse.ArgumentParser(
        description=(
            "Use optional headless Chrome to extract creative URLs from ads.json; "
            "download local files only when --download is supplied."
        ),
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--run", required=True, help="Existing competitor-research run name.")
    parser.add_argument(
        "--input",
        type=Path,
        help="Input JSON; defaults to outputs/competitor-research/<run>/ads.json.",
    )
    parser.add_argument("--download", action="store_true", help="Download extracted media locally.")
    parser.add_argument("--workers", type=int, default=2, help="Parallel reusable Chrome drivers.")
    parser.add_argument(
        "--max-ads",
        type=int,
        default=0,
        help="Maximum ads to inspect; 0 processes every ad.",
    )
    parser.add_argument("--timeout", type=float, default=8.0, help="DOM creative wait in seconds.")
    parser.add_argument(
        "--driver",
        choices=("selenium-manager", "webdriver-manager"),
        default="selenium-manager",
        help="ChromeDriver resolver. Both are optional creative-only dependencies.",
    )
    parser.add_argument("--browser-binary", help="Optional Chrome/Chromium binary path.")
    parser.add_argument("--no-headless", action="store_true", help="Show Chrome windows.")
    parser.add_argument(
        "--max-download-mb",
        type=int,
        default=150,
        help="Per-file download safety limit.",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Replace ads_with_creatives.json and existing creative files.",
    )
    return parser


def _is_allowed_media_url(url: str) -> bool:
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    if parts.scheme not in {"http", "https"}:
        return False
    host = (parts.hostname or "").casefold()
    return any(host == suffix or host.endswith("." + suffix) for suffix in ALLOWED_CDN_SUFFIXES)


def filter_media_candidates(candidates: Sequence[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    """Filter obvious UI assets and deduplicate exact creative URLs."""
    output: List[Dict[str, Any]] = []
    seen = set()
    for candidate in candidates:
        url = str(candidate.get("url") or "")
        media_type = str(candidate.get("media_type") or "").casefold()
        if media_type not in {"image", "video"} or not _is_allowed_media_url(url):
            continue
        try:
            width = int(candidate.get("width") or 0)
            height = int(candidate.get("height") or 0)
        except (TypeError, ValueError):
            width, height = 0, 0
        if media_type == "image" and width and height and (width < 200 or height < 200):
            continue
        key = (media_type, url)
        if key in seen:
            continue
        seen.add(key)
        output.append(
            {
                "url": url,
                "media_type": media_type,
                "width": width or None,
                "height": height or None,
                "source": str(candidate.get("source") or "snapshot_dom"),
            }
        )
    return output


def _network_video_candidates(driver: Any) -> List[Dict[str, Any]]:
    """Collect direct video responses when the DOM exposes only blob URLs."""
    candidates: List[Dict[str, Any]] = []
    try:
        entries = driver.get_log("performance")
    except Exception:
        return candidates
    for entry in entries:
        try:
            message = json.loads(entry["message"])["message"]
            if message.get("method") != "Network.responseReceived":
                continue
            response = message.get("params", {}).get("response", {})
            mime_type = str(response.get("mimeType") or "").casefold()
            url = str(response.get("url") or "")
            if mime_type.startswith("video/") and _is_allowed_media_url(url):
                candidates.append(
                    {
                        "url": url,
                        "media_type": "video",
                        "width": None,
                        "height": None,
                        "source": "snapshot_network_video",
                    }
                )
        except (KeyError, TypeError, ValueError, json.JSONDecodeError):
            continue
    return candidates


def _create_driver(
    headless: bool,
    browser_binary: Optional[str],
    driver_path: Optional[str],
) -> Any:
    if webdriver is None or Options is None:
        raise ContractError(
            "Selenium is not installed. Install requirements-creatives.txt. "
            "Import error: {}".format(SELENIUM_IMPORT_ERROR or "unknown")
        )
    options = Options()
    if headless:
        options.add_argument("--headless=new")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--disable-gpu")
    options.add_argument("--window-size=1280,1000")
    options.add_argument("--blink-settings=imagesEnabled=true")
    options.add_argument(
        "--user-agent=Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    )
    options.set_capability("goog:loggingPrefs", {"performance": "ALL"})
    if browser_binary:
        options.binary_location = browser_binary
    if driver_path:
        return webdriver.Chrome(service=Service(driver_path), options=options)
    return webdriver.Chrome(options=options)


def _extract_one(
    driver: Any,
    snapshot_url: str,
    timeout: float,
    secrets: Sequence[str],
) -> Dict[str, Any]:
    try:
        driver.get(snapshot_url)
    except Exception as exc:
        return {
            "creatives": [],
            "error": "snapshot load failed: {}".format(redact_secrets(str(exc), secrets)),
        }

    try:
        WebDriverWait(driver, timeout, poll_frequency=0.2).until(
            lambda current: bool(filter_media_candidates(current.execute_script(DOM_MEDIA_JS)))
        )
    except TimeoutException:
        pass
    except Exception as exc:
        return {
            "creatives": [],
            "error": "snapshot wait failed: {}".format(redact_secrets(str(exc), secrets)),
        }

    try:
        dom_candidates = driver.execute_script(DOM_MEDIA_JS) or []
        candidates = filter_media_candidates(dom_candidates)
        candidates = filter_media_candidates(candidates + _network_video_candidates(driver))
        return {
            "creatives": candidates,
            "error": None if candidates else "no qualifying creative media found",
        }
    except Exception as exc:
        return {
            "creatives": [],
            "error": "snapshot parse failed: {}".format(redact_secrets(str(exc), secrets)),
        }


def _worker(
    worker_id: int,
    tasks: Sequence[Tuple[str, str]],
    headless: bool,
    browser_binary: Optional[str],
    driver_path: Optional[str],
    timeout: float,
    secrets: Sequence[str],
) -> Dict[str, Dict[str, Any]]:
    results: Dict[str, Dict[str, Any]] = {}
    try:
        driver = _create_driver(headless, browser_binary, driver_path)
        driver.set_page_load_timeout(max(20, int(timeout) + 5))
    except Exception as exc:
        safe_error = "browser startup failed: {}".format(redact_secrets(str(exc), secrets))
        return {
            ad_id: {"creatives": [], "error": safe_error}
            for ad_id, _snapshot_url in tasks
        }
    try:
        for index, (ad_id, snapshot_url) in enumerate(tasks, 1):
            if index == 1 or index == len(tasks) or index % 10 == 0:
                print(
                    "  worker {}: {}/{} (ad {})".format(
                        worker_id, index, len(tasks), ad_id
                    ),
                    flush=True,
                )
            results[ad_id] = _extract_one(driver, snapshot_url, timeout, secrets)
    finally:
        try:
            driver.quit()
        except Exception:
            pass
    return results


def _runtime_snapshot_url(url: str, token: str) -> Tuple[str, List[str]]:
    """Add auth in memory only; callers persist the scrubbed URL."""
    try:
        parts = urlsplit(url)
        query = parse_qsl(parts.query, keep_blank_values=True)
    except ValueError:
        return url, [token] if token else []
    existing_tokens = [
        value for key, value in query if key.casefold() == "access_token" and value
    ]
    if not existing_tokens and token:
        query.append(("access_token", token))
    runtime_url = urlunsplit(
        (parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment)
    )
    return runtime_url, stable_unique(existing_tokens + ([token] if token else []))


def _load_optional_token() -> str:
    if load_dotenv is not None:
        load_dotenv(dotenv_path=REPO_ROOT / ".env", override=False)
    return os.getenv("META_ACCESS_TOKEN", "").strip()


def _merge_creatives(
    existing: Any, extracted: Sequence[Mapping[str, Any]]
) -> List[Dict[str, Any]]:
    merged: List[Dict[str, Any]] = []
    seen = set()
    for creative in list(existing) if isinstance(existing, list) else []:
        if not isinstance(creative, Mapping):
            continue
        key = (creative.get("media_type") or creative.get("type"), creative.get("url"))
        if key in seen:
            continue
        seen.add(key)
        merged.append(dict(creative))
    for creative in extracted:
        key = (creative.get("media_type"), creative.get("url"))
        if key in seen:
            continue
        seen.add(key)
        merged.append(dict(creative))
    return merged


def _extension_for(url: str, content_type: str, media_type: str) -> str:
    mime = content_type.split(";", 1)[0].strip().casefold()
    if mime in CONTENT_TYPE_EXTENSIONS:
        return CONTENT_TYPE_EXTENSIONS[mime]
    suffix = Path(urlsplit(url).path).suffix.casefold()
    if suffix in MEDIA_SUFFIXES[media_type]:
        return ".jpg" if suffix == ".jpeg" else suffix
    return ".jpg" if media_type == "image" else ".mp4"


def _download_creative(
    creative: Mapping[str, Any],
    destination_stem: Path,
    max_bytes: int,
    overwrite: bool,
) -> Tuple[Optional[Path], Optional[str]]:
    if requests is None:
        return None, "requests is missing; install requirements.txt"
    url = str(creative.get("url") or "")
    media_type = str(creative.get("media_type") or "")
    if media_type not in MEDIA_SUFFIXES or not _is_allowed_media_url(url):
        return None, "unsupported media URL"
    try:
        response = requests.get(
            url,
            stream=True,
            timeout=(15, 60),
            headers={"User-Agent": "competitor-ad-research/1.0"},
        )
    except Exception as exc:
        return None, "download request failed ({})".format(type(exc).__name__)
    if response.status_code != 200:
        response.close()
        return None, "download returned HTTP {}".format(response.status_code)

    content_type = str(response.headers.get("Content-Type") or "")
    normalized_type = content_type.split(";", 1)[0].strip().casefold()
    if normalized_type and normalized_type != "application/octet-stream":
        if media_type == "image" and not normalized_type.startswith("image/"):
            response.close()
            return None, "expected image but received {}".format(normalized_type)
        if media_type == "video" and not normalized_type.startswith("video/"):
            response.close()
            return None, "expected video but received {}".format(normalized_type)

    extension = _extension_for(url, content_type, media_type)
    destination = destination_stem.with_suffix(extension)
    if destination.exists() and not overwrite:
        response.close()
        return destination, None
    destination.parent.mkdir(parents=True, exist_ok=True)
    partial = destination.with_suffix(destination.suffix + ".part")
    total = 0
    try:
        with partial.open("wb") as handle:
            for chunk in response.iter_content(chunk_size=1024 * 256):
                if not chunk:
                    continue
                total += len(chunk)
                if total > max_bytes:
                    raise ContractError("download exceeded the configured file-size limit")
                handle.write(chunk)
        if total < 128:
            raise ContractError("downloaded file was unexpectedly small")
        partial.replace(destination)
        return destination, None
    except (OSError, ContractError) as exc:
        if partial.exists():
            partial.unlink()
        return None, str(exc)
    finally:
        response.close()


def _resolve_driver_path(driver_mode: str) -> Optional[str]:
    if driver_mode == "selenium-manager":
        return None
    if ChromeDriverManager is None:
        raise ContractError(
            "webdriver-manager is not installed. Install requirements-creatives.txt. "
            "Import error: {}".format(WEBDRIVER_MANAGER_IMPORT_ERROR or "unknown")
        )
    try:
        return str(ChromeDriverManager().install())
    except Exception as exc:
        raise ContractError(
            "webdriver-manager could not resolve ChromeDriver: {}".format(
                redact_secrets(str(exc))
            )
        ) from None


def run(args: argparse.Namespace) -> Tuple[Path, Dict[str, Any]]:
    """Execute extraction/download and return the canonical output."""
    if args.workers < 1:
        raise ContractError("--workers must be at least 1.")
    if args.max_ads < 0:
        raise ContractError("--max-ads cannot be negative.")
    if args.timeout <= 0:
        raise ContractError("--timeout must be greater than zero.")
    if args.max_download_mb < 1:
        raise ContractError("--max-download-mb must be at least 1.")
    if webdriver is None:
        raise ContractError(
            "Selenium is not installed. Install requirements-creatives.txt. "
            "Import error: {}".format(SELENIUM_IMPORT_ERROR or "unknown")
        )

    run_dir = run_directory(args.run, create=False)
    if not run_dir.is_dir():
        raise ContractError("Run directory does not exist: {}.".format(display_path(run_dir)))
    input_path = args.input or (run_dir / "ads.json")
    output_path = run_dir / "ads_with_creatives.json"
    if output_path.exists() and not args.overwrite:
        raise ContractError(
            "{} already exists; pass --overwrite to replace it.".format(
                display_path(output_path)
            )
        )
    metadata, ads = unpack_dataset(read_json(input_path))

    token = _load_optional_token()
    all_secrets: List[str] = [token] if token else []
    selected_ads = ads[: args.max_ads] if args.max_ads else ads
    original_snapshots = {
        ad_library_id(ad): str(ad.get("ad_snapshot_url") or "")
        for ad in selected_ads
    }
    for ad in ads:
        ad["ad_snapshot_url"] = strip_sensitive_query(
            str(ad.get("ad_snapshot_url") or "")
        )
    tasks: List[Tuple[str, str]] = []
    for ad in selected_ads:
        identifier = ad_library_id(ad)
        snapshot_url = original_snapshots.get(identifier, "")
        if not snapshot_url:
            ad["creative_extraction"] = {
                "status": "skipped",
                "error": "ad has no snapshot URL",
            }
            continue
        runtime_url, url_secrets = _runtime_snapshot_url(snapshot_url, token)
        all_secrets.extend(url_secrets)
        tasks.append((identifier, runtime_url))

    driver_path = _resolve_driver_path(args.driver)
    chunks: List[List[Tuple[str, str]]] = [
        [] for _ in range(min(args.workers, len(tasks) or 1))
    ]
    for index, task in enumerate(tasks):
        chunks[index % len(chunks)].append(task)
    chunks = [chunk for chunk in chunks if chunk]

    results: Dict[str, Dict[str, Any]] = {}
    if chunks:
        print(
            "Extracting creatives from {} snapshots with {} browser worker(s).".format(
                len(tasks), len(chunks)
            ),
            flush=True,
        )
        with ThreadPoolExecutor(max_workers=len(chunks)) as pool:
            futures = {
                pool.submit(
                    _worker,
                    index + 1,
                    chunk,
                    not args.no_headless,
                    args.browser_binary,
                    driver_path,
                    args.timeout,
                    stable_unique(all_secrets),
                ): index
                for index, chunk in enumerate(chunks)
            }
            for future in as_completed(futures):
                results.update(future.result())

    max_bytes = args.max_download_mb * 1024 * 1024
    downloaded_count = 0
    for ad in selected_ads:
        identifier = ad_library_id(ad)
        result = results.get(identifier)
        if result is None:
            continue
        creatives = _merge_creatives(ad.get("creatives"), result["creatives"])
        ad["creatives"] = creatives
        ad["creative_extraction"] = {
            "status": "ok" if creatives else "no_media",
            "error": result.get("error"),
            "creative_url_count": len(creatives),
        }
        if not args.download:
            continue

        page_slug = slugify(str(ad.get("page_name") or ""), fallback="page")
        ad_slug = slugify(identifier, fallback="ad")
        for creative_index, creative in enumerate(creatives, 1):
            destination_stem = (
                run_dir
                / "creatives"
                / page_slug
                / ad_slug
                / "{:03d}-{}".format(creative_index, creative["media_type"])
            )
            destination, error = _download_creative(
                creative,
                destination_stem,
                max_bytes=max_bytes,
                overwrite=args.overwrite,
            )
            if destination:
                creative["local_path"] = destination.relative_to(REPO_ROOT).as_posix()
                creative["download_status"] = "ok"
                creative.pop("download_error", None)
                downloaded_count += 1
            else:
                creative["download_status"] = "failed"
                creative["download_error"] = error

    metadata.update(
        {
            "schema_version": 1,
            "creative_extraction": {
                "generated_at": utc_now_iso(),
                "input": display_path(input_path),
                "ads_selected": len(selected_ads),
                "snapshot_tasks": len(tasks),
                "download_enabled": bool(args.download),
                "downloaded_files": downloaded_count,
                "method": "selenium_snapshot_dom",
                "credentials_persisted": False,
            },
        }
    )
    payload = dict(metadata)
    payload["ads"] = ads
    write_json(output_path, payload)
    return output_path, payload


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        output_path, payload = run(args)
    except ContractError as exc:
        parser.exit(2, "error: {}\n".format(redact_secrets(str(exc))))
    downloaded = payload.get("creative_extraction", {}).get("downloaded_files", 0)
    print(
        "Wrote creative metadata to {} ({} local files).".format(
            display_path(output_path), downloaded
        ),
        flush=True,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
