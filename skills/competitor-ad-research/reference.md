# Competitor ad research reference

## Scope

The workflow uses Meta Graph `/{version}/ads_archive` for metadata/copy, then optionally opens each returned `ad_snapshot_url` in Chrome to find CDN media. It does not publish ads, call Arcads, generate creative, infer performance, or automatically describe visual motifs.

“Full copy” means every string Meta returns in each copy array is preserved without truncation. It does not imply that Meta exposes every Dynamic Creative combination or every field for every country/ad category.

## Configuration and dependencies

Base pull:

- Python 3.9+
- `requests`
- `python-dotenv`
- Repo-root `.env`: `META_ACCESS_TOKEN`
- Optional `META_GRAPH_API_VERSION` (default `v23.0`)

Creative extraction only:

- Selenium
- Chrome/Chromium
- Optional `webdriver-manager`

The token has no CLI flag by design. HTTP requests use an Authorization header rather than putting the token in the request URL. Snapshot URLs are scrubbed before JSON persistence; the extractor adds the environment token back in memory when needed.

## Requested fields

Identity and timing:

- `id`
- `page_id`
- `page_name`
- `ad_creation_time`
- `ad_delivery_start_time`
- `ad_delivery_stop_time`

Full returned copy arrays:

- `ad_creative_bodies`
- `ad_creative_link_titles`
- `ad_creative_link_descriptions`
- `ad_creative_link_captions`

Creative/context:

- `ad_snapshot_url` (credential-like query parameters removed before writing)
- `publisher_platforms`
- `languages`
- `eu_total_reach`
- `estimated_audience_size`
- `target_ages`
- `target_gender`
- `target_locations`

Meta may omit fields that do not apply, are unavailable for the reached country, or are restricted for the ad/category. Missing data remains empty/null; scripts do not manufacture replacements.

## Page-resolution confidence policy

Accepted automatically:

| Input/result | Method | Confidence |
|---|---|---|
| `123456789` | Explicit numeric Page ID | Explicit |
| `Brand=123456789` | User-supplied label-to-ID mapping | Explicit |
| Facebook URL containing a numeric Page ID | Parsed numeric ID | Explicit |
| Handle resolved by `GET /{handle}?fields=id,name` | Direct Graph handle lookup | High |
| Exactly one Page ID with an exact normalized page-name match in an Ad Library candidate sample | Exact archive name | High |

Normalization changes case/punctuation/spacing only; it does not use substring, prefix, edit-distance, semantic, ad-count, or “closest” matching.

Refused:

- Similar/contains/starts-with names
- A prolific page that merely ranks first in search results
- Multiple Page IDs sharing the exact normalized name
- Non-Facebook URLs
- Facebook group/event/watch/Ad Library URLs
- Any candidate requiring an agent judgment call

Unresolved records retain up to ten candidate pages and sampled-ad counts as investigation evidence. Supply a numeric ID to continue confidently.

## Pagination and deduplication

The pull:

1. Fetches `ads_archive` pages with a maximum API page size of 100.
2. Follows the `paging.cursors.after` cursor rather than Meta’s token-bearing `paging.next` URL.
3. Stops at `--max-ads-per-page`, or exhausts pagination when the value is `0`.
4. Globally deduplicates strictly by Ad Library ID.
5. Merges copy/creative arrays when the same ID appeared through overlapping page inputs.

Records without an Ad Library ID are excluded and counted.

## Canonical `ads.json`

Top-level shape:

```json
{
  "schema_version": 1,
  "generated_at": "2026-07-12T12:00:00+00:00",
  "source": {},
  "page_resolution": [],
  "dedupe": {},
  "ads": []
}
```

Normalized ad shape:

```json
{
  "ad_library_id": "1234567890",
  "ad_library_url": "https://www.facebook.com/ads/library/?id=1234567890",
  "page_id": "111111111",
  "page_name": "Example Page",
  "ad_creation_time": "2026-01-01",
  "ad_delivery_start_time": "2026-01-02",
  "ad_delivery_stop_time": null,
  "active_status": "active_or_not_stopped",
  "ad_snapshot_url": "https://www.facebook.com/ads/archive/render_ad/?id=1234567890",
  "ad_creative_bodies": ["Complete body variant one", "Complete body variant two"],
  "ad_creative_link_titles": ["Complete headline"],
  "ad_creative_link_descriptions": ["Complete description"],
  "ad_creative_link_captions": ["example.com"],
  "copy": {
    "bodies": ["Complete body variant one", "Complete body variant two"],
    "headlines": ["Complete headline"],
    "descriptions": ["Complete description"],
    "captions": ["example.com"]
  },
  "publisher_platforms": ["facebook", "instagram"],
  "languages": ["en"],
  "matched_page_inputs": ["Example Page=111111111"]
}
```

The nested `copy` object is a convenience alias. The four canonical Meta field names are also retained for interoperability.

## Creative extraction contract

`extract_creatives.py` accepts the canonical wrapper or a legacy top-level list, deduplicates by Ad Library ID, and writes `ads_with_creatives.json`.

Creative shape:

```json
{
  "url": "https://video.example.fbcdn.net/...",
  "media_type": "video",
  "width": 1080,
  "height": 1920,
  "source": "snapshot_dom_video",
  "local_path": "outputs/competitor-research/example/creatives/page/123/001-video.mp4",
  "download_status": "ok"
}
```

Extraction behavior:

- Reuses one Chrome driver per worker.
- Waits for qualifying DOM media instead of a fixed long sleep.
- Accepts Facebook/Instagram CDN image/video URLs.
- Rejects known-small DOM images below 200×200.
- Reads performance logs for direct video responses when the DOM uses `blob:` URLs.
- Downloads only with `--download`.
- Enforces a per-file byte limit.
- Keeps failures per ad instead of discarding metadata/copy.

Snapshot DOM extraction is best-effort. Meta can change markup, CDN URLs expire, and carousel snapshots can expose multiple assets. A local file must still be visually reviewed before annotation or cloning.

## Objective leverage score

This is an **adaptation-readiness ordering**, not a media-performance model.

| Component | Points | Calculation |
|---|---:|---|
| Commercial Ad Library longevity proxy | 45 | Linear from 0–365 observed days, capped at 365 |
| Active/not-stopped | 15 | 15 when no stop date was returned; otherwise 0 |
| Publisher-platform breadth | 15 | 3.75 per unique platform, capped at 4 |
| Copy completeness | 15 | 3.75 for each non-empty body/headline/description/caption array |
| Creative readiness | 10 | 10 local file; 5 remote URL only; 2 snapshot only; 0 none |

For stopped ads, longevity is start→stop. For ads without a stop date, it is start→`--as-of`. Invalid/missing dates score zero longevity points.

Why longevity is only a proxy:

- Commercial Ad Library data does not establish conversion volume, ROAS, profitability, or causal creative quality.
- “Not stopped” can mean active, unavailable stop data, or simply no returned stop date.
- Long duration can reflect evergreen low-spend delivery, duplication, or operational inertia.
- Platform breadth and copy completeness measure reuse context, not outcomes.

The brief repeats this limitation and labels the metric “commercial-library longevity proxy.”

## Ranking outputs

`ranked_ads.json` contains:

- Original source metadata
- Deduplicated ads
- `ranking.rank`
- `ranking.objective_leverage_score`
- Exact score components/signals
- The longevity disclaimer
- Validated annotations when supplied

`BRIEF.md` contains:

- Coverage and interpretation guardrails
- Full objective ranking
- Score formula
- Top-N detail with all returned copy variants
- Evidence-gated annotations
- Existing repo-local creative links
- Exact handoff to `image-ad-clone` for images or Arcads `clone-ad` for videos

Remote URLs never become clone handoffs.

## Exit behavior

- `0`: command completed, even if one or more page inputs remained unresolved; inspect `page_resolution`.
- `2`: invalid contract/configuration, missing dependency/token/input, unsafe overwrite, or API failure that prevents the requested operation.

The pull can preserve successful pages while recording another page’s fetch failure. It prints counts and IDs/names, never tokens or token-bearing snapshot URLs.
