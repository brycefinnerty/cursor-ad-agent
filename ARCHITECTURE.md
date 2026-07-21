# Architecture

**Read this before starting any work in this repo** (required, alongside
[SESSION_LOG.md](SESSION_LOG.md)). This is the running master architecture
document. Update it whenever there is a big structural change: a new
skill/layer, a moved or split module, a new safety gate, a new external
integration, or a changed data flow. Small fixes do not belong here.

Last structural update: 2026-07-12.

## What this repo is

An agent-operated Meta ad workspace. Agents (Cursor and similar) use documented
skills to run the full lifecycle:

```text
competitor + first-party research
→ ranked opportunities and one-variable test plan
→ AI creative generation via the Arcads external API
→ claim-aware Meta ad copy
→ account / campaign / ad-set selection
→ PAUSED deployment via the Meta Marketing API
→ separately confirmed activation
→ read-only performance polling
→ measured next-test recommendation
```

Everything is human-approved. Nothing spends money without an explicit,
separately confirmed activation.

## The three skill trees

| Tree | Role | Edit policy |
|---|---|---|
| `skills/` | Canonical, repo-specific skills | Edit here, then run `./scripts/sync-skill.sh` |
| `shared/skills/` | Upstream-managed snapshot (propagated from gen-ai-core) | Do not edit locally; coordinate upstream |
| `.cursor/skills/` | Generated mirror the agent actually loads | Never edit; overwritten on every sync |

`./scripts/sync-skill.sh` produces exactly **10 default REST/local skills**.
`*-arcads-mcp` variants are excluded unless synced with `--include-mcp` and the
Arcads MCP server is connected. `.agents/skills/` holds HyperFrames video
skills (Apache-2.0, separate ecosystem).

The 10 default skills: `ad-agent-orchestrator`, `arcads-external-api`,
`competitor-ad-research`, `generate-youtube-thumbnail`, `human-ad-copy`,
`meta-performance-loop`, `chatgpt-image-ad`, `nano-banana-image-ad`,
`image-ad-clone`, `meta-ad-builder`.

## Orchestration and safety

- **`skills/ad-agent-orchestrator/`** owns the S0–S11 end-to-end lifecycle with
  human approval gates G1–G10 (`run-contract.md`, `gate_receipt.py`). Scoped
  changes invalidate prior receipts.
- **Lineage:** `scripts/lib/ad_agent_lineage.py` writes an append-only ledger
  (default `outputs/ad-agent/lineage.jsonl`). Real deploys need `--run-id`;
  orchestrated activation additionally needs a verified approved G9 receipt.
- **PAUSED-only invariant:** no creation path in `meta-ad-builder` can create
  ACTIVE entities. Activation is a separate command requiring `--execute
  --confirm ACTIVATE`.
- **Image QA retries:** up to 2 auto-retries (3 attempts total) per still after
  credit approval; anything beyond needs fresh gates.
- **Cost disclosure:** Arcads credit totals are always estimates; there is no
  billing endpoint.

## Python layout

- **`scripts/_bootstrap.py`** appends `scripts/lib` to `sys.path`; entry-point
  scripts import shared libs through it instead of `importlib` file loading.
- **`scripts/lib/`** — repo-wide shared libs:
  - `ad_agent_lineage.py` — append-only run lineage
  - `meta_graph.py` — the one canonical Meta Graph HTTP transport
    (retry/redact/pagination) used by Marketing API, Ad Library, and Insights
  - `public_data.py` — public-JSON validation for persisted lineage
- **`shared/skills/meta-ad-builder/scripts/`** — Meta CLIs (`deploy-ad.py`,
  `set-entity-status.py`, `pull-top-ads.py`, `pull-competitor-ads.py`,
  `list-meta-destinations.py`, `create-campaign-structure.py`). Their helpers
  live in `scripts/lib/` there, split into `meta_http` / `meta_upload` /
  `meta_structure` / `meta_listing` behind a thin `meta_api` facade. Entry
  scripts put the script dir on `sys.path` and use `from lib import meta_api`
  (plain `import meta_api` breaks the package-relative imports).
- **`skills/meta-performance-loop/scripts/`** — read-only Insights poller with
  its own `lib/` (classifier, metrics, report, sources, insights_client on the
  shared `meta_graph` transport).
- **`skills/human-ad-copy/scripts/validate_copy.py`** — deterministic copy
  lint; em dashes are HARD failures (permanent operator mandate).

## Configuration and data

- **`.env`** (single-quoted values): `ARCADS_BASIC_AUTH` / `ARCADS_API_KEY`,
  `META_ACCESS_TOKEN`, `META_AD_ACCOUNT_ID`, optional `META_PAGE_ID`,
  `META_IG_USER_ID`, `META_PIXEL_ID`, `PRODUCT_ID`.
- **`outputs/`** (gitignored) — all account-specific artifacts: pulled ads,
  copy.json, deployment results, lineage.
- **`logs/arcads-api.jsonl`** (local-only, untracked) — append-only log of
  every Arcads generation call; the first source for cost estimation.
- **`references/`** — reference images for prompting workflows.

## Memory documents (session-start required reading)

1. **ARCHITECTURE.md** (this file) — structure; update on big changes.
2. **[SESSION_LOG.md](SESSION_LOG.md)** — high-level per-session summaries of
   what was worked on and discovered, including dead ends, so agents do not
   re-investigate solved questions.
3. **`MASTER_CONTEXT.md`** (created locally by `./scripts/setup.sh`;
   gitignored) — brand voice, credit costs, default product, verified API
   learnings, and the dated decision changelog.

Roughly: ARCHITECTURE = how the repo is built, SESSION_LOG = what happened
each session, MASTER_CONTEXT = durable facts and decisions agents need while
working.

## Verification and CI

- `./scripts/check-cursor-setup.sh --check-api` — no-generation readiness
  check (includes one read-only Arcads auth request).
- `./scripts/release-check.sh` — the offline release gate (also run by
  `.github/workflows/offline-ci.yml`): compile checks, module-size limits,
  shell syntax, Markdown link validation, secret scanning, all offline test
  suites, fresh-copy setup verification. It unsets credentials and blocks
  outbound HTTP; it must stay offline-deterministic.
- Per-skill offline tests live in each skill's `tests/` directory (unittest).
