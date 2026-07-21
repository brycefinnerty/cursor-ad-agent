# Source provenance

This document records how release-facing generated mirrors and imported content
were classified. The root [MIT License](LICENSE) covers original work by Caleb
Kruse / Kruse Media LLC. Third-party terms are recorded separately in
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## `shared/` generated mirror

At the start of the release audit, Git tracked 52 files under `shared/`.
Repository comments and the sync implementation identify `shared/` as a
generated mirror of `gen-ai-core/content/`, not an unidentified vendor bundle:

- `shared/scripts/sync-skill.sh` names `gen-ai-core/content/` as its source.
- `gen-ai-core/propagate.sh` stages `content/`, renames `DO_NOT_EDIT.md` to
  `shared/README.md`, and synchronizes it into public per-API repositories.
- Git history attributes the source and mirror commits to Caleb Kruse / Kruse
  Media LLC.

Thirty-four of the 52 tracked paths mapped directly to the canonical content at
`gen-ai-core` revision `ba055a7da8cf55344a30256caa5af1bc702a42a0` (a private
upstream workspace; the revision is recorded for maintainer audit).
Equivalent public MIT-licensed mirrors were published in
[`krusemediallc/arcads-claude-code`](https://github.com/krusemediallc/arcads-claude-code/commit/0bfafb256cfce3ff4447d7ea1611a37f0af536be)
and
[`krusemediallc/claude-code-ai-ad-builder-kie-ai`](https://github.com/krusemediallc/claude-code-ai-ad-builder-kie-ai/commit/c66e43b7cfaf3eee6ab48391bb792105c1947323).
Later routing and compatibility edits in this repository were made by the same
copyright holder.

After excluding the Google-derived file described below, the 33 included
project-authored mirror files are exactly these groups:

- `shared/README.md`
- `shared/references/README.md`
- `shared/scripts/`
- `shared/skills/caption-video/`
- `shared/skills/chatgpt-image-ad/`
- `shared/skills/claymation-ad/`
- `shared/skills/generate-youtube-thumbnail/`
- `shared/skills/image-ad-clone/`
- `shared/skills/image-ad-prompting/`
- `shared/skills/nano-banana-image-ad/`
- `shared/skills/pixar-style-ad/`

### Image-ad prompt-library lineage

`shared/skills/image-ad-prompting/prompting/prompt-library.md` descends from
the project's own Uni1 prompt library, first published under MIT in
[`krusemediallc/uni1-image-ad`](https://github.com/krusemediallc/uni1-image-ad/commit/09f021ed1ac1cb2a982153a70d2ceb7948761909)
and expanded for the cross-API project in the private upstream `gen-ai-core`
workspace (commit `c6d66ddc7fbcbded3304104627c190d439f28d71`, recorded for
maintainer audit). The committed library contains
project-authored, parameterized instructions. The third-party ad-reference
media used to validate layouts is not included in Git.

Product and platform names in the prompts identify compatibility or describe a
requested visual treatment; their owners retain all trademark and other rights.
The MIT license does not grant rights to third-party brands or user-supplied
media.

## `shared/skills/meta-ad-builder/`

The 18 tracked files in this group at audit start are project code, not a
vendor import. The first ten were published by Caleb Kruse / Kruse Media LLC
under MIT in
[`krusemediallc/arcads-claude-code` commit `0180f57`](https://github.com/krusemediallc/arcads-claude-code/commit/0180f57a688cd82140ea667a9a5a67d497b0fb1e).
The current repository imported that public source, then modified six files and
added eight campaign, destination, status, fixture, and test files during
private development (the public repository ships as a clean-history snapshot,
so that change set is not a resolvable public commit). Subsequent local
refactoring stays within the same project-authored lineage.

The documentation describes public Meta Marketing API contracts and uses
synthetic example identifiers. No Meta SDK source, access tokens, downloaded ad
media, or other vendor code is included in this group.

## Excluded vendor-derived file

The one `shared/` file whose redistribution rights could not be established is:

`shared/skills/gemini-omni-flash/prompting/guide.md`

Its history explicitly says it was scraped from Google DeepMind pages, and a
comparison confirmed substantial verbatim text. No open redistribution license
was found. It is excluded from the release index and retained only as an
ignored local file. See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) for the
source links and decision.

## Local operational material

`logs/arcads-api.jsonl` and ignored media/output directories are operator data,
not release source. They remain local and are excluded from Git. The only
tracked JSONL after that exclusion is a synthetic test fixture:
`skills/meta-performance-loop/tests/fixtures/lineage.jsonl`.
