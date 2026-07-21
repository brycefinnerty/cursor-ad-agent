#!/bin/bash
# Generate per-beat ElevenLabs VO clips. ONE call per visual beat so timing
# can snap precisely to each cut (see the "no dead space" SOP in the guide).
#
# Reads jobs from STDIN:
#   <slot>::<text>
#
# Writes mp3s to $RUN_DIR/vo-beats/<slot>.mp3 and reports duration.
#
# Notes:
# - Spell acronyms with periods: "A.I." reads as fluid letters; "A I" reads as
#   two separated letters with a noticeable gap.
# - Default voice is Brian (warm conversational American male, ~30s).
#   Override with ELEVENLABS_VOICE_ID for a different voice.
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

VOICE_ID="${ELEVENLABS_VOICE_ID:-nPczCjzI2devNBz1zQrb}"   # Brian
MODEL="${ELEVENLABS_MODEL:-eleven_multilingual_v2}"
OUT="$RUN_DIR/vo-beats"
mkdir -p "$OUT"

while IFS=$'\n' read -r line; do
  [[ -z "$line" || "$line" =~ ^# ]] && continue
  slot="${line%%::*}"
  text="${line#*::}"
  body=$(jq -n --arg t "$text" --arg m "$MODEL" \
    '{text:$t, model_id:$m, voice_settings:{stability:0.5, similarity_boost:0.78, style:0.6, use_speaker_boost:true}}')
  curl -sS -X POST "https://api.elevenlabs.io/v1/text-to-speech/$VOICE_ID?output_format=mp3_44100_128" \
    -H "xi-api-key: $ELEVENLABS_API_KEY" \
    -H "Content-Type: application/json" \
    -d "$body" -o "$OUT/$slot.mp3"
  dur=$(ffprobe -v error -show_entries format=duration -of csv=p=0 "$OUT/$slot.mp3")
  echo "[$slot] ${dur}s — $text"
done
