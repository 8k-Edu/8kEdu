#!/usr/bin/env bash
# Hermetic preflight: build the app, start serve.py and a preview of the build, then run
# `preflight.sh --ci` against them. Needs `uv sync` and `npm ci` in app/ first. Starts
# nothing outside this process tree and stops what it started on exit.
#
#   scripts/ci-preflight.sh [--browser]
#
# --browser also runs the Playwright smoke against the candidate build (needs `npm ci` in
# extension/ and Chromium installed).
set -euo pipefail
cd "$(dirname "$0")/.."

BROWSER=
case "${1:-}" in
  --browser) BROWSER=1 ;;
  "") ;;
  *) echo "usage: $0 [--browser]" >&2; exit 2 ;;
esac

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

# The page asks /pub/config for optional Supabase identity; the hermetic stack has no agent
# API, so answer with the "not configured" shape instead of a proxy 502 the browser logs.
if [ -n "$BROWSER" ] && ! curl -sf -m 1 http://127.0.0.1:8787/pub/config >/dev/null; then
  .venv/bin/python - <<'PY' >"$OUT/agent-stub.log" 2>&1 &
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = b"{}"
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass

ThreadingHTTPServer(("127.0.0.1", 8787), Handler).serve_forever()
PY
  PIDS+=($!)
  for _ in $(seq 20); do
    curl -sf -m 1 http://127.0.0.1:8787/pub/config >/dev/null && break
    sleep 0.2
  done
fi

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

if [ -n "$BROWSER" ]; then
  if ! (cd extension && node ../scripts/browser-smoke.mjs http://localhost:5174/); then
    echo "── serve.log";   tail -40 "$OUT/serve.log"
    echo "── preview.log"; tail -40 "$OUT/preview.log"
    exit 1
  fi
fi
