# Contributing

Thanks for improving Cursor Ad Agent. Keep changes reviewable, credential-safe,
and offline by default.

## Set up a development checkout

Use Python 3.9 or newer; Python 3.12+ is recommended for all documented
workflows.

```bash
./scripts/setup.sh
```

The setup script creates ignored local files and syncs skills for Cursor. It may
perform a read-only Arcads credential check when credentials are configured,
but it does not generate an asset. Contributors doing offline-only work can
skip vendor credential setup and run the test suites directly; the readiness
check is expected to reject placeholder credentials.

The offline release gate imports the shared HTTP clients without making live
requests, so its minimal test environment still needs `requests` and
`python-dotenv`. A clean local setup matching CI is:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install requests python-dotenv
```

## Initial public publication

The initial public release is a reviewed snapshot in a **new, clean-history
repository**. It is not a visibility change or history rewrite of the private
source repository. Do not push private refs or copy private Git history into
the public repository; the existing private repository and its history remain
untouched.

Repository creation, visibility changes, and the initial public commit are
maintainer actions outside the offline release gate. Before that commit, the
maintainer must resolve and use the intended GitHub noreply identity and rerun
`./scripts/release-check.sh` against the exact candidate snapshot.

## Edit the canonical source

Skill provenance matters:

- Repository-specific skills are authored under `skills/<skill-name>/`.
- `shared/` is an upstream-managed snapshot, as documented in
  [`shared/README.md`](shared/README.md). Coordinate shared changes with the
  maintainers and update their upstream source; a local edit under `shared/`
  can be overwritten by propagation.
- `.cursor/skills/` is always a generated discovery mirror. Never edit it
  directly.

After a canonical skill change, rebuild the default REST/local mirror:

```bash
./scripts/sync-skill.sh
```

Only include optional Arcads MCP variants after an Arcads MCP server is
configured in Cursor:

```bash
./scripts/sync-skill.sh --include-mcp
```

Run the local readiness check after syncing:

```bash
./scripts/check-cursor-setup.sh
```

Do not use `--check-api` as part of an offline test run; that flag performs a
read-only live Arcads request.

`MASTER_CONTEXT.template.md` follows the stitch convention implemented by
`gen-ai-core/propagate.sh`: the shared
`gen-ai-core/content/sections/MASTER_CONTEXT.header.md` source followed by this
repository's `MASTER_CONTEXT.template.tail.md`. This repository is not
currently listed in `gen-ai-core/targets.txt`, so no active propagation command
regenerates the file here. `scripts/setup.sh` only copies the checked-in
template to the ignored `MASTER_CONTEXT.md`, and `scripts/sync-skill.sh` does
not modify either template file.

Edit `MASTER_CONTEXT.template.tail.md` for repository-specific content and keep
the checked-in generated template aligned. Coordinate shared-header changes
with maintainers at the upstream `gen-ai-core` source so a future re-enabled
propagation does not restore stale content. Do not put personal values in any
template; real workspace values belong only in the ignored
`MASTER_CONTEXT.md`.

`AGENTS.md` originated from the same header-plus-tail convention, but it is
also manually maintained in this repository while the propagation target is
disabled.

## Run offline tests

These suites use mocks, fixtures, and temporary directories. They are intended
to make no Arcads generation calls, Meta API calls, Ad Library scrapes, or
other paid mutations.

The preferred all-in-one gate removes vendor credentials from the environment,
routes standard proxy-aware HTTP through a dead local proxy, syncs the 10
default skills, checks public-clone readiness, validates relative Markdown
links, scans for secrets, and runs all six suites:

```bash
./scripts/release-check.sh
```

To run suites individually:

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover \
  -s scripts/tests -p "test_*.py" -v

PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover \
  -s skills/competitor-ad-research/tests -p "test_*.py" -v

PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover \
  -s skills/human-ad-copy/tests -p "test_*.py" -v

PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover \
  -s shared/skills/meta-ad-builder/tests -p "test_*.py" -v

PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover \
  -s skills/meta-performance-loop/tests -p "test_*.py" -v

PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover \
  -s skills/ad-agent-orchestrator/tests -p "test_*.py" -v
```

Optional Selenium coverage requires Chrome/Chromium and:

```bash
python3 -m pip install \
  -r skills/competitor-ad-research/requirements-creatives.txt
```

Selenium is not required for the base competitor pull/ranking tests.

## Live validation requires approval

Do not run Arcads generation, competitor scraping, Meta destination queries,
campaign/ad-set/ad creation, status changes, activation, or Insights polling
merely to prove a contribution works. Live checks require the account
operator's explicit approval and credentials.

Meta entities must remain PAUSED at creation. A real ACTIVE mutation must stay
separate and require `--execute --confirm ACTIVATE`. An orchestrated activation
also requires a verified approved G9 receipt.

Arcads credit amounts are estimates because this repository has no billing
endpoint. Confirm current pricing and actual charges in the Arcads dashboard.

## Documentation and security

- Keep public examples parameterized; do not publish personal paths, private
  source-project names, IDs, tokens, asset URLs, or account data.
- Validate relative links in every Markdown file you change.
- Label mocked/offline evidence separately from operator-approved live
  validation.
- Do not add performance, pricing, user-count, or validation claims without a
  public source or reproducible repository evidence.
- Follow [SECURITY.md](SECURITY.md) for vulnerability reports and credential
  handling.

The repository currently contains an [MIT License](LICENSE). If the license or
copyright notice needs to change, raise that as a maintainer/legal decision
instead of replacing it in a routine code contribution.
