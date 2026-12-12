#!/usr/bin/env bash
# Weekly user-perceived quality gate: Lighthouse budgets, axe serious/critical checks, and a
# short k6 read smoke. Builds the app and runs everything against a hermetic vite preview
# (serve.py + the /pub/config stub), so no proxy 502s leak into the browser console.
#
#   scripts/quality.sh [--lighthouse] [--axe] [--load]     default: all three
#
# Needs `uv sync` and `npm ci` in app/ and extension/ first. Not part of PR CI; see
# .github/workflows/quality.yml.
set -euo pipefail
cd "$(dirname "$0")/.."

PORT=${QUALITY_PORT:-5180}
API_PORT=8756
LIGHTHOUSE=0 AXE=0 LOAD=0
if [ $# -eq 0 ]; then LIGHTHOUSE=1 AXE=1 LOAD=1; fi
for arg in "$@"; do
  case "$arg" in
    --lighthouse) LIGHTHOUSE=1 ;;
    --axe) AXE=1 ;;
    --load) LOAD=1 ;;
    *) echo "usage: $0 [--lighthouse] [--axe] [--load]" >&2; exit 2 ;;
  esac
done

OUT=$(mktemp -d)
DIST="$OUT/dist"
PIDS=()
FAILED=0
cleanup() {
  for pid in "${PIDS[@]}"; do kill "$pid" 2>/dev/null || true; done
  wait 2>/dev/null || true
  rm -rf "$OUT"
}
trap cleanup EXIT

fail() { echo "quality: FAIL — $*" >&2; FAILED=1; }

K6_VERSION=2.4.0
# GitHub releases only, with a checksum: no extra action and one binary works on runners and
# developer machines. Cached under ~/.cache so repeat runs skip the download.
k6_binary() {
  if command -v k6 >/dev/null; then command -v k6; return 0; fi
  local os arch asset sha
  case "$(uname -s)" in
    Linux) os=linux ;;
    Darwin) os=macos ;;
    *) return 1 ;;
  esac
  case "$(uname -m)" in
    x86_64|amd64) arch=amd64 ;;
    arm64|aarch64) arch=arm64 ;;
    *) return 1 ;;
  esac
  case "$os-$arch" in
    linux-amd64)  asset=k6-v$K6_VERSION-linux-amd64.tar.gz;  sha=5a5ecf23529ccf93135bc7e5b0c1cd5126ecf5f2672e22eed1556a0ab74abb87 ;;
    linux-arm64)  asset=k6-v$K6_VERSION-linux-arm64.tar.gz;  sha=7bb415f59d81ad649a86f6da6b3e1bd2e4e64e84909deef13e9bca70608abccb ;;
    macos-amd64)  asset=k6-v$K6_VERSION-macos-amd64.zip;      sha=e4ab42bf4546fb13d54008dee1d018a37ff74f74536da27496c12cc1dfedfd59 ;;
    macos-arm64)  asset=k6-v$K6_VERSION-macos-arm64.zip;      sha=5715745adf4e5ebc92965b26b7785e54e685a370466448cb587b383330a24f20 ;;
    *) return 1 ;;
  esac
  local cache="${XDG_CACHE_HOME:-$HOME/.cache}/kedu-quality"
  local bin="$cache/k6-$K6_VERSION-$os-$arch"
  if [ ! -x "$bin" ]; then
    mkdir -p "$cache" || return 1
    local tmp; tmp=$(mktemp -d) || return 1
    curl -sSfL -o "$tmp/$asset" \
      "https://github.com/grafana/k6/releases/download/v$K6_VERSION/$asset" || return 1
    printf '%s  %s\n' "$sha" "$tmp/$asset" | (sha256sum -c - 2>/dev/null || shasum -a 256 -c -) \
      >/dev/null || return 1
    case "$asset" in
      *.zip) unzip -q -o "$tmp/$asset" -d "$tmp" ;;
      *.tar.gz) tar -xzf "$tmp/$asset" -C "$tmp" ;;
    esac
    local found; found=$(find "$tmp" -type f -name k6 -print -quit)
    [ -n "$found" ] || return 1
    mv "$found" "$bin"
    chmod +x "$bin"
    rm -rf "$tmp"
  fi
  [ -x "$bin" ] && echo "$bin"
}

(cd app && npx vite build --base / --outDir "$DIST" --emptyOutDir --logLevel warn)

# Reuse a healthy local API/agent (a dev run may already own the ports); in CI both are free.
if ! curl -sf -m 1 "http://127.0.0.1:$API_PORT/api/info" >/dev/null; then
  .venv/bin/python serve.py --backend vllm --port "$API_PORT" >"$OUT/serve.log" 2>&1 &
  PIDS+=($!)
fi
if ! curl -sf -m 1 http://127.0.0.1:8787/pub/config >/dev/null; then
  .venv/bin/python scripts/agent-stub.py >"$OUT/agent-stub.log" 2>&1 &
  PIDS+=($!)
fi
(cd app && exec node_modules/.bin/vite preview --outDir "$DIST" --port "$PORT" --strictPort) \
  >"$OUT/preview.log" 2>&1 &
PIDS+=($!)

for _ in $(seq 60); do
  curl -sf -m 2 "http://127.0.0.1:$API_PORT/api/info" >/dev/null \
    && curl -sf -m 2 "http://127.0.0.1:$PORT/" >/dev/null \
    && curl -sf -m 2 http://127.0.0.1:8787/pub/config >/dev/null && break
  sleep 1
done

BASE="http://127.0.0.1:$PORT"
export QUALITY_BASE_URL="$BASE"

if [ "$LIGHTHOUSE" = 1 ]; then
  if [ -z "${CHROME_PATH:-}" ]; then
    CHROME_PATH=$(cd extension && node -p "require('playwright-core').chromium.executablePath()")
    export CHROME_PATH
  fi
  LHCI="npx --yes @lhci/cli@0.16.1"
  $LHCI collect --config=scripts/quality/lighthouserc.js \
    || fail "Lighthouse collection"
  $LHCI assert --config=scripts/quality/lighthouserc.js \
    || fail "Lighthouse budgets (see .lighthouseci/)"
  $LHCI upload --config=scripts/quality/lighthouserc.js \
    || fail "Lighthouse report upload"
fi

if [ "$AXE" = 1 ]; then
  node scripts/quality/axe.mjs "$BASE" || fail "axe serious/critical violations"
fi

if [ "$LOAD" = 1 ]; then
  if K6=$(k6_binary); then
    "$K6" run --quiet -e API="http://127.0.0.1:$API_PORT" scripts/quality/load.js \
      || fail "k6 latency/error thresholds"
  else
    fail "could not obtain a k6 binary for $(uname -s)/$(uname -m)"
  fi
fi

if [ "$FAILED" != 0 ]; then
  echo "── serve.log";   tail -30 "$OUT/serve.log" 2>/dev/null || true
  echo "── preview.log"; tail -30 "$OUT/preview.log" 2>/dev/null || true
  exit 1
fi
echo "quality: PASS — Lighthouse budgets, axe, and k6 load smoke"
