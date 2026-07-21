# Session log

**Read this before starting any work in this repo** (required, alongside
[ARCHITECTURE.md](ARCHITECTURE.md)).

Append one entry per working session, newest first. Keep entries high level:
what was worked on, what was discovered (including dead ends and things that
did NOT work), and where the artifacts live. The goal is that a future agent
never re-investigates a question that was already answered here.

**This file is tracked and published.** Keep entries parameterized per the
[CONTRIBUTING publish policy](CONTRIBUTING.md): no account IDs, tokens,
personal names, or performance data. Record those specifics in your
gitignored `MASTER_CONTEXT.md` changelog instead.

Entry template:

```markdown
## YYYY-MM-DD — Short session title
- **Worked on:** what was built / changed / produced, with paths.
- **Discovered:** verified findings, gotchas, dead ends.
- **Open threads:** anything intentionally left unfinished.
```

---

## 2026-07-21 — Pre-launch review + walkthrough PDF published

- **Worked on:**
  - Committed the redesigned 26-page `docs/Cursor-Ad-Agent-Walkthrough.pdf`
    and its Playwright generator, and linked the PDF from README.md.
  - Parameterized the 2026-07-12 session entry: account identifiers and
    performance specifics moved to the operator's private MASTER_CONTEXT.md
    changelog, per the CONTRIBUTING publish policy.
  - Ran a full pre-launch review (secrets/private-data sweep, README and doc
    link checks, fresh-clone onboarding, offline release gate, repo page
    metadata) ahead of the promo video, then refreshed the public snapshot.
- **Discovered:**
  - Each public refresh ships as a fresh **orphan snapshot commit** (no
    parents) force-pushed to `public/main`, so neither private history nor
    any superseded public snapshot stays reachable from the public tip.
- **Open threads:** none for the release; live Meta/Arcads validation remains
  operator-approved only (see INTEGRATION_HANDOFF.md).

## 2026-07-13 — PDF operator walkthrough

- **Worked on:**
  - Redesigned `docs/Cursor-Ad-Agent-Walkthrough.pdf` (26 pages) with HTML/CSS rendered
    via Playwright: Fraunces + Inter + JetBrains Mono, full-bleed dark cover and three
    part-divider pages, numbered step cards, macOS-style terminal blocks, callouts.
  - Rewrote `scripts/generate_walkthrough_pdf.py` to build the HTML and print via
    Chromium (`prefer_css_page_size`, named `@page bleed` for dark pages).
- **Discovered:**
  - Regeneration requires `playwright` + Chromium (`python3 -m playwright install chromium`).
  - WeasyPrint unavailable on this machine without system Pango/GObject libraries.
  - `background-clip: text` gradient headlines render as solid boxes in Chromium's
    PDF output; use solid colors for print text instead.
- **Open threads:**
  - Consider linking the PDF from README.md if the operator wants it published.

## 2026-07-13 — Public repository publication (corrected)

- **Worked on:** Published a **new** clean-history public repo at
  `krusemediallc/cursor-ad-agent` (orphan initial commit). The private source
  repository keeps its full history and PRIVATE visibility; local remotes
  distinguish the private source (`origin`) from the public mirror (`public`).
- **Discovered:** Publication policy per CONTRIBUTING.md / SECURITY.md: the
  private source stays private and untouched; the public repo is a separate
  clean snapshot with no private history.
- **Open threads:** Live Meta/Arcads validation still operator-approved only;
  see INTEGRATION_HANDOFF.md.

## 2026-07-12 — Top-ads copy session, em-dash mandate, memory docs

- **Worked on:**
  - Pulled the account's top 15 ads by ROAS (last 30 days) via
    `pull-top-ads.py`; output at
    `outputs/meta-ads/2026-07-12-162026/top-ads.json`.
  - Wrote a new 5/5/3 copy set modeled on the winners using the
    `human-ad-copy` frameworks (operator story, statistic lead, challenge the
    status quo, before/after, if-then qualifier). Validator passed. Output at
    `outputs/meta-ads/2026-07-12-162026/copy.json`. Not yet deployed.
  - Created ARCHITECTURE.md and this SESSION_LOG.md; wired both as required
    session-start reading in `.cursor/rules/project-context.mdc` and
    AGENTS.tail.md/AGENTS.md.
- **Discovered:**
  - `pull-top-ads.py` and `pull-competitor-ads.py` were broken by the
    2026-07-12 `meta_api` module split (`ImportError: attempted relative
    import`). Fixed by importing `from lib import meta_api` with the script
    dir on `sys.path`, matching the other deploy scripts. Plain
    `import meta_api` from inside `lib/` cannot work with the package.
  - Account copy insights: the top ROAS winner is an operator-story ad; a
    guest-clip ad has the best CTR; member counts drift across live ads, so
    standardize on the current number before deploying new copy. (Specific
    IDs, names, and metrics live in the operator's private MASTER_CONTEXT.md
    changelog, per the CONTRIBUTING publish policy.)
  - **Operator mandate:** em dashes are permanently banned from all ad copy.
    Enforced in `.cursor/rules/no-em-dashes-in-ad-copy.mdc`,
    `skills/human-ad-copy/SKILL.md`, MASTER_CONTEXT.md brand section, and the
    existing HARD check in `validate_copy.py`.
- **Open threads:**
  - New copy set is validated but awaiting destination selection and a
    dry-run + PAUSED deploy.
  - Current member count needs confirmation before the copy ships.
