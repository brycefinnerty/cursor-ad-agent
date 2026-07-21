#!/usr/bin/env bash
# Verify that a clone is ready for Cursor without creating paid API assets.
set -u

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
INCLUDE_MCP=0
CHECK_API=0
PUBLIC_CLONE=0
FAILURES=0
WARNINGS=0

usage() {
  cat <<'EOF'
Usage: ./scripts/check-cursor-setup.sh [--check-api] [--include-mcp] [--public-clone]

  --check-api     Verify Arcads auth with the read-only GET /v1/products route.
  --include-mcp   Expect optional Arcads MCP skills in .cursor/skills.
  --public-clone  Allow local-only .env and MASTER_CONTEXT.md to be absent.
EOF
}

for arg in "$@"; do
  case "$arg" in
    --check-api)
      CHECK_API=1
      ;;
    --include-mcp)
      INCLUDE_MCP=1
      ;;
    --public-clone)
      PUBLIC_CLONE=1
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown option: $arg" >&2
      usage >&2
      exit 2
      ;;
  esac
done

pass() {
  printf '  ✓ %s\n' "$1"
}

fail() {
  printf '  ✗ %s\n' "$1" >&2
  FAILURES=$((FAILURES + 1))
}

warn() {
  printf '  ! %s\n' "$1" >&2
  WARNINGS=$((WARNINGS + 1))
}

note() {
  printf '  i %s\n' "$1"
}

is_mcp_skill() {
  local name="$1"
  [[ "$name" == "arcads-mcp" || "$name" == *-arcads-mcp ]]
}

source_for_skill() {
  local name="$1"
  if [[ -f "$ROOT/skills/$name/SKILL.md" ]]; then
    printf '%s\n' "$ROOT/skills/$name"
  elif [[ -f "$ROOT/shared/skills/$name/SKILL.md" ]]; then
    printf '%s\n' "$ROOT/shared/skills/$name"
  else
    return 1
  fi
}

skill_is_expected() {
  local name="$1"
  local source
  source="$(source_for_skill "$name" 2>/dev/null)" || return 1
  [[ -n "$source" ]] || return 1
  if [[ "$INCLUDE_MCP" -eq 0 ]] && is_mcp_skill "$name"; then
    return 1
  fi
  return 0
}

skill_mirror_matches() {
  local source="$1"
  local destination="$2"
  local source_rel file relative source_file destination_file repository_path

  if ! git -C "$ROOT" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    diff -qr "$source" "$destination" >/dev/null 2>&1
    return $?
  fi

  source_rel="${source#"$ROOT/"}"
  while IFS= read -r -d '' file; do
    relative="${file#"$source_rel"/}"
    [[ "$relative" != "$file" ]] || continue
    source_file="$ROOT/$file"
    destination_file="$destination/$relative"
    [[ -e "$destination_file" ]] || return 1
    if [[ -f "$source_file" ]] && ! cmp -s "$source_file" "$destination_file"; then
      return 1
    fi
    if [[ -x "$source_file" && ! -x "$destination_file" ]] || \
        [[ ! -x "$source_file" && -x "$destination_file" ]]; then
      return 1
    fi
  done < <(
    git -C "$ROOT" ls-files -z --cached --others --exclude-standard -- "$source_rel/"
  )

  # Reverse check: reject stale or gitignored files that exist only in the
  # generated destination.
  while IFS= read -r -d '' destination_file; do
    relative="${destination_file#"$destination"/}"
    source_file="$source/$relative"
    [[ -e "$source_file" ]] || return 1
    repository_path="${source_file#"$ROOT/"}"
    if git -C "$ROOT" check-ignore -q -- "$repository_path"; then
      return 1
    fi
  done < <(find "$destination" \( -type f -o -type l \) -print0)

  return 0
}

env_has_configured_credentials() {
  local env_file="$1"
  local line value
  [[ -f "$env_file" ]] || return 1
  while IFS= read -r line || [[ -n "$line" ]]; do
    case "$line" in
      ARCADS_BASIC_AUTH=*)
        value="${line#*=}"
        value="${value#"${value%%[![:space:]]*}"}"
        value="${value%"${value##*[![:space:]]}"}"
        [[ -n "$value" && "$value" != "''" && "$value" != '""' &&
          "$value" != *your_base64_encoded_credentials_here* ]] && return 0
        ;;
      ARCADS_API_KEY=*)
        value="${line#*=}"
        value="${value#"${value%%[![:space:]]*}"}"
        value="${value%"${value##*[![:space:]]}"}"
        [[ -n "$value" && "$value" != "''" && "$value" != '""' &&
          "$value" != *your_key_here* ]] && return 0
        ;;
    esac
  done < "$env_file"
  return 1
}

printf '\nCursor readiness check\n'
printf 'Repository: %s\n\n' "$ROOT"

printf 'Core files\n'
for required in \
  AGENTS.md \
  README.md \
  .env.example \
  MASTER_CONTEXT.template.md \
  .cursor/rules/project-context.mdc \
  skills/arcads-external-api/SKILL.md \
  skills/ad-agent-orchestrator/SKILL.md \
  skills/competitor-ad-research/SKILL.md \
  skills/human-ad-copy/SKILL.md \
  skills/meta-performance-loop/SKILL.md \
  scripts/lib/ad_agent_lineage.py \
  scripts/lib/meta_graph.py \
  skills/chatgpt-image-ad/scripts/generate_image.py \
  skills/nano-banana-image-ad/scripts/generate_image.py \
  shared/skills/image-ad-prompting/OVERVIEW.md
do
  if [[ -e "$ROOT/$required" ]]; then
    pass "$required"
  else
    fail "missing $required"
  fi
done

if [[ -f "$ROOT/.env" ]]; then
  pass ".env exists"
  if ! env_has_configured_credentials "$ROOT/.env"; then
    if [[ "$CHECK_API" -eq 1 ]]; then
      fail ".env has no configured Arcads credentials"
    else
      warn ".env has placeholder credentials (offline workflows remain available)"
    fi
  elif git -C "$ROOT" check-ignore -q .env 2>/dev/null; then
    pass ".env is ignored by git"
  else
    fail ".env is not ignored by git"
  fi
else
  if [[ "$PUBLIC_CLONE" -eq 1 && "$CHECK_API" -eq 0 ]]; then
    warn "missing local-only .env (expected in a fresh public clone)"
  else
    fail "missing .env — run ./scripts/setup.sh"
  fi
fi

if [[ -f "$ROOT/MASTER_CONTEXT.md" ]]; then
  pass "MASTER_CONTEXT.md exists"
elif [[ "$PUBLIC_CLONE" -eq 1 ]]; then
  warn "missing local-only MASTER_CONTEXT.md (expected in a fresh public clone)"
else
  fail "missing MASTER_CONTEXT.md — run ./scripts/setup.sh"
fi

printf '\nRequired runtimes\n'
for tool in bash curl git python3; do
  if command -v "$tool" >/dev/null 2>&1; then
    pass "$tool: $(command -v "$tool")"
  else
    fail "$tool is not installed"
  fi
done

if command -v python3 >/dev/null 2>&1; then
  python_version="$(python3 -c 'import sys; print(".".join(map(str, sys.version_info[:3])))' 2>/dev/null || true)"
  if python3 -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)' 2>/dev/null; then
    pass "Python $python_version (3.9+)"
  else
    fail "Python $python_version is too old; install Python 3.9+"
  fi
fi

printf '\nCursor skill mirror\n'
expected_count=0
for source_root in "$ROOT/skills" "$ROOT/shared/skills"; do
  [[ -d "$source_root" ]] || continue
  for source in "$source_root"/*; do
    [[ -f "$source/SKILL.md" ]] || continue
    name="$(basename "$source")"
    if [[ "$INCLUDE_MCP" -eq 0 ]] && is_mcp_skill "$name"; then
      continue
    fi
    expected_count=$((expected_count + 1))
    destination="$ROOT/.cursor/skills/$name"
    if [[ ! -f "$destination/SKILL.md" ]]; then
      fail "missing synced skill: $name"
    elif skill_mirror_matches "$source" "$destination"; then
      pass "$name is synced"
    else
      fail "$name mirror is stale — run ./scripts/sync-skill.sh$(
        [[ "$INCLUDE_MCP" -eq 1 ]] && printf ' --include-mcp'
      )"
    fi
  done
done

actual_count=0
if [[ -d "$ROOT/.cursor/skills" ]]; then
  for destination in "$ROOT/.cursor/skills"/*; do
    [[ -d "$destination" ]] || continue
    actual_count=$((actual_count + 1))
    name="$(basename "$destination")"
    if ! skill_is_expected "$name"; then
      fail "orphan/unexpected Cursor skill: $name"
    fi
  done
fi
if [[ "$actual_count" -eq "$expected_count" ]]; then
  pass "skill count: $actual_count"
else
  fail "skill count is $actual_count; expected $expected_count"
fi

printf '\nScript contracts\n'
for executable in \
  scripts/setup.sh \
  scripts/sync-skill.sh \
  scripts/check-arcads-env.sh \
  scripts/check-cursor-setup.sh \
  shared/scripts/check-context.sh
do
  if [[ -x "$ROOT/$executable" ]]; then
    pass "$executable is executable"
  else
    fail "$executable is not executable"
  fi
done

for script in \
  scripts/setup.sh \
  scripts/sync-skill.sh \
  scripts/check-arcads-env.sh \
  scripts/check-cursor-setup.sh \
  shared/scripts/check-context.sh \
  shared/scripts/sync-skill.sh \
  skills/generate-youtube-thumbnail/scripts/generate-batch.sh
do
  if bash -n "$ROOT/$script"; then
    pass "$script syntax"
  else
    fail "$script has invalid Bash syntax"
  fi
done

if command -v python3 >/dev/null 2>&1; then
  chatgpt_output="$(python3 "$ROOT/skills/chatgpt-image-ad/scripts/generate_image.py" \
    --prompt test --aspect-ratio 16:9 --model nano-banana-2 2>&1)"
  chatgpt_status=$?
  if [[ "$chatgpt_status" -eq 0 ]]; then
    fail "ChatGPT Image model lock accepted the wrong model"
  elif [[ "$chatgpt_status" -eq 2 && "$chatgpt_output" == *"brand contract violation"* ]]; then
    pass "ChatGPT Image model lock"
  else
    fail "ChatGPT Image generator did not reach its argument contract"
  fi

  nano_output="$(python3 "$ROOT/skills/nano-banana-image-ad/scripts/generate_image.py" \
    --prompt test --aspect-ratio 1:1 --model gpt-image-2 2>&1)"
  nano_status=$?
  if [[ "$nano_status" -eq 0 ]]; then
    fail "Nano Banana model lock accepted the wrong model"
  elif [[ "$nano_status" -eq 2 && "$nano_output" == *"invalid choice"* ]]; then
    pass "Nano Banana model lock"
  else
    fail "Nano Banana generator did not reach its argument contract"
  fi
fi

printf '\nAd-agent integration CLIs\n'
if command -v python3 >/dev/null 2>&1; then
  for cli in \
    "scripts/lib/ad_agent_lineage.py" \
    "scripts/lib/meta_graph.py" \
    "skills/ad-agent-orchestrator/scripts/gate_receipt.py" \
    "skills/competitor-ad-research/scripts/research_competitors.py" \
    "skills/competitor-ad-research/scripts/extract_creatives.py" \
    "skills/competitor-ad-research/scripts/rank_competitors.py" \
    "skills/human-ad-copy/scripts/validate_copy.py" \
    "shared/skills/meta-ad-builder/scripts/deploy-ad.py" \
    "shared/skills/meta-ad-builder/scripts/list-meta-destinations.py" \
    "shared/skills/meta-ad-builder/scripts/create-campaign-structure.py" \
    "shared/skills/meta-ad-builder/scripts/set-entity-status.py" \
    "skills/meta-performance-loop/scripts/poll_meta_performance.py"
  do
    if [[ ! -f "$ROOT/$cli" ]]; then
      fail "missing $cli"
      continue
    fi
    if python3 "$ROOT/$cli" --help >/dev/null 2>&1; then
      pass "$cli --help"
    else
      fail "$cli --help failed"
    fi
  done
fi

if command -v python3 >/dev/null 2>&1; then
  python3 -c 'import selenium' >/dev/null 2>&1 \
    && pass "Selenium available (optional competitor creative extraction)" \
    || warn "Selenium missing (optional — only needed for competitor creative downloads)"
fi

if [[ -f "$ROOT/.agents/skills/remotion-to-hyperframes/scripts/render_diff.sh" ]]; then
  for helper in \
    .agents/skills/remotion-to-hyperframes/scripts/render_diff.sh \
    .agents/skills/remotion-to-hyperframes/scripts/frame_strip.sh
  do
    if [[ -x "$ROOT/$helper" ]]; then
      pass "$helper is executable"
    else
      fail "$helper is not executable"
    fi
  done
fi

printf '\nOptional workflow dependencies\n'
for tool in ffmpeg ffprobe jq node npx bc; do
  if command -v "$tool" >/dev/null 2>&1; then
    pass "$tool available"
  else
    warn "$tool missing (only required by matching media workflows)"
  fi
done

if command -v python3 >/dev/null 2>&1; then
  python3 -c 'import PIL' >/dev/null 2>&1 \
    && pass "Pillow available" \
    || warn "Pillow missing (needed for thumbnail reference preparation)"
  python3 -c 'import requests, dotenv' >/dev/null 2>&1 \
    && pass "Meta ad-builder Python dependencies available" \
    || warn "Meta ad-builder dependencies missing (install its requirements when needed)"
  if command -v whisper-cli >/dev/null 2>&1 || \
      command -v whisper >/dev/null 2>&1 || \
      python3 -c 'import whisper' >/dev/null 2>&1; then
    pass "Whisper transcription runtime available"
  elif command -v npx >/dev/null 2>&1; then
    pass "Whisper available through npx hyperframes (model downloads on first use)"
  else
    warn "Whisper missing (needed for local transcription/caption workflows)"
  fi
fi

if [[ "$INCLUDE_MCP" -eq 1 ]]; then
  note "Confirm Arcads is connected in Cursor Settings > MCP; shell checks cannot inspect global Cursor MCP connections"
fi

if [[ "$CHECK_API" -eq 1 ]]; then
  printf '\nArcads read-only connectivity\n'
  if "$ROOT/scripts/check-arcads-env.sh"; then
    pass "Arcads API auth"
  else
    fail "Arcads API auth"
  fi
fi

printf '\nResult: '
if [[ "$FAILURES" -eq 0 ]]; then
  printf 'READY'
  if [[ "$WARNINGS" -gt 0 ]]; then
    printf ' (%d optional warning%s)' "$WARNINGS" "$(
      [[ "$WARNINGS" -eq 1 ]] || printf 's'
    )"
  fi
  printf '\n'
  exit 0
fi

printf 'NOT READY (%d failure%s, %d warning%s)\n' \
  "$FAILURES" "$([[ "$FAILURES" -eq 1 ]] || printf 's')" \
  "$WARNINGS" "$([[ "$WARNINGS" -eq 1 ]] || printf 's')" >&2
exit 1
