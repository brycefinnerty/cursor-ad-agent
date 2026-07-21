#!/usr/bin/env bash
# Run every credential-free release gate used by public CI.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

# Tests must remain unable to reach live Arcads/Meta endpoints even when the
# caller's shell has credentials or proxy bypasses configured.
unset \
  ARCADS_API_KEY \
  ARCADS_BASIC_AUTH \
  ARCADS_CLIENT_ID \
  ARCADS_BASE_URL \
  META_ACCESS_TOKEN \
  META_AD_ACCOUNT_ID \
  META_APP_SECRET \
  META_IG_USER_ID \
  META_PAGE_ID \
  META_PIXEL_ID || true
OFFLINE_PROXY="http://127.0.0.1:9"
export ALL_PROXY="$OFFLINE_PROXY"
export HTTP_PROXY="$OFFLINE_PROXY"
export HTTPS_PROXY="$OFFLINE_PROXY"
export all_proxy="$OFFLINE_PROXY"
export http_proxy="$OFFLINE_PROXY"
export https_proxy="$OFFLINE_PROXY"
export NO_PROXY="127.0.0.1,localhost"
export no_proxy="$NO_PROXY"
export PYTHONDONTWRITEBYTECODE=1

printf '\n== Sync default Cursor skills ==\n'
./scripts/sync-skill.sh

default_skill_count=0
for skill in "$ROOT"/.cursor/skills/*/SKILL.md; do
  [[ -f "$skill" ]] || continue
  default_skill_count=$((default_skill_count + 1))
done
if [[ "$default_skill_count" -ne 10 ]]; then
  printf 'Expected exactly 10 default REST/local skills; found %d.\n' \
    "$default_skill_count" >&2
  exit 1
fi
printf 'Default REST/local skills: %d\n' "$default_skill_count"

printf '\n== Cursor public-clone readiness ==\n'
./scripts/check-cursor-setup.sh --public-clone

printf '\n== Public repository checks ==\n'
python3 scripts/public_repo_checks.py

if git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  printf '\n== Git whitespace check ==\n'
  git diff --check
  printf 'Git whitespace check: PASS\n'
fi

printf '\n== Six offline unittest suites ==\n'
suite_specs=(
  "repository scripts|scripts/tests"
  "orchestrator|skills/ad-agent-orchestrator/tests"
  "competitor research|skills/competitor-ad-research/tests"
  "human ad copy|skills/human-ad-copy/tests"
  "Meta ad builder|shared/skills/meta-ad-builder/tests"
  "performance loop|skills/meta-performance-loop/tests"
)
total_tests=0
suite_count=0
for spec in "${suite_specs[@]}"; do
  label="${spec%%|*}"
  test_directory="${spec#*|}"
  if output="$(
    python3 -m unittest discover \
      -s "$test_directory" \
      -p 'test_*.py' \
      -q 2>&1
  )"; then
    test_count="$(
      printf '%s\n' "$output" |
        awk '$1 == "Ran" && $2 ~ /^[0-9]+$/ { print $2; exit }'
    )"
    if [[ -z "$test_count" ]]; then
      printf '%s: unittest output did not contain a test total.\n' "$label" >&2
      printf '%s\n' "$output" >&2
      exit 1
    fi
    printf '  PASS %-22s %3d tests\n' "$label" "$test_count"
    total_tests=$((total_tests + test_count))
    suite_count=$((suite_count + 1))
  else
    printf '  FAIL %s\n' "$label" >&2
    printf '%s\n' "$output" >&2
    exit 1
  fi
done

if [[ "$suite_count" -ne 6 ]]; then
  printf 'Expected six unittest suites; ran %d.\n' "$suite_count" >&2
  exit 1
fi

printf 'Offline unittest total: %d tests across %d suites\n' \
  "$total_tests" "$suite_count"
printf '\nRelease checks: PASS\n'
