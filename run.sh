#!/usr/bin/env bash
# 8kEdu — bring up the whole stack for the demo.
#   ./run.sh              # serve + agent-api + frontend
#   ./run.sh --loop       # also start the autonomous heartbeat (every 60s)
# Stop everything:  ./run.sh --stop
set -uo pipefail
cd "$(dirname "$0")"

# Source .env before spawning children so KEDU_MODEL / NEMOTRON_MODEL /
# DOCKER_HOST etc. from the developer's own config take effect. Python's
# db.load_env() uses os.environ.setdefault(), which won't overwrite anything
# already exported — so if we exported hardcoded defaults here, .env would be
# silently ignored.
[ -f .env ] && set -a && . ./.env && set +a

LOGDIR="/tmp/8kedu-logs"; mkdir -p "$LOGDIR"; chmod 700 "$LOGDIR" 2>/dev/null || true

stop() {
  echo "stopping 8kEdu services…"
  pkill -f "serve.py" 2>/dev/null
  pkill -f "agent.api" 2>/dev/null
  pkill -f "agent.loop" 2>/dev/null
  pkill -f "agent.curator" 2>/dev/null
  pkill -f "vite" 2>/dev/null
  echo "stopped."
}
[ "${1:-}" = "--stop" ] && { stop; exit 0; }

stop; sleep 1
echo "→ ask backend (vision · ${KEDU_BACKEND:-lmstudio}) on :8756"
uv run serve.py --backend "${KEDU_BACKEND:-lmstudio}" --port 8756 > "$LOGDIR/serve.log" 2>&1 &

echo "→ agent dashboard API on :8787"
uv run python -m agent.api --port 8787 > "$LOGDIR/agent_api.log" 2>&1 &

# npm writes node_modules/.package-lock.json after install; if the tracked
# lockfile is newer (fresh clone, git reset, pulled deps), refresh before vite
# boots — otherwise dep-scanner fails on the first missing import.
if [ app/package-lock.json -nt app/node_modules/.package-lock.json ]; then
  echo "→ npm install (lockfile changed)"
  ( cd app && npm install > "$LOGDIR/npm-install.log" 2>&1 )
fi

echo "→ frontend (vite) — dev.localhost:5174 on dev branch, localhost:5173 on main"
( cd app && npm run dev > "$LOGDIR/vite.log" 2>&1 & )

if [ "${1:-}" = "--loop" ]; then
  echo "→ autonomous learner heartbeat (60s)"
  uv run python -m agent.loop --interval 60 > "$LOGDIR/loop.log" 2>&1 &
  echo "→ autonomous curator heartbeat (grows the library, every 5 min)"
  uv run python -m agent.curator --interval 300 > "$LOGDIR/curator.log" 2>&1 &
fi

sleep 6
echo
echo "8kEdu up. logs in $LOGDIR/"
echo "  app        → http://dev.localhost:5174/   (or http://localhost:5173/)"
echo "  agent live → /?view=agent      learn → /?view=learn      community → /?view=community"
echo "  containment demo →  bash claw-agent/contain_demo.sh"
echo "  stop everything  →  ./run.sh --stop"
