#!/usr/bin/env bash
# Deploy origin/main onto this checkout: fast-forward, sync deps, build the app twice,
# refuse any build carrying secrets, swap the builds in, restart pm2, smoke-check, and
# roll the builds back if the smoke check fails. See docs/DEPLOY_ON_SERVER.md §10.
#
#   scripts/deploy.sh [--dry-run]
#
# Safe from cron: one run at a time (flock), every step re-runnable, and nothing live is
# touched until both builds pass the leak check. Overridable for rehearsals on a copy:
#   KEDU_DEPLOY_ROOT    checkout to deploy                 (the one holding this script)
#   KEDU_DEPLOY_BRANCH  branch to fast-forward to          (main)
#   KEDU_PM2            pm2 command                        (pm2)
#   KEDU_PM2_APPS       processes to restart               (kedu-serve kedu-api)
#   KEDU_SMOKE_URL      must answer 2xx after the restart  (http://127.0.0.1:8756/api/catalog/feed?limit=1)
#   KEDU_DEPLOY_LOCK    lock file, never under a served dir (/tmp/kedu-deploy.lock)
set -euo pipefail

ROOT=${KEDU_DEPLOY_ROOT:-$(cd "$(dirname "$0")/.." && pwd)}
APP="$ROOT/app"
BRANCH=${KEDU_DEPLOY_BRANCH:-main}
PM2=${KEDU_PM2:-pm2}
PM2_APPS=${KEDU_PM2_APPS:-kedu-serve kedu-api}
SMOKE_URL=${KEDU_SMOKE_URL:-http://127.0.0.1:8756/api/catalog/feed?limit=1}
SMOKE_TRIES=${KEDU_SMOKE_TRIES:-15}
LOCK=${KEDU_DEPLOY_LOCK:-/tmp/kedu-deploy.lock}
DEPLOYED_SHA="$ROOT/data/.deployed-sha"
STAMP=$(date +%Y%m%d-%H%M%S)
# live dir → build flags. dev.perspectivity.co/8kedu takes vite.config.js's /8kedu/ base.
TARGETS=(dist dist-root)
declare -A BUILD_FLAGS=([dist]="" [dist-root]="--base /")

DRY_RUN=
case "${1:-}" in
  --dry-run) DRY_RUN=1 ;;
  "") ;;
  *) echo "usage: $0 [--dry-run]" >&2; exit 2 ;;
esac

log() { printf '[deploy %s] %s\n' "$(date +%H:%M:%S)" "$*"; }
die() { log "FAILED: $*"; exit 1; }

if [ -n "$DRY_RUN" ]; then
  cat <<EOF
deploy plan for $ROOT (dry run: nothing is fetched, locked, built or restarted)
  0. lock            flock -n $LOCK
  1. update          git fetch origin $BRANCH && git merge --ff-only origin/$BRANCH
                     (refuses unless on $BRANCH with no tracked changes)
                     now at $(git -C "$ROOT" rev-parse --short HEAD), last fetched origin/$BRANCH is $(git -C "$ROOT" rev-parse --short "origin/$BRANCH" 2>/dev/null || echo '?')
  2. deps            uv sync --frozen; npm ci in app/ when package-lock.json is newer than node_modules
  3. build           (cd app && npx vite build --outDir dist-new)              base /8kedu/ from vite.config.js
                     (cd app && npx vite build ${BUILD_FLAGS[dist-root]} --outDir dist-root-new)    base /
  4. leak check      scripts/check-build.sh app/dist-new app/dist-root-new
                     (any dotfile, *.log or *.lock aborts before anything live changes)
  5. swap            app/dist      <-> app/dist-new       then dist-new      -> app/dist.bak-$STAMP
                     app/dist-root <-> app/dist-root-new  then dist-root-new -> app/dist-root.bak-$STAMP
                     (renameat2 RENAME_EXCHANGE: atomic; two renames if the kernel refuses)
  6. restart         $PM2 restart $PM2_APPS
  7. smoke           curl $SMOKE_URL, up to $SMOKE_TRIES tries 2s apart
                     ok   -> prune every older app/dist.bak-* and app/dist-root.bak-*, record the sha in data/.deployed-sha
                     fail -> swap the backups back in, exit 1
EOF
  exit 0
fi

exec 9>"$LOCK"
flock -n 9 || { log "another deploy holds $LOCK; skipping"; exit 0; }

swap() { # atomically exchange two existing paths
  python3 - "$1" "$2" <<'PY' && return 0
import ctypes, os, sys
libc = ctypes.CDLL(None, use_errno=True)
AT_FDCWD, RENAME_EXCHANGE = -100, 2
a, b = (os.fsencode(p) for p in sys.argv[1:3])
if libc.renameat2(AT_FDCWD, a, AT_FDCWD, b, RENAME_EXCHANGE) != 0:
    sys.exit(f"renameat2: {os.strerror(ctypes.get_errno())}")
PY
  log "atomic exchange unavailable; swapping $2 with two renames"
  mv "$2" "$2.swap-$$" && mv "$1" "$2" && mv "$2.swap-$$" "$1"
}

cd "$ROOT"
log "1/7 update $ROOT to origin/$BRANCH"
[ "$(git rev-parse --abbrev-ref HEAD)" = "$BRANCH" ] || die "checkout is on $(git rev-parse --abbrev-ref HEAD), not $BRANCH"
git diff --quiet HEAD -- || die "checkout has uncommitted changes to tracked files"
OLD=$(git rev-parse HEAD)
git fetch --quiet origin "$BRANCH"
git merge --ff-only --quiet "origin/$BRANCH" || die "origin/$BRANCH does not fast-forward from HEAD"
# Bash keeps running the version it started with; deploy the new code with the new recipe.
if [ -z "${KEDU_DEPLOY_REEXEC:-}" ] && ! git diff --quiet "$OLD" HEAD -- scripts/deploy.sh scripts/check-build.sh; then
  log "the deploy scripts changed; continuing with the new version"
  KEDU_DEPLOY_REEXEC=1 exec "$ROOT/scripts/deploy.sh" "$@"
fi
SHA=$(git rev-parse HEAD)
log "at ${SHA:0:12}"

log "2/7 dependencies"
uv sync --frozen --quiet
if [ ! -f "$APP/node_modules/.package-lock.json" ] || [ "$APP/package-lock.json" -nt "$APP/node_modules/.package-lock.json" ]; then
  (cd "$APP" && npm ci --no-audit --no-fund --loglevel=error)
fi

log "3/7 build"
for t in "${TARGETS[@]}"; do
  rm -rf "$APP/$t-new"
  # shellcheck disable=SC2086  # BUILD_FLAGS holds separate words on purpose
  (cd "$APP" && npx vite build ${BUILD_FLAGS[$t]} --outDir "$t-new" --emptyOutDir --logLevel warn) \
    || die "vite build for $t"
done

log "4/7 leak check"
NEW_DIRS=()
for t in "${TARGETS[@]}"; do NEW_DIRS+=("$APP/$t-new"); done
if ! "$ROOT/scripts/check-build.sh" "${NEW_DIRS[@]}" 2>&1; then
  for t in "${TARGETS[@]}"; do rm -rf "$APP/$t-new"; done
  die "a build carries files that must never be served; live dirs untouched"
fi

log "5/7 swap builds in"
SWAPPED=()
for t in "${TARGETS[@]}"; do
  if [ -e "$APP/$t" ]; then
    swap "$APP/$t-new" "$APP/$t"
    mv "$APP/$t-new" "$APP/$t.bak-$STAMP"
    SWAPPED+=("$t")
  else
    mv "$APP/$t-new" "$APP/$t"
  fi
done

rollback() {
  log "rolling back: ${SWAPPED[*]:-nothing to restore}"
  for t in "${SWAPPED[@]}"; do
    swap "$APP/$t.bak-$STAMP" "$APP/$t"
    rm -rf "$APP/$t.bak-$STAMP"
  done
}

log "6/7 restart: $PM2 restart $PM2_APPS"
# shellcheck disable=SC2086
if ! $PM2 restart $PM2_APPS; then
  rollback
  die "pm2 restart"
fi

log "7/7 smoke: $SMOKE_URL"
for i in $(seq "$SMOKE_TRIES"); do
  if curl -sf -m 5 -o /dev/null "$SMOKE_URL"; then
    for t in "${TARGETS[@]}"; do
      find "$APP" -maxdepth 1 -name "$t.bak-*" ! -name "$t.bak-$STAMP" -exec rm -rf {} +
    done
    echo "$SHA" > "$DEPLOYED_SHA"
    log "deployed ${SHA:0:12}; backups: ${SWAPPED[*]/%/.bak-$STAMP}"
    exit 0
  fi
  [ "$i" -lt "$SMOKE_TRIES" ] && sleep 2
done
rollback
die "smoke check never answered 2xx; builds rolled back. The code stays at ${SHA:0:12} and pm2 runs it"
