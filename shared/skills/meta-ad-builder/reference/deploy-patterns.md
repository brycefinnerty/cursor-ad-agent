# Meta ad deployment patterns

The hard-won mechanics behind
`shared/skills/meta-ad-builder/scripts/deploy-ad.py` and the Meta helpers under
`shared/skills/meta-ad-builder/scripts/lib/` (`meta_api.py` facade over
`meta_http` / `meta_upload` / `meta_structure` / `meta_listing`; canonical Graph
transport in `scripts/lib/meta_graph.py`).
Read this when a deploy fails, when you need to change the creative spec, or when
you're explaining what the script does. The full API surface is in
[meta-api-cheatsheet.md](meta-api-cheatsheet.md) — this file is the *opinionated subset*
the skill actually relies on.

## The object model

```
Campaign  →  Ad Set  →  Ad  →  Creative
```

`deploy-ad.py` deploys at the **Ad** level: it uploads a creative asset, builds
a Creative object, and creates an Ad inside an existing ad set.
`create-campaign-structure.py` is the separate, explicit path for creating a
campaign and/or ad set. Structure creation is never a side effect of deployment.

## Safety invariant: creation is PAUSED

Campaigns, ad sets, and ads are created with `status=PAUSED`. No creation CLI
accepts an ACTIVE option. Nothing created by the skill spends until the user
reviews the complete hierarchy and runs the separate status tool.

`set-entity-status.py` is dry-run by default. Any mutation requires `--execute`.
ACTIVE additionally requires exact `--confirm ACTIVATE`; a missing, lowercase,
or otherwise different confirmation must fail before credentials or HTTP are
touched. A standalone ACTIVE execution with neither `--run-id` nor
`--gate-receipt-id` remains supported. An orchestrated ACTIVE execution requires
both fields and verifies that the supplied receipt is the latest approved G9
decision for that run, including its hashed scope and scoped artifacts, before
calling Meta.

Dry runs must make zero API calls and append no lineage. They may read local
files, calculate video upload mode, build payloads, and write results.

## Uploading the creative asset

| Asset | Endpoint | Returns | Notes |
|---|---|---|---|
| Image | `POST act_<id>/adimages` (base64 `bytes`) | `hash` | Used as `image_hash` in `link_data`. |
| Video ≤90 MiB | `POST act_<id>/advideos` (multipart `source`) | `id` | One simple upload request. |
| Video >90 MiB | `POST act_<id>/advideos` (`start` → `transfer` → `finish`) | `video_id` | Chunk offsets must advance; every phase has bounded retry. |

The 90 MiB boundary is deliberate headroom below the point where simple
multipart uploads become unreliable. A file exactly 90 MiB still uses simple
upload; only larger files use chunking.

**Video processing is asynchronous.** After upload you must poll
`GET /<video_id>?fields=status,thumbnails{uri,is_preferred}` until
`processing_phase.status == complete` and `video_status == ready`. Creating the
ad before then fails with subcode `1487713` ("Video failed to process"). The
preferred thumbnail URI becomes `video_data.image_url` — a video ad requires it.

## The creative object — multi-variant copy

The skill always builds a **multi-variant** creative so Meta can rotate copy.
Three pieces fit together:

1. **`object_story_spec`** — the page identity + the asset:
   - `page_id` (required), `instagram_user_id` (optional but recommended)
   - `link_data` for an image ad (`link`, `image_hash`, `call_to_action`)
   - `video_data` for a video ad (`video_id`, `image_url`, `call_to_action`)
2. **`asset_feed_spec`** — the copy pool Meta rotates:
   - `optimization_type: DEGREES_OF_FREEDOM`
   - `bodies`, `titles`, `descriptions` (each an array of `{"text": ...}`)
   - `call_to_action_types`
   - `link_urls` (image ads only)
3. **`degrees_of_freedom_spec`** — opts the ad into text liquidity + Advantage+:
   - `degrees_of_freedom_type: USER_ENROLLED`
   - `text_transformation_types: ["TEXT_LIQUIDITY"]`
   - `creative_features_spec` — the Advantage+ enhancement enrollment map

`TEXT_LIQUIDITY` lets Meta mix-and-match the supplied bodies/titles/descriptions
and place them where they perform best. Supplying 5 bodies / 5 titles /
3 descriptions is the proven shape — see [copy-guide.md](../prompting/copy-guide.md).

`creative_features_spec` is a fixed enrollment map (`OPT_IN` / `OPT_OUT` per
feature). It lives as a constant in `deploy-ad.py`; the video variant adds
`video_auto_crop`, `video_filtering`, `video_uncrop`. Treat it as a known-good
block — Meta adds features over time, so re-check the cheatsheet §8 if a deploy
warns about an unknown feature.

## Conversion tracking

Pass `--pixel-id` (or set `META_PIXEL_ID`) to attach a `tracking_specs` entry
for offsite-conversion attribution. Without a pixel the ad still deploys; it
just won't be optimized/attributed for conversions.

For a conversion-optimized ad set, `create-campaign-structure.py` requires a
pixel and sends:

```json
{
  "promoted_object": {
    "pixel_id": "<PIXEL_ID>",
    "custom_event_type": "PURCHASE"
  }
}
```

The conversion event is configurable. Non-conversion optimization goals omit
`promoted_object`.

## Campaign and ad-set structure

`create-campaign-structure.py` uses account minor units for budget values.

- **CBO:** the new campaign requires `daily_budget`, `pacing_type`, and
  `bid_strategy`. The ad set must omit all budget fields.
- **ABO:** the campaign omits budget. The ad set requires `daily_budget`,
  `pacing_type`, and `bid_strategy`.
- Campaign payloads always include `special_ad_categories`, even when empty.
- Targeting contains only explicit countries, age bounds, and optional gender.
  It does not infer interests, custom audiences, or lookalikes.
- Campaign and ad-set payloads always use `status=PAUSED`.

The structure results file records the exact credential-free payload and
created IDs. Account overrides route all account-scoped calls through the
selected `act_<id>`.

## Per-call account routing

Every account-scoped helper accepts `ad_account=`. IDs are normalized to the
required `act_` prefix. This override is passed independently by destination
listing, structure creation, asset upload, and ad creation; no account ID is
hardcoded.

## Bounded retries and safe errors

All shared helper requests use a bounded maximum (default 4 attempts, hard cap
6). Retryable conditions are HTTP 429/5xx, Graph transient errors, and known
rate/transient codes `1`, `2`, `4`, `17`, `32`, and `613`. `Retry-After` is
honored up to 60 seconds; otherwise exponential backoff is capped at 60 seconds.
Non-transient errors fail immediately.

Only an allowlist of Meta error fields is printed. Request data, query
parameters, pagination URLs, and access tokens are never logged. If Meta echoes
the configured token in an error message, it is replaced with `[REDACTED]`.
Destination-list and video-processing GETs authenticate with an
`Authorization: Bearer` header; their query parameters never contain the token.

Video processing uses a separate bounded elapsed-time poll. It requires both
`processing_phase.status=complete` and `video_status=ready`.

## Destination discovery

`list-meta-destinations.py` uses only GET helpers:

- `GET /me/adaccounts`
- `GET /act_<id>/campaigns`
- `GET /act_<id>/adsets`, or `GET /<campaign_id>/adsets`

Pagination follows cursors with a bounded page count. By default, campaigns and
ad sets are filtered to ACTIVE and PAUSED so archived structure does not obscure
the deployment target.

## Deployment results and lineage

`deployment_results.json` includes:

- run/account/ad-set identity and a fixed PAUSED status
- destination, CTA, Page/Instagram/pixel IDs
- copy source and variant counts
- per-creative source path, payload, upload mode/asset ID, result, and ad ID
- optional concept/source/Arcads asset/hypothesis provenance
- lineage state and appended event IDs

When a real deploy includes `--run-id`, one `ad.deployed` event is appended per
created ad through the repository's `scripts/lib/ad_agent_lineage.py`. Each
event includes the ad ID/name, account, ad set, creative path/type, destination,
provenance, and deployment-results path. Failed ads do not get events. Dry runs
never load or append the lineage ledger.

`set-entity-status.py` appends one `ad.activated` event when an orchestrated
ACTIVE mutation succeeds. The event records the entity change, verified G9
receipt and scope path, and `hierarchy_reviewed: true`. PAUSED or ARCHIVED
mutations never append activation lineage. Dry runs and standalone activations
skip the ledger. If Meta succeeds but the append fails, the command returns
non-zero and requires reconciliation before retry; it never retries or rolls
back the activation automatically.

## Common failure modes

| Symptom | Cause / fix |
|---|---|
| `Video failed to process` (1487713) | Ad created before video finished processing — always poll first. |
| `code 2`, transient | Meta load — retry/backoff handles it; if it persists, wait and rerun. |
| Empty response body | Treat as transient; retry. |
| `Creative should not include standard enhancements` (3858504) | `standard_enhancements` is deprecated — use `creative_features_spec` (the skill already does). |
| Image ad has no destination | `link_urls` missing from `asset_feed_spec` — the skill adds it for images. |
| Large video fails with HTTP 413 | Confirm H.264 encoding; files above 90 MiB already use chunked upload. |
| Chunk transfer repeats an offset | Abort; the helper refuses a non-advancing loop. Rerun from the start after the Meta error clears. |
| ACTIVE command does nothing | Preview is the default. Real activation requires `--execute --confirm ACTIVATE`. |
| API version errors | Bump `META_API_VERSION` (default `v23.0`); the old Ad Builder Agent used `v21.0`. |
