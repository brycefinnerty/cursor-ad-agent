# Arcads API logs

This directory documents the agent's **local operational JSONL log** for Arcads
API generation calls. The log improves workspace-specific credit-cost estimates
over time, but it can contain asset IDs, product/project IDs, temporary URLs,
and usage data.

`arcads-api.jsonl` is intentionally ignored by Git and remains on the
operator's machine. It is not part of the public repository snapshot.

## Files

- **`arcads-api.jsonl`** — one JSON object per generation record. Generation
  workflows create it locally as needed and record request metadata plus the
  final status/credits available after polling.

## Entry schema

The following is a placeholder-only shape, not an operational record:

```json
{
  "timestamp": "YYYY-MM-DDTHH:MM:SS.sssZ",
  "endpoint": "POST /v2/videos/generate",
  "model": "<model-name>",
  "assetId": "<asset-id>",
  "productId": "<product-id>",
  "projectId": "<project-id>",
  "request": {
    "duration": 0,
    "resolution": "<resolution>",
    "aspectRatio": "<aspect-ratio>",
    "audioEnabled": false,
    "referenceImagesCount": 0,
    "referenceVideosCount": 0,
    "referenceAudiosCount": 0,
    "promptWordCount": 0
  },
  "response": {
    "status": "<generated-or-failed>",
    "creditsCharged": null,
    "generationTimeSec": null,
    "videoUrl": "<temporary-video-url-or-null>",
    "thumbnailUrl": "<temporary-thumbnail-url-or-null>",
    "error": null
  },
  "session": {
    "folderName": "Arcads API - YYYY-MM-DD"
  }
}
```

## How the agent uses this file

- **Before any new generation:** grep the log for entries with the same `model` + similar config and use the **actual recorded `creditsCharged`** to compute the estimate — not a hardcoded table.
- **After each generation:** append the request metadata and the final polled response (including `creditsCharged` and elapsed time).
- **When pricing rules emerge:** derive per-second or per-unit rates from recorded data and document them in `MASTER_CONTEXT.md`.

Operational JSONL logs are **gitignored and local-only**. Do not force-add
them. Never log API keys, Authorization headers, cookies, access tokens, or
full prompt text; store only the minimum metadata needed for local estimation.
