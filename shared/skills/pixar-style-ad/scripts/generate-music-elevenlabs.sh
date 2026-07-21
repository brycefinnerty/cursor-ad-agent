#!/bin/bash
# Compose a background music bed via ElevenLabs Music API.
# Tune the prompt to your audience, not generic descriptors. "Modern lo-fi
# electronic, the kind of track a 30-year-old tech founder plays in their
# AirPods while running Meta ads at 2am" produces a better result than
# "uplifting indie acoustic".
#
# Usage: ./generate-music-elevenlabs.sh "<prompt>" <length-ms>
# Example: ./generate-music-elevenlabs.sh "Modern lo-fi electronic..." 45000
set -euo pipefail

# Load credentials from the first existing candidate: $ENV_FILE, $RUN_DIR/.env,
# then the repo-root .env (the location scripts/setup.sh configures).
_repo_root="$(git rev-parse --show-toplevel 2>/dev/null || { cd "$(dirname "${BASH_SOURCE[0]}")/../../../.." 2>/dev/null && pwd; })"
_env_loaded=""
for _env_candidate in "${ENV_FILE:-}" "${RUN_DIR:-}/.env" "${_repo_root:+$_repo_root/.env}"; do
  if [ -n "$_env_candidate" ] && [ -f "$_env_candidate" ]; then
    set -a; source "$_env_candidate"; set +a; _env_loaded="$_env_candidate"; break
  fi
done
if [ -z "$_env_loaded" ]; then
  echo "No .env found (tried \$ENV_FILE, \$RUN_DIR/.env, and the repo-root .env). Run ./scripts/setup.sh or set ENV_FILE." >&2
  exit 1
fi

PROMPT="$1"
LENGTH_MS="${2:-45000}"
OUT="${OUT_FILE:-$RUN_DIR/music-bed.mp3}"

body=$(jq -n --arg p "$PROMPT" --argjson L "$LENGTH_MS" '{prompt:$p, music_length_ms:$L}')
curl -sS -X POST "https://api.elevenlabs.io/v1/music/compose" \
  -H "xi-api-key: $ELEVENLABS_API_KEY" \
  -H "Content-Type: application/json" \
  -d "$body" -o "$OUT" \
  -w "HTTP %{http_code} | %{size_download} bytes\n"

ffprobe -v error -show_entries format=duration "$OUT"
echo "wrote $OUT"
