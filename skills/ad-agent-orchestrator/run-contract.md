# Run contract

This contract makes an orchestrated ad run append-only, resumable, and safe
across research, Arcads, Meta deployment, and performance measurement.

## Canonical paths

From the repository root:

```text
outputs/ad-agent/lineage.jsonl
outputs/ad-agent/runs/<run_id>.json
outputs/ad-agent/orchestrator/<run_id>/
├── run-state.json
├── gates.jsonl
├── scopes/
├── events/
├── research-selection.json
├── test-plan.json
├── generation-plan.json
├── claim-ledger.json
└── copy.json
```

The JSONL ledger is canonical lifecycle history. The compiled run manifest is a
derived projection. `run-state.json` is only a recovery cache and may be rebuilt
from the manifest, gate ledger, and artifacts.

Do not store credentials, authorization headers, token-bearing URLs, or raw
environment values in any of these files.

## Run-state schema

```json
{
  "schema_version": 1,
  "run_id": "20260712-202500-offline-mode-hook-test",
  "phase": "S7_DRY_RUN_REVIEWED",
  "manifest_path": "outputs/ad-agent/runs/20260712-202500-offline-mode-hook-test.json",
  "manifest_updated_at": "2026-07-12T20:25:00+00:00",
  "latest_gate_receipt_ids": {
    "G1": "g1-001",
    "G2": "g2-001",
    "G3": "g3-001",
    "G4": "g4-001",
    "G5": "g5-001",
    "G6": "g6-001",
    "G7": "g7-001",
    "G8": "g8-001"
  },
  "artifacts": {
    "test_plan": "outputs/ad-agent/orchestrator/20260712-202500-offline-mode-hook-test/test-plan.json",
    "copy": "outputs/ad-agent/orchestrator/20260712-202500-offline-mode-hook-test/copy.json",
    "meta_dry_run": "outputs/meta-ads/example/deployment_results.json"
  },
  "blocked_reason": null
}
```

The example timestamps, IDs, and values are illustrative. Do not reuse them as
facts. Phase values are the S0–S11 names in `SKILL.md`, serialized as
`S<number>_<NAME>`, for example `S7_DRY_RUN_REVIEWED`.

## Gate receipt schema

Every gate decision is one line in `gates.jsonl`:

```json
{
  "schema_version": 1,
  "receipt_id": "g8-001",
  "run_id": "20260712-202500-offline-mode-hook-test",
  "gate_id": "G8_PAUSED_DEPLOY",
  "decision": "approved",
  "decided_by": "human",
  "decided_at": "2026-07-12T20:25:00+00:00",
  "scope": {
    "manifest_path": "outputs/ad-agent/orchestrator/20260712-202500-offline-mode-hook-test/scopes/g8.json",
    "sha256": "sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
  },
  "confirmation": "Deploy this reviewed payload as PAUSED.",
  "reason": null,
  "supersedes": null
}
```

Contract:

- `gate_id`: one of G1–G10 from `SKILL.md`.
- `decision`: `approved`, `rejected`, or `not_applicable`.
- `decided_by`: always `human`; never infer a person's name.
- `scope.manifest_path`: JSON listing the exact artifact paths, each file's
  SHA-256, and the exact command/config under review.
- `scope.sha256`: SHA-256 of that scope-manifest file's bytes.
- `confirmation`: a concise record of the explicit decision. G9 must be exactly
  `ACTIVATE`.
- `reason`: required for `rejected` and `not_applicable`.
- `supersedes`: prior receipt ID when replacing a decision.

Sort scope-manifest artifact entries by path before hashing. If any file,
command, ID, setting, count, dialogue, price estimate, threshold, or destination
changes, write a new scope and obtain a new receipt. Never edit an old receipt.

## Lifecycle ordering

Allowed event order is:

```text
run.created
research.completed
concept.created (one per approved matrix cell)
asset.generated (one per completed Arcads output)
copy.approved
ad.deployed (one per created Meta ad; component-owned)
ad.activated (optional, after a successful explicit activation)
performance.snapshot (zero or more; component-owned)
recommendation.created (zero or more)
run.completed
```

Research revisions, new concept waves, copy revisions, assets, snapshots, and
recommendations may append later. Add `revision` and `supersedes_event_id` to
corrections. `run.created` and `run.completed` occur once.

## Event payload contracts

The lineage helper accepts any JSON object; the orchestrator additionally
requires the following fields.

### `run.created`

Created only by `init`. Required: `product`, `objective`. Add known
`ad_account_id`, `adset_id`, `hypothesis`, and `source_report` through the
corresponding optional CLI flags. Unknown values must be omitted, not guessed.

### `research.completed`

```json
{
  "schema_version": 1,
  "research_id": "research-001",
  "mode": "competitor_ad_library",
  "artifact_paths": [
    "outputs/competitor-research/example/BRIEF.md",
    "outputs/competitor-research/example/ranked_ads.json"
  ],
  "selected_sources": [
    {
      "source_id": "meta-ad-1234567890",
      "ad_library_id": "1234567890",
      "local_path": "outputs/competitor-research/example/creatives/page/1234567890/001-image.jpg"
    }
  ],
  "selection_gate_receipt_id": "g1-001",
  "longevity_interpretation": "Adaptation-readiness proxy only; not evidence of performance."
}
```

`mode` is `competitor_ad_library`, `user_source`, `user_brief`, or
`no_competitor_research`. The final two may have an empty `selected_sources`
array but still require G1.

### `concept.created`

```json
{
  "schema_version": 1,
  "concept_id": "hook-test-control",
  "matrix_path": "outputs/ad-agent/orchestrator/example/test-plan.json",
  "test_intent": "learn",
  "hypothesis": "Changing only the opening visual may change response.",
  "source_ids": ["meta-ad-1234567890"],
  "asset_route": "image-ad-clone",
  "variable_under_test": {
    "name": "opening_visual",
    "value": "control"
  },
  "held_constant_keys": [
    "audience",
    "budget",
    "optimization",
    "placement",
    "destination",
    "offer",
    "copy_pool"
  ],
  "test_matrix_gate_receipt_id": "g2-001"
}
```

For `test_intent: "learn"`, the matrix validator is conceptual: exactly one
variable differs across cells. For `explore`, list all differences and do not
claim causality.

### `asset.generated`

```json
{
  "schema_version": 1,
  "concept_id": "hook-test-control",
  "provider": "arcads",
  "asset_id": "arcads-asset-uuid",
  "model": "gpt-image-2",
  "local_path": "outputs/creative/example/control.png",
  "generation_plan_path": "outputs/ad-agent/orchestrator/example/generation-plan.json",
  "generation_ordinal": 1,
  "approval_gate_receipt_ids": {
    "dialogue": "g3-001",
    "estimated_credits": "g4-001"
  },
  "estimated_credits": {
    "estimate_only": true,
    "value": 32,
    "source": "MASTER_CONTEXT.md rate table"
  },
  "actual_credits": null,
  "qa": {
    "status": "pass",
    "notes": []
  }
}
```

Use actual returned IDs and paths. `actual_credits` remains `null` when Arcads
does not return it. Never backfill an estimate as actual. Always reference the
G3 receipt; its gate-ledger decision is `not_applicable` with a reason for a
silent/non-dialogue asset. Do not append this event for a failed generation with
no completed asset; reconcile failures in `logs/arcads-api.jsonl`.

Append one `asset.generated` per completed Arcads output, including each
bounded still-image QA-fix retry attempt. Set `qa.attempt` (1-based) and
`qa.max_attempts` (typically 3 for still images). QA retries do not require a
new G4 receipt; user-directed or strategic regeneration does.

### `copy.approved`

```json
{
  "schema_version": 1,
  "copy_id": "copy-pool-001",
  "concept_ids": ["hook-test-control", "hook-test-variant"],
  "copy_path": "outputs/ad-agent/orchestrator/example/copy.json",
  "claim_ledger_path": "outputs/ad-agent/orchestrator/example/claim-ledger.json",
  "validator": {
    "exit_code": 0,
    "hard_findings": 0,
    "review_findings_reviewed": true
  },
  "copy_gate_receipt_id": "g6-001"
}
```

The event records human approval, not merely validator success. Copy with
unresolved placeholders or unsupported claims cannot be approved.

### Component-owned events

`meta-ad-builder` appends one `ad.deployed` event per successfully created ad
when the real deploy includes `--run-id`. It records `status: "PAUSED"`,
provenance, IDs, creative path, and deployment-results path. Never append a
duplicate manually.

`meta-performance-loop` appends one `performance.snapshot` per associated run
after a successful iteration. It records measured metrics, approved thresholds,
citations, and artifact paths. Never append a duplicate manually.

Both components call `append_event` directly, so refresh the compiled manifest
after they finish.

### `ad.activated`

```json
{
  "schema_version": 1,
  "activation_gate_receipt_id": "g9-001",
  "entity_changes": [
    {
      "entity_type": "ad",
      "entity_id": "123456789012345",
      "requested_status": "ACTIVE",
      "success": true
    }
  ],
  "hierarchy_reviewed": true,
  "budget_review_scope_path": "outputs/ad-agent/orchestrator/example/scopes/g9.json"
}
```

Append only successful executed changes. Preview output is not activation.

### `recommendation.created`

```json
{
  "schema_version": 1,
  "recommendation_id": "recommendation-001",
  "snapshot_id": "snapshot-uuid",
  "ad_id": "123456789012345",
  "status": "winner",
  "recommendation": "Use this ad as the control in a separately approved one-variable test.",
  "citations": [
    {
      "window": "primary",
      "metric": "roas",
      "value": 2.7,
      "operator": ">=",
      "threshold_name": "winner_roas",
      "threshold": 2
    }
  ],
  "proposed_test_plan_path": "outputs/ad-agent/orchestrator/example/test-plan-next.json",
  "action_status": "proposed_only"
}
```

Copy citations from the measured snapshot. Never invent or round a value into a
different classification. The example values are illustrative only.

### `run.completed`

```json
{
  "schema_version": 1,
  "outcome": "deployed_paused",
  "reason": "Human elected to leave the approved ads paused.",
  "selected_ad_ids": ["123456789012345"],
  "final_snapshot_id": null,
  "unreconciled_side_effects": []
}
```

Allowed outcomes are `deployed_paused`, `activated_and_measured`, `cancelled`,
or `failed`. Do not complete while side effects are uncertain.

## Exact lineage commands

Set stable values once:

```bash
RUN_ID="20260712-202500-product-test"
PRODUCT="Product name"
OBJECTIVE="Human-approved campaign objective"
WORK_DIR="outputs/ad-agent/orchestrator/$RUN_ID"
EVENT_DIR="$WORK_DIR/events"
```

Initialize; this appends `run.created` and compiles the manifest:

```bash
python3 scripts/lib/ad_agent_lineage.py init \
  --run-id "$RUN_ID" \
  --product "$PRODUCT" \
  --objective "$OBJECTIVE"
```

Append orchestrator-owned events. Repeat concept and asset commands once per
payload, using unique payload filenames:

```bash
python3 scripts/lib/ad_agent_lineage.py event \
  --run-id "$RUN_ID" --type research.completed \
  --data-file "$EVENT_DIR/research.completed.json"

python3 scripts/lib/ad_agent_lineage.py event \
  --run-id "$RUN_ID" --type concept.created \
  --data-file "$EVENT_DIR/concept.created.${CONCEPT_ID}.json"

python3 scripts/lib/ad_agent_lineage.py event \
  --run-id "$RUN_ID" --type asset.generated \
  --data-file "$EVENT_DIR/asset.generated.${ASSET_KEY}.json"

python3 scripts/lib/ad_agent_lineage.py event \
  --run-id "$RUN_ID" --type copy.approved \
  --data-file "$EVENT_DIR/copy.approved.${COPY_ID}.json"

python3 scripts/lib/ad_agent_lineage.py event \
  --run-id "$RUN_ID" --type recommendation.created \
  --data-file "$EVENT_DIR/recommendation.created.${RECOMMENDATION_ID}.json"

python3 scripts/lib/ad_agent_lineage.py event \
  --run-id "$RUN_ID" --type run.completed \
  --data-file "$EVENT_DIR/run.completed.json"
```

After a successful activation:

```bash
python3 scripts/lib/ad_agent_lineage.py event \
  --run-id "$RUN_ID" --type ad.activated \
  --data-file "$EVENT_DIR/ad.activated.json"
```

After live deployment or each performance poll:

```bash
python3 scripts/lib/ad_agent_lineage.py manifest --run-id "$RUN_ID"
```

## Meta command pairing

Run one concept per command. This dry run is offline:

```bash
python3 shared/skills/meta-ad-builder/scripts/deploy-ad.py --dry-run \
  --ad-account "$AD_ACCOUNT_ID" --adset-id "$ADSET_ID" \
  --page-id "$PAGE_ID" --ig-user-id "$IG_USER_ID" --pixel-id "$PIXEL_ID" \
  --copy-file "$COPY_FILE" --link "$DESTINATION_URL" --cta "$CTA" \
  --image "$CREATIVE_PATH" \
  --run-id "$RUN_ID" --concept-id "$CONCEPT_ID" \
  --source-id "$SOURCE_ID" --arcads-asset-id "$ARCADS_ASSET_ID" \
  --hypothesis "$HYPOTHESIS"
```

After G8 approves the resulting payload, repeat the scoped command with only
`--dry-run` removed. The live builder appends `ad.deployed`. For video, replace
`--image` with `--video`. Omit optional provenance/identity flags only when they
are genuinely not applicable; never pass invented values.

Preview activation first:

```bash
python3 shared/skills/meta-ad-builder/scripts/set-entity-status.py \
  --entity-type ad --entity-id "$AD_ID" --status ACTIVE \
  --run-id "$RUN_ID"
```

Only after G9's exact `ACTIVATE`, pass the receipt returned by the gate ledger:

```bash
python3 shared/skills/meta-ad-builder/scripts/set-entity-status.py \
  --entity-type ad --entity-id "$AD_ID" --status ACTIVE \
  --execute --confirm ACTIVATE \
  --run-id "$RUN_ID" --gate-receipt-id "$G9_RECEIPT_ID"
```

The status tool must verify that this is the latest approved G9 receipt for the
same run and that its hashed scope and artifacts have not drifted before it
calls Meta. It appends `ad.activated` only if Meta reports success. If the
mutation succeeds but that append fails, stop and reconcile the external state
before retrying; never resend or roll back automatically.

## Recovery algorithm

1. Compile from the append-only ledger:

   ```bash
   python3 scripts/lib/ad_agent_lineage.py manifest --run-id "$RUN_ID"
   python3 scripts/lib/ad_agent_lineage.py show --run-id "$RUN_ID"
   ```

2. Read `outputs/ad-agent/runs/$RUN_ID.json`; reject a missing/mismatched
   `run.created`.
3. Load `gates.jsonl`. For each approved gate, re-hash its scope file and every
   artifact listed inside it. An invalid hash returns the run to that gate.
4. Verify every event's referenced local artifact exists. Missing artifacts
   block progress; they do not authorize recreation.
5. Derive the highest safe state:
   - selected `research.completed` + valid G1 → S1;
   - approved concepts + valid G2 → S2;
   - valid generation plan + valid G3/G4 → S3;
   - generated assets + valid G5 → S4;
   - `copy.approved` + valid G6 → S5;
   - valid Meta plan + valid G7 → S6;
   - valid dry-run result + G8 → S7;
   - `ad.deployed` → S8;
   - `ad.activated` → S9;
   - `performance.snapshot` → S10;
   - `recommendation.created` → S11;
   - `run.completed` → terminal.
6. Reconcile uncertain side effects before retrying:
   - Arcads: match generation-plan entries to `logs/arcads-api.jsonl`, asset IDs,
     and `asset.generated`.
   - Meta: match `deployment_results.json` ad IDs to `ad.deployed`.
   - Performance: match report/history `snapshot_id` to
     `performance.snapshot`.
7. If a call succeeded but its orchestrator event is missing, append the event
   from verified output. If the external outcome is unknown, stop for human
   direction. Never resend automatically.
8. Refresh `run-state.json` as a cache of the derived state. Do not use it to
   override the ledger or gate receipts.
