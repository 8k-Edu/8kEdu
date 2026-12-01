#!/usr/bin/env bash
# Hermetic preflight: build the app, start serve.py and a preview of the build, then run
# `preflight.sh --ci` against them. Needs `uv sync` and `npm ci` in app/ first. Starts
# nothing outside this process tree and stops what it started on exit.
set -euo pipefail
cd "$(dirname "$0")/.."

OUT=$(mktemp -d)
PIDS=()
cleanup() {
  for pid in "${PIDS[@]}"; do kill "$pid" 2>/dev/null || true; done
  wait 2>/dev/null || true
  rm -rf "$OUT"
}
trap cleanup EXIT

(cd app && npx vite build --base / --outDir "$OUT/dist" --emptyOutDir --logLevel warn)

# Binaries directly, not via `uv run`/`npx`: those launchers fork, and the PID we kill
# would be the launcher while the server lived on.
# vllm only constructs a client here; no model is reached unless a widget is requested.
.venv/bin/python serve.py --backend vllm --port 8756 >"$OUT/serve.log" 2>&1 &
PIDS+=($!)
(cd app && exec node_modules/.bin/vite preview --outDir "$OUT/dist" --port 5174 --strictPort) >"$OUT/preview.log" 2>&1 &
PIDS+=($!)

for _ in $(seq 60); do
  curl -sf -m 2 http://127.0.0.1:8756/api/info >/dev/null \
    && curl -sf -m 2 http://localhost:5174/ >/dev/null && break
  sleep 1
done

if ! scripts/preflight.sh --ci; then
  echo "── serve.log";   tail -40 "$OUT/serve.log"
  echo "── preview.log"; tail -40 "$OUT/preview.log"
  exit 1
fi
