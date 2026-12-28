#!/usr/bin/env bash
# Run ONE video's analyze (reasoning) step inside the egress-allowlisted sandbox.
# Called by serve.py when KEDU_CONTAINED=1, once the host-side download has produced
# data/<id>/frames.  Idempotently ensures the images, networks, and a long-lived
# gateway exist (the gateway is shared across drops and auto-restarts), then runs the
# contained analyze. concepts.json flows back to the mounted volume for the host to
# persist — the reasoner reaches only openrouter.ai:443 or opencode.ai:443, everything else is denied+logged.
#
# Usage: analyze-contained.sh VIDEO_ID [LIMIT]
set -euo pipefail
cd "$(dirname "$0")/../.."
source deploy/containment/common.sh

VID="${1:?usage: analyze-contained.sh VIDEO_ID [LIMIT]}"
LIMIT="${2:-12}"
require_video_id "$VID"
require_limit "$LIMIT"
SB=kedu-analyze-sandbox; GW_IMG=kedu-egress-gw; GW=kedu-gw
NET_INT=kedu-internal; NET_EXT=kedu-egress

KEY="${OPENROUTER_API_KEY:-$(grep -E '^OPENROUTER_API_KEY=' .env | cut -d= -f2- || true)}"
MODEL="${OPENROUTER_MODEL:-$(grep -E '^OPENROUTER_MODEL=' .env | cut -d= -f2- || true)}"; MODEL="${MODEL:-nvidia/nemotron-3.5-super-vl:free}"
OPENCODE_KEY="${OPENCODE_API_KEY:-${OPENCODE_API_KEY_SHARED:-}}"
if [ -z "$OPENCODE_KEY" ]; then
  OPENCODE_KEY="$(grep -E '^OPENCODE_API_KEY=' .env | cut -d= -f2- || true)"
  [ -n "$OPENCODE_KEY" ] || OPENCODE_KEY="$(grep -E '^OPENCODE_API_KEY_SHARED=' .env | cut -d= -f2- || true)"
fi
OPENCODE_MODEL_VAL="${OPENCODE_MODEL:-$(grep -E '^OPENCODE_MODEL=' .env | cut -d= -f2- || true)}"
OPENCODE_FALLBACK_VAL="${OPENCODE_FALLBACK_MODELS:-$(grep -E '^OPENCODE_FALLBACK_MODELS=' .env | cut -d= -f2- || true)}"
BF16_KEY="${BF16_API_KEY:-$(grep -E '^BF16_API_KEY=' .env | cut -d= -f2- || true)}"
BF16_MODEL_VAL="${BF16_MODEL:-$(grep -E '^BF16_MODEL=' .env | cut -d= -f2- || true)}"
BF16_FALLBACK_VAL="${BF16_FALLBACK_MODELS:-$(grep -E '^BF16_FALLBACK_MODELS=' .env | cut -d= -f2- || true)}"
[ -n "${KEY:-}" ] || [ -n "${OPENCODE_KEY:-}" ] || [ -n "${BF16_KEY:-}" ] || { echo "analyze-contained: no BF16_API_KEY, OPENCODE_API_KEY(_SHARED) or OPENROUTER_API_KEY" >&2; exit 1; }

build_image "$SB" deploy/containment/Dockerfile.analyze
build_image "$GW_IMG" deploy/containment/Dockerfile.egress

# networks: internal (no internet) + egress (internet, gateway only)
docker network create --internal "$NET_INT" >/dev/null 2>&1 || true
docker network create "$NET_EXT"            >/dev/null 2>&1 || true
require_internal_network "$NET_INT"   # a pre-existing non-internal network would defeat isolation

# long-lived, auto-restarting gateway shared across drops
GW_ID="$(docker image inspect --format '{{.Id}}' "$GW_IMG")"
if [ "$(docker inspect --format '{{.State.Status}} {{.Image}}' "$GW" 2>/dev/null || true)" != "running $GW_ID" ]; then
  docker rm -f "$GW" >/dev/null 2>&1 || true
  docker run -d --restart unless-stopped --name "$GW" \
    --security-opt no-new-privileges --network "$NET_INT" "$GW_IMG" >/dev/null
fi
wait_gateway_running "$GW"
# reattach every run: a recreated egress network or a failed first connect self-heals
docker network connect "$NET_EXT" "$GW" 2>/dev/null || true

# the contained reasoning run — only inference keys cross in, egress via gateway only
exec docker run --rm --network "$NET_INT" \
  --user "$(id -u):$(id -g)" --cap-drop ALL --security-opt no-new-privileges \
  -e HTTPS_PROXY="http://$GW:3128" -e https_proxy="http://$GW:3128" \
  -e HTTP_PROXY="http://$GW:3128"  -e http_proxy="http://$GW:3128" \
  -e KEDU_ALLOW_CLOUD=1 -e OPENROUTER_API_KEY="$KEY" -e OPENROUTER_MODEL="$MODEL" \
  -e OPENCODE_API_KEY="$OPENCODE_KEY" -e OPENCODE_MODEL="$OPENCODE_MODEL_VAL" \
  -e OPENCODE_FALLBACK_MODELS="$OPENCODE_FALLBACK_VAL" \
  -e BF16_API_KEY="$BF16_KEY" -e BF16_MODEL="$BF16_MODEL_VAL" \
  -e BF16_FALLBACK_MODELS="$BF16_FALLBACK_VAL" \
  -v "$PWD/data/$VID:/sandbox/data/$VID" \
  "$SB" --backend openrouter --data /sandbox/data --video "$VID" --limit "$LIMIT"
