# Concept and test-plan contract

Use this contract before Arcads generation or Meta deployment. It separates
exploration from learning and prevents post-hoc claims about why an ad changed.

## Intent

Choose one:

- `learn`: compare cells that differ in exactly one declared variable.
- `explore`: compare materially different concepts to search for promising
  directions. Multiple variables may differ, but no causal conclusion is valid.

Do not call an exploratory matrix an A/B test. Do not convert a result into a
causal claim after seeing performance.

## Matrix schema

```json
{
  "schema_version": 1,
  "run_id": "20260712-202500-product-test",
  "matrix_id": "opening-visual-001",
  "test_intent": "learn",
  "business_question": "Does the opening visual change qualified response?",
  "hypothesis": "Changing only the opening visual may change qualified response.",
  "unit_of_comparison": "meta_ad",
  "source_ids": ["meta-ad-1234567890"],
  "variable_under_test": {
    "name": "opening_visual",
    "control_value": "product on bedside table",
    "variant_values": ["product held beside alarm clock"]
  },
  "held_constant": {
    "offer": "same approved offer",
    "audience": "same ad set",
    "budget": "same allocation rule",
    "optimization": "same conversion event",
    "placements": "same placement configuration",
    "destination_url": "https://example.com/offer",
    "cta": "LEARN_MORE",
    "format": "image",
    "aspect_ratio": "1:1",
    "copy_pool_id": "copy-pool-001",
    "visual_style": "same approved visual system"
  },
  "cells": [
    {
      "concept_id": "opening-visual-control",
      "role": "control",
      "variable_value": "product on bedside table",
      "asset_route": "image-ad-clone",
      "planned_asset_count": 1
    },
    {
      "concept_id": "opening-visual-variant-a",
      "role": "variant",
      "variable_value": "product held beside alarm clock",
      "asset_route": "image-ad-clone",
      "planned_asset_count": 1
    }
  ],
  "known_contamination": [],
  "approval_gate_receipt_id": "g2-001"
}
```

All example values are illustrative. A real matrix uses the human's product,
account structure, economics, and verified facts.

Required top-level fields:

- `run_id`, `matrix_id`, `test_intent`, `business_question`, `hypothesis`;
- `unit_of_comparison`, `source_ids`, `held_constant`, and at least one cell;
- for `learn`, `variable_under_test` and at least two cells;
- for `explore`, a `differences` list on each cell instead of pretending one
  variable is isolated;
- one unique `concept_id`, route, and approved count per cell.

## One-variable audit

For `learn`, compare every cell against the control before G2:

1. Exactly one field maps to `variable_under_test`.
2. Keep offer, audience/ad set, budget allocation, bid strategy, optimization
   event, schedule, attribution setting, placements, destination, CTA, and
   identity constant.
3. For a creative test, keep the entire copy pool constant.
4. For a copy test, keep the exact creative file constant.
5. For a hook test inside a video, keep duration, speaker, setting, body,
   proof, CTA, edit, music, aspect ratio, and delivery settings constant.
6. Use the same measurement window and approved thresholds for all cells.
7. List unavoidable differences in `known_contamination`; if one is material,
   change `test_intent` to `explore`.

Changing a source ad, model, prompt style, format, aspect ratio, copy, audience,
and offer at once is exploration, even if the files are named control/variant.

## Meta liquidity and attribution

`meta-ad-builder` uses `TEXT_LIQUIDITY`, so Meta may mix bodies, titles, and
descriptions per impression.

- Creative test: every ad receives the identical approved copy-pool file.
- Copy-pool test: the pool is the single variable; each pool can contain
  multiple lines, but results cannot be attributed to one line.
- Individual-line test: use a separately approved deployment design that makes
  each line its own cell. Do not infer line-level results from a liquidity pool.
- Advantage+ creative transformations can introduce additional differences.
  Record them in `known_contamination`; do not claim the original asset alone
  caused the result.

One concept cell per deploy command preserves correct `concept_id`, source, and
Arcads asset provenance in each `ad.deployed` event.

## Research evidence

Research may explain why a structure is worth adapting, but it cannot supply
performance facts unless measured first-party results are present and cited.

Allowed:

- "This source ran for 180 observed days in the commercial Ad Library."
- "The selected source provides a local clone-ready image."
- "The account performance report measured the cited metric in the stated
  window."

Not allowed:

- "This is a winning ad" based on Ad Library longevity.
- "The competitor spent heavily" without spend data.
- "This hook converts" without measured, attributable evidence.

Always label longevity an adaptation-readiness proxy, never performance.

## Generation-plan schema

Each matrix cell receives a generation plan before G3/G4:

```json
{
  "schema_version": 1,
  "run_id": "20260712-202500-product-test",
  "concept_id": "opening-visual-control",
  "route": "image-ad-clone",
  "provider": "arcads",
  "model": "gpt-image-2",
  "mode": "image",
  "prompt_path": "outputs/ad-agent/orchestrator/example/prompts/control.txt",
  "reference_paths": [
    "outputs/competitor-research/example/creatives/page/ad/001-image.jpg"
  ],
  "settings": {
    "aspect_ratio": "1:1",
    "duration_seconds": null,
    "resolution": null,
    "audio_enabled": false
  },
  "dialogue": {
    "required": false,
    "lines": [],
    "word_count": 0,
    "target_duration_seconds": null,
    "gate_receipt_id": "g3-001"
  },
  "generation_count": 1,
  "estimated_credits": {
    "estimate_only": true,
    "per_call": 32,
    "total": 32,
    "source": "MASTER_CONTEXT.md rate table",
    "variable_factors": ["reference image count"]
  },
  "estimated_credit_gate_receipt_id": "g4-001"
}
```

For dialogue video, `lines` contains numbered beat/line objects, the word count
is real, and G3 is `approved`. For a silent asset, G3 is `not_applicable` with a
reason but still has a receipt. If no evidence supports a credit number, set the
number fields to `null`, ask the human, and do not approve G4 or generate.

Bounded still-image QA-fix retries (up to 2 after the first attempt, 3 attempts
total) stay within the approved G4 scope and do not require a second credit
gate; disclose possible retry exposure in the G4 estimate. Every other new
call — failed generation, user rejection, creative-direction change, exhausted
QA cap, or video output — receives a new plan revision, incremental estimate,
and fresh applicable gates.

## Asset-selection schema

G5 scopes the exact local outputs that may enter copy and Meta phases:

```json
{
  "schema_version": 1,
  "run_id": "20260712-202500-product-test",
  "selected_assets": [
    {
      "concept_id": "opening-visual-control",
      "asset_id": "arcads-asset-uuid",
      "local_path": "outputs/creative/example/control.png",
      "sha256": "sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
      "qa_status": "pass"
    }
  ],
  "rejected_assets": [],
  "gate_receipt_id": "g5-001"
}
```

Only selected, existing, hash-matching files can enter a dry run. Rejected files
remain in lineage but are not deployed.

## Performance threshold contract

G10 occurs only after the human provides all required decision economics and
measurement semantics:

```json
{
  "schema_version": 1,
  "run_id": "20260712-202500-product-test",
  "ad_account_id": "act_123456789",
  "action_type": "purchase",
  "currency": "account_currency",
  "primary_window": {
    "type": "date_preset",
    "value": "last_7d"
  },
  "comparison_window": {
    "type": "date_preset",
    "value": "yesterday"
  },
  "thresholds": {
    "min_spend": 50,
    "winner_roas": 2,
    "loser_roas": 1,
    "winner_min_purchases": 2,
    "winner_max_cpa": null,
    "loser_min_cpa": null,
    "frequency_watch_above": null,
    "ctr_watch_below": null
  },
  "gate_receipt_id": "g10-001"
}
```

These numbers are schema examples, not recommendations or defaults. Ask the
human for real values. Confirm that `winner_roas > loser_roas >= 0` and
`min_spend > 0`. The conversion action type must be the exact Meta action key;
never merge aliases.

The primary window alone sets `insufficient-data`, `winner`, `loser`, or
`watch`. Comparison data is context. Do not compare unequal-duration volume as
though it were a normalized trend.

## Poll command

Substitute only G10-approved values:

```bash
python3 skills/meta-performance-loop/scripts/poll_meta_performance.py \
  --deployment-results "$DEPLOYMENT_RESULTS" \
  --action-type "$ACTION_TYPE" \
  --primary-window "$PRIMARY_WINDOW" \
  --comparison-window "$COMPARISON_WINDOW" \
  --min-spend "$MIN_SPEND" \
  --winner-roas "$WINNER_ROAS" \
  --loser-roas "$LOSER_ROAS" \
  --winner-min-purchases "$WINNER_MIN_PURCHASES"
```

Use `--no-comparison` instead of comparison flags when approved. Add optional
threshold flags only when the human supplied them. The poller is read-only and
appends `performance.snapshot`; refresh the compiled run manifest afterward.

## Recommendation contract

A recommendation must:

1. name the exact `snapshot_id`, `ad_id`, status, and primary window;
2. copy metric values and threshold citations from the snapshot;
3. distinguish measured correlation/ranking from causal explanation;
4. propose one next test or a watch/stop decision;
5. set execution to `proposed_only`;
6. wait for a new G2 before any creative work.

It must not activate, pause, archive, change budget, regenerate, deploy, or
schedule a mutation.
