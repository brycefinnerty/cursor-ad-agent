#!/usr/bin/env bash
# Copies canonical skills into the Cursor skills path.
# Called automatically by scripts/setup.sh.
# Run manually after editing any file under skills/ (or shared/skills/).
#
# By default, only REST/local skills are exposed. Arcads MCP skills are kept in
# the canonical tree but require an Arcads MCP server configured in Cursor:
#   ./scripts/sync-skill.sh --include-mcp
#
# Sources, in order:
#   skills/         — API-specific skills authored in this repo
#   shared/skills/  — skills propagated from gen-ai-core/content/ (only those
#                     carrying a SKILL.md are registered; prompting-only shared
#                     content folders are skipped)
#
# Resolves project root robustly so it works whether invoked as `scripts/sync-skill.sh`
# (the legacy location) or `shared/scripts/sync-skill.sh` (the propagated copy).
set -euo pipefail

INCLUDE_MCP=0
for arg in "$@"; do
  case "$arg" in
    --include-mcp)
      INCLUDE_MCP=1
      ;;
    -h|--help)
      echo "Usage: ./scripts/sync-skill.sh [--include-mcp]"
      echo "  --include-mcp  Also expose Arcads MCP skills in Cursor."
      exit 0
      ;;
    *)
      echo "Unknown option: $arg" >&2
      exit 2
      ;;
  esac
done

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# If we landed inside shared/, the actual project root is one level up.
if [[ "$(basename "$ROOT")" == "shared" ]]; then
  ROOT="$(dirname "$ROOT")"
fi

DEST_ROOT="$ROOT/.cursor/skills"
STAGE="$ROOT/.cursor/.skills-stage.$$"
BACKUP="$ROOT/.cursor/.skills-backup.$$"
SYNCED=0

cleanup() {
  if [[ -n "${STAGE:-}" && -d "$STAGE" ]]; then
    rm -rf "$STAGE"
  fi
  if [[ -n "${BACKUP:-}" && -d "$BACKUP" ]]; then
    if [[ ! -d "$DEST_ROOT" ]]; then
      mv "$BACKUP" "$DEST_ROOT"
    else
      rm -rf "$BACKUP"
    fi
  fi
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

mkdir -p "$ROOT/.cursor"
rm -rf "$STAGE" "$BACKUP"
mkdir -p "$STAGE"

# Register every top-level directory under $1 that contains a SKILL.md.
sync_skills_from() {
  local src_dir="$1"
  [[ -d "$src_dir" ]] || return 0
  for skill_path in "$src_dir"/*/; do
    [[ -d "$skill_path" ]] || continue
    local skill_name dest src_rel ignored_path relative_path
    skill_name=$(basename "$skill_path")
    if [[ ! -f "$skill_path/SKILL.md" ]]; then
      continue
    fi
    if [[ "$INCLUDE_MCP" -eq 0 ]] && {
      [[ "$skill_name" == "arcads-mcp" ]] || [[ "$skill_name" == *-arcads-mcp ]];
    }; then
      echo "Skipped $skill_name (run with --include-mcp after configuring Arcads MCP)"
      continue
    fi
    dest="$STAGE/$skill_name"
    cp -R "$skill_path" "$dest"
    # Local one-off scripts, outputs, caches, and secrets are intentionally
    # gitignored. Do not leak those machine-specific files into Cursor's
    # discoverable skill mirror.
    if git -C "$ROOT" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
      src_rel="${skill_path#"$ROOT/"}"
      while IFS= read -r -d '' ignored_path; do
        relative_path="${ignored_path#"$src_rel"}"
        if [[ "$relative_path" != "$ignored_path" && -n "$relative_path" ]]; then
          rm -rf "$dest/$relative_path"
        fi
      done < <(
        git -C "$ROOT" ls-files -z --others --ignored --exclude-standard -- "$src_rel"
      )
    fi
    echo "Synced $skill_name skill to .cursor/skills"
    SYNCED=$((SYNCED + 1))
  done
}

if [[ ! -d "$ROOT/skills" ]]; then
  echo "Expected $ROOT/skills — aborting." >&2
  exit 1
fi

sync_skills_from "$ROOT/skills"
sync_skills_from "$ROOT/shared/skills"

# Replace the generated mirror only after every copy succeeds. This also prunes
# removed/renamed skills so Claude-era orphans cannot remain discoverable.
if [[ -d "$DEST_ROOT" ]]; then
  mv "$DEST_ROOT" "$BACKUP"
fi
if ! mv "$STAGE" "$DEST_ROOT"; then
  echo "Could not replace $DEST_ROOT; restoring the previous mirror." >&2
  if [[ -d "$BACKUP" ]]; then
    mv "$BACKUP" "$DEST_ROOT"
  fi
  exit 1
fi
STAGE=""
rm -rf "$BACKUP"
BACKUP=""

echo "Cursor skill sync complete: $SYNCED skills$(
  if [[ "$INCLUDE_MCP" -eq 1 ]]; then
    printf ' (including Arcads MCP)'
  else
    printf ' (REST/local default)'
  fi
)."
