#!/usr/bin/env bash
# Cron/systemd entry point: run deploy.sh only when origin/main has moved past the last
# successful deploy (data/.deployed-sha). A failed deploy never writes that sha, so the
# next tick retries it. See docs/DEPLOY_ON_SERVER.md §10.
set -euo pipefail

# cron starts with PATH=/usr/bin:/bin and no login profile: find uv, node/npx and pm2.
export PATH="$HOME/.local/bin:$PATH"
if ! command -v node >/dev/null && [ -s "$HOME/.nvm/nvm.sh" ]; then
  # shellcheck disable=SC1091
  . "$HOME/.nvm/nvm.sh" >/dev/null
fi
export PM2_HOME=${PM2_HOME:-$HOME/.pm2}

ROOT=${KEDU_DEPLOY_ROOT:-$(cd "$(dirname "$0")/.." && pwd)}
BRANCH=${KEDU_DEPLOY_BRANCH:-main}
cd "$ROOT"

git fetch --quiet origin "$BRANCH"
remote=$(git rev-parse "origin/$BRANCH")
deployed=$(cat data/.deployed-sha 2>/dev/null || true)
if [ "$remote" = "$deployed" ]; then
  exit 0
fi
echo "[deploy-if-changed $(date -Is)] origin/$BRANCH is ${remote:0:12}, last deployed ${deployed:0:12}"
exec "$ROOT/scripts/deploy.sh"
