## This repo specifically

- **Required session-start reading:** read **ARCHITECTURE.md** and
  **SESSION_LOG.md** at the repository root before starting any work, then
  MASTER_CONTEXT.md. At session end, append a high-level SESSION_LOG.md entry;
  update ARCHITECTURE.md after big structural changes.
- **API:** the external generation API at `https://external-api.arcads.ai`.
- **Auth:** HTTP Basic via `ARCADS_BASIC_AUTH` (pre-encoded `Basic ...` header) or `ARCADS_API_KEY` as the Basic username with an empty password. Values in `.env` must be **single-quoted** due to special characters.
- **Cursor default:** REST/local skills. Arcads MCP skills require explicit `./scripts/sync-skill.sh --include-mcp` plus a connected Arcads MCP server.
- **Skills (10 default REST/local):**
  - `ad-agent-orchestrator` — top-level end-to-end workflow: research → test plan → Arcads → copy → Meta → performance → next test.
  - `arcads-external-api` — main API reference (endpoints, auth, polling, asset routing).
  - `competitor-ad-research` — Meta Ad Library competitor pull, ranking, optional creative extraction, `BRIEF.md` handoffs.
  - `generate-youtube-thumbnail` — YouTube thumbnail batch workflow on top of the Nano Banana 2 image endpoint.
  - `human-ad-copy` — direct-response frameworks, claim/receipt workflow, Meta `copy.json` validation.
  - `meta-performance-loop` — read-only Meta Insights polling, threshold-based status, next-test recommendations.
  - **Image-ad ecosystem** (3 skills + shared 37-template library) — see [shared/skills/image-ad-prompting/OVERVIEW.md](shared/skills/image-ad-prompting/OVERVIEW.md):
    - `chatgpt-image-ad` — generate via `gpt-image-2` (typography / UI-mimicry creatives)
    - `nano-banana-image-ad` — generate via `nano-banana-2` / `-pro` / `-edit` (photoreal / lifestyle creatives)
    - `image-ad-clone` — reverse-engineers existing ads into reusable templates (asks which backend to validate against at Phase 1; optionally cross-validates at Phase 8)
  - `meta-ad-builder` — publish finished creatives as PAUSED Meta ads; destination discovery, campaign structure, and separately confirmed activation (`--execute --confirm ACTIVATE`, plus a verified G9 receipt for orchestrated runs).
- **Cost disclosure:** always present credit totals as **estimates** — there is no billing endpoint. Tell the user to confirm exact pricing in their account dashboard.
- **Logging:** log every generation call to `logs/arcads-api.jsonl`.
- **Setup check:** `./scripts/check-cursor-setup.sh --check-api` performs a
  no-generation readiness check with a read-only live Arcads auth request.
