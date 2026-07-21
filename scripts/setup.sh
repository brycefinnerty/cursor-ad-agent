#!/usr/bin/env bash
# First-run setup for the Arcads skill pack.
# Creates .env, MASTER_CONTEXT.md, syncs skills, and verifies API connectivity.
set -euo pipefail
umask 077
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
ENV_TMP=""

cleanup_env_tmp() {
  if [[ -n "${ENV_TMP:-}" && -f "$ENV_TMP" ]]; then
    rm -f "$ENV_TMP"
  fi
}
trap cleanup_env_tmp EXIT

echo "=== Arcads Skill Pack Setup ==="
echo ""

BASE_URL="${ARCADS_BASE_URL:-https://external-api.arcads.ai}"

# Returns 0 if the given Basic auth header works against /v1/products, else non-zero.
validate_auth() {
  local header="$1"
  local code
  code="$(curl -sS -o /dev/null -w "%{http_code}" \
    -H "Authorization: $header" "$BASE_URL/v1/products" || echo "000")"
  [[ "$code" == "200" ]]
}

# Mask all but the last 4 chars of a secret for display.
mask_secret() {
  local s="$1"
  local n=${#s}
  if (( n <= 4 )); then
    printf '****'
  else
    printf '%s%s' "$(printf '%*s' $((n-4)) '' | tr ' ' '*')" "${s: -4}"
  fi
}

has_configured_credentials() {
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

write_basic_auth() {
  local value="$1"
  local line
  local replaced=0

  ENV_TMP="$(mktemp "$ROOT/.env.tmp.XXXXXX")"
  while IFS= read -r line || [[ -n "$line" ]]; do
    if [[ "$line" == ARCADS_BASIC_AUTH=* ]]; then
      printf "ARCADS_BASIC_AUTH='%s'\n" "$value"
      replaced=1
    else
      printf '%s\n' "$line"
    fi
  done < "$ROOT/.env" > "$ENV_TMP"

  if [[ "$replaced" -eq 0 ]]; then
    printf "\nARCADS_BASIC_AUTH='%s'\n" "$value" >> "$ENV_TMP"
  fi
  chmod 600 "$ENV_TMP"
  mv "$ENV_TMP" "$ROOT/.env"
  ENV_TMP=""
}

# ── Step 1: .env ──────────────────────────────────────────────────────────────
if [[ ! -f "$ROOT/.env" ]]; then
  cp "$ROOT/.env.example" "$ROOT/.env"
  echo "Created .env from template."
  needs_key=1
elif ! has_configured_credentials "$ROOT/.env"; then
  echo ".env exists but still has placeholder credentials."
  needs_key=1
else
  echo ".env already exists with credentials — skipping prompt."
  needs_key=0
fi
chmod 600 "$ROOT/.env" 2>/dev/null || true

if [[ "$needs_key" == "1" ]]; then
  echo ""
  echo "Need an Arcads account first? Sign up here: https://arcads.ai/?via=Cursor"
  echo "Then go to https://app.arcads.ai/settings/api and copy EITHER:"
  echo "  • the Basic auth header (e.g. 'Basic <base64-encoded-credentials>'), OR"
  echo "  • the raw API key (we'll build the header for you)"
  echo ""

  attempts=0
  while (( attempts < 3 )); do
    attempts=$((attempts + 1))
    # -s hides input so the key never echoes or lands in scrollback.
    printf "Paste your Basic header or raw API key (input hidden, Enter to skip): "
    read -rs input
    printf "\n"

    if [[ -z "$input" ]]; then
      echo "Skipped — edit .env manually before using the skill."
      break
    fi

    # Try several interpretations of the input, validate each, use whichever works.
    candidates=()
    if [[ "$input" == Basic\ * ]]; then
      # Pasted with "Basic " prefix — try as-is, then strip and re-base64 in case
      # it's a raw key the user accidentally prepended "Basic " to.
      candidates+=("$input")
      stripped="${input#Basic }"
      candidates+=("Basic $(printf '%s:' "$stripped" | base64 | tr -d '\n')")
    else
      # No prefix. Could be (a) base64-encoded credentials already, or
      # (b) the raw API key. Try both.
      candidates+=("Basic $input")
      candidates+=("Basic $(printf '%s:' "$input" | base64 | tr -d '\n')")
    fi

    basic_auth=""
    echo "Validating against $BASE_URL/v1/products ..."
    for candidate in "${candidates[@]}"; do
      if validate_auth "$candidate"; then
        basic_auth="$candidate"
        break
      fi
    done

    if [[ -n "$basic_auth" ]]; then
      # Persist only the validated, encoded header. Its base64 alphabet is safe
      # inside single quotes, and the raw key is not persisted separately.
      write_basic_auth "$basic_auth"
      echo "✓ Valid. Saved to .env as $(mask_secret "$basic_auth")"
      unset input basic_auth candidates candidate
      break
    else
      echo "✗ Invalid credentials (Arcads rejected both header and raw-key interpretations). Attempts left: $((3 - attempts))"
      unset input basic_auth candidates candidate
    fi
  done
fi

echo ""

# ── Step 2: MASTER_CONTEXT.md ────────────────────────────────────────────────
if [[ ! -f "$ROOT/MASTER_CONTEXT.md" ]]; then
  cp "$ROOT/MASTER_CONTEXT.template.md" "$ROOT/MASTER_CONTEXT.md"
  echo "Created MASTER_CONTEXT.md from template."
  echo "The agent will help you fill in credit costs and product info on first use."
else
  echo "MASTER_CONTEXT.md already exists — skipping."
fi

echo ""

# ── Step 3: Sync skills to .cursor/ ─────────────────────────────────────────
"$ROOT/scripts/sync-skill.sh"

echo ""

# ── Step 4: Verify API connectivity ──────────────────────────────────────────
if ! has_configured_credentials "$ROOT/.env"; then
  echo "Credentials not yet set in .env — skipping connectivity check."
  echo "Run ./scripts/check-arcads-env.sh after adding your credentials."
else
  "$ROOT/scripts/check-arcads-env.sh"
fi

echo ""

# ── Step 5: Verify Cursor readiness ──────────────────────────────────────────
if ! "$ROOT/scripts/check-cursor-setup.sh"; then
  echo ""
  echo "Setup is incomplete. Fix the failed checks above, then run this script again." >&2
  exit 1
fi

echo ""
echo "Setup complete. Open this folder in Cursor to start."
