# Meta performance data contract

## Source resolution

The poller accepts exactly one source:

1. `--deployment-results PATH`
2. one or more `--ad-id ID`
3. `--run-id RUN_ID`

Ad IDs are numeric strings. Preserve first-seen order and deduplicate by ID.
Ignore `dry_run`, null, and empty IDs.

The supported deployment result shape is:

```json
{
  "run_id": "optional-existing-lineage-run",
  "adset_id": "123",
  "dry_run": false,
  "ads": [
    {
      "ad_id": "456",
      "ad_name": "Example",
      "type": "image"
    }
  ]
}
```

For a lineage source, inspect `ad.deployed` event data for exact `ad_id` or
`ad_ids` keys. An event can instead contain `deployment_results_path`,
`deployment_result_path`, or `deployment_results`. Relative paths resolve from
the repository root.

Every selected ID must associate with an existing lineage run before the first
Meta request. A source `run_id` or file-level `run_id` takes precedence.
`--lineage-run-id` may name the existing run for explicit/deployment sources.
Otherwise search all `ad.deployed` events and map each selected ID to every run
that deployed it. Refuse unmatched IDs instead of fabricating provenance.

## Meta Insights request

The only remote operation is:

```text
GET /<api-version>/act_<account-id>/insights
```

Request at `level=ad`, batch selected IDs with an `ad.id IN [...]` filter, and
follow Graph pagination. Send the access token only in the `Authorization:
Bearer` header. Never persist or print the returned pagination URL.

Fields:

```text
ad_id, ad_name, campaign_id, campaign_name, adset_id, adset_name,
spend, impressions, reach, clicks, ctr, cpm, frequency,
actions, action_values, date_start, date_stop
```

Use a bounded retry for HTTP 429/5xx and Meta transient error codes. Do not
retry forever. Do not issue POST, DELETE, or mutation requests.

## Windows

The primary window controls status. The comparison window is context only.
Each window is either:

```json
{"type": "date_preset", "value": "last_7d"}
```

or:

```json
{"type": "time_range", "since": "2026-07-01", "until": "2026-07-07"}
```

Dates are inclusive and interpreted in the Meta ad account timezone. Do not
label a comparison as a percentage trend when the windows have different
durations.

## Metric formulas

For each ad and window, aggregate raw volume first and derive ratios second:

```text
spend       = sum(spend)
revenue     = sum(action_values.value where action_type is exact match)
purchases   = sum(actions.value where action_type is exact match)
ROAS        = revenue / spend
CPA         = spend / purchases
CTR         = clicks / impressions * 100
CPM         = spend / impressions * 1000
frequency   = impressions / reach
```

Return null for a ratio with a zero denominator. A missing insight row becomes
zero volume and null ratios. Revenue and spend remain in the ad account
currency; no conversion or currency symbol is added.

Do not merge conversion aliases. A report for `purchase` must not silently add
`omni_purchase` or pixel-purchase values.

## Classification

Required operator thresholds:

```json
{
  "min_spend": 50,
  "winner_roas": 2,
  "loser_roas": 1,
  "winner_min_purchases": 2
}
```

Optional thresholds:

```json
{
  "winner_max_cpa": 60,
  "loser_min_cpa": 100,
  "frequency_watch_above": 3,
  "ctr_watch_below": 1
}
```

Validate `winner_roas > loser_roas >= 0` and `min_spend > 0`.

Apply in this order:

1. `insufficient-data` when spend is below `min_spend` or impressions are zero.
2. Build a winner signal:
   - ROAS is at least `winner_roas`
   - purchases are at least `winner_min_purchases`
   - CPA is at most `winner_max_cpa` when configured
3. Build a loser signal:
   - ROAS is at most `loser_roas`, or
   - CPA is at least `loser_min_cpa` when configured
   - with zero purchases, spend reaching `loser_min_cpa` also triggers that
     CPA loser rule
4. `watch` when both signals are true.
5. `winner` when only the winner signal is true.
6. `loser` when only the loser signal is true.
7. `watch` otherwise.

Allowed status strings are exactly:

```text
insufficient-data
winner
loser
watch
```

Frequency and CTR thresholds can change recommendation wording but not status.

## Snapshot schema

Each history line and JSON report is one object:

```json
{
  "schema_version": 1,
  "snapshot_id": "uuid",
  "captured_at": "UTC ISO-8601",
  "read_only": true,
  "source": {
    "type": "deployment_results | explicit_ad_ids | lineage_run",
    "label": "source description",
    "ad_ids": ["456"]
  },
  "lineage": {
    "ledger": "outputs/ad-agent/lineage.jsonl",
    "run_ids": ["run-id"]
  },
  "ad_account_id": "act_123",
  "api_version": "v23.0",
  "action_type": "purchase",
  "thresholds": {},
  "status_counts": {},
  "windows": {
    "primary": {
      "definition": {},
      "summary": {},
      "ads": []
    },
    "comparison": {
      "definition": {},
      "summary": {},
      "ads": []
    }
  },
  "next_test_recommendations": [],
  "artifacts": {}
}
```

Primary ad rows include the required metrics, one status, status reasons, and
structured status citations. Comparison rows contain metrics but no status.

## Recommendation citation

Every recommendation has at least one citation:

```json
{
  "ad_id": "456",
  "status": "winner",
  "recommendation": "Use this ad as the control for a one-variable test.",
  "citations": [
    {
      "window": "primary",
      "metric": "roas",
      "value": 2.7,
      "operator": ">=",
      "threshold_name": "winner_roas",
      "threshold": 2
    }
  ]
}
```

Recommendations may propose a separately approved hypothesis test. They must
not claim causality, mutate delivery, or invoke asset generation.

## Append order and reconciliation

For one successful iteration:

1. Atomically write timestamped and `latest` JSON/Markdown reports.
2. Append the full snapshot to `outputs/meta-performance/history.jsonl`.
3. Call the canonical lineage module's `append_event` once per associated run
   with event type `performance.snapshot`.

All artifacts share `snapshot_id`. If a local disk failure interrupts the
sequence, use that ID to reconcile. Never edit or delete prior JSONL records.

Lineage event data is filtered to the ads associated with that run. It includes
the source, account, action type, thresholds, both windows, cited
recommendations, artifact paths, and `read_only: true`. It never contains an
access token or pagination URL.
