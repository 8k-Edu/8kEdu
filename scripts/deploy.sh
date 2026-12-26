#!/usr/bin/env bash
#
#   scripts/deploy.sh [--dry-run]
#
#   KEDU_DEPLOY_ROOT    checkout to deploy                 (the one holding this script, /home/ubuntu/src/8kEdu)
#   KEDU_DEPLOY_BRANCH  branch to fast-forward to          (main)
#   KEDU_SYSTEMCTL      systemctl command                  (sudo -n systemctl; use systemctl when root)
#   KEDU_SYSTEMCTL_APPS services to restart                (kedu-serve kedu-api)
#   KEDU_RESTART_CMD    full restart command override      (none; replaces KEDU_SYSTEMCTL/KEDU_SYSTEMCTL_APPS)
#   KEDU_SMOKE_URL      must answer 2xx after the restart  (http://127.0.0.1:8756/api/catalog/feed?limit=1)
#   KEDU_DEPLOY_LOCK    lock file, never under a served dir (/tmp/kedu-deploy.lock)
#   KEDU_ALLOW_UNTRACKED_MIGRATIONS=1  deploy with the schema behind the code (emergency)
set -euo pipefail
export PATH="$HOME/.local/bin:$PATH"

ROOT=${KEDU_DEPLOY_ROOT:-$(cd "$(dirname "$0")/.." && pwd)}
APP="$ROOT/app"
BRANCH=${KEDU_DEPLOY_BRANCH:-main}
IFS=' ' read -r -a SYSTEMCTL <<< "${KEDU_SYSTEMCTL:-sudo -n systemctl}"
IFS=' ' read -r -a SYSTEMCTL_APPS <<< "${KEDU_SYSTEMCTL_APPS:-kedu-serve kedu-api}"
SMOKE_URL=${KEDU_SMOKE_URL:-http://127.0.0.1:8756/api/catalog/feed?limit=1}
SMOKE_TRIES=${KEDU_SMOKE_TRIES:-15}
LOCK=${KEDU_DEPLOY_LOCK:-/tmp/kedu-deploy.lock}
DEPLOYED_SHA="$ROOT/data/.deployed-sha"
STAMP=$(date +%Y%m%d-%H%M%S)
TARGETS=(dist-root)
BACKUP_DIR=${KEDU_BACKUP_DIR:-/home/ubuntu/src/8kEdu/backups/db}

DRY_RUN=
case "${1:-}" in
  --dry-run) DRY_RUN=1 ;;
  "") ;;
  *) echo "usage: $0 [--dry-run]" >&2; exit 2 ;;
esac

log() { printf '[deploy %s] %s\n' "$(date +%H:%M:%S)" "$*"; }
DEPLOY_START_MS=""
STEP_T0_MS=""
STEP_PARTS=()
now_ms() { python3 -c 'import time; print(int(time.time() * 1000))'; }
record_ops_metric() {
  local status=$1 sha=$2 total steps meta
  [ -n "$DEPLOY_START_MS" ] || return 0
  total=$(( $(now_ms) - DEPLOY_START_MS ))
  steps='{}'
  if [ "${#STEP_PARTS[@]}" -gt 0 ]; then
    local IFS=,
    steps="{${STEP_PARTS[*]}}"
  fi
  meta=$(printf '{"sha":"%s","branch":"%s","steps_ms":%s}' "$sha" "$BRANCH" "$steps")
  bash "$ROOT/scripts/record-ops-event.sh" deploy "$status" "$total" "$meta" >/dev/null 2>&1 || true
}
add_step() {
  local now dur
  [ -n "$STEP_T0_MS" ] || return 0
  now=$(now_ms)
  dur=$((now - STEP_T0_MS))
  STEP_T0_MS=$now
  STEP_PARTS+=("\"$1\":$dur")
}
die() { log "FAILED: $*"; record_ops_metric failed "${SHA:-${OLD:-none}}"; exit 1; }
require_cmd() {
  command -v "$1" >/dev/null 2>&1 || die "$1 not found on PATH. Install prerequisites first (docs/DEPLOY_ON_SERVER.md §1): uv (curl -LsSf https://astral.sh/uv/install.sh | sh), Node 22 with npm (NodeSource setup_22.x), postgresql-client, git, curl, flock, python3"
}

restart_services() {
  if [ -n "${KEDU_RESTART_CMD:-}" ]; then
    log "restart: $KEDU_RESTART_CMD"
    bash -c "$KEDU_RESTART_CMD"
  else
    log "restart: ${SYSTEMCTL[*]} restart ${SYSTEMCTL_APPS[*]}"
    "${SYSTEMCTL[@]}" restart "${SYSTEMCTL_APPS[@]}"
  fi
}

if [ -n "$DRY_RUN" ]; then
  cat <<EOF
deploy plan for $ROOT (dry run: nothing is fetched, locked, built or restarted)
  0. lock            flock -n $LOCK
  1. update          git fetch origin $BRANCH && git merge --ff-only origin/$BRANCH
                     (refuses unless on $BRANCH with no tracked changes)
                     now at $(git -C "$ROOT" rev-parse --short HEAD), last fetched origin/$BRANCH is $(git -C "$ROOT" rev-parse --short "origin/$BRANCH" 2>/dev/null || echo '?')
  2. deps            uv sync --frozen; npm ci in app/ when package-lock.json is newer than node_modules
                     (host prerequisites: uv, Node 22/npm, postgresql-client; missing ones fail clearly)
  3. schema gate     scripts/check-migrations.sh
                     (refuses unless every supabase/migrations version is recorded in the
                     server's supabase_migrations.schema_migrations; applies nothing)
  4. build           (cd app && npx vite build --outDir dist-root-new)
  5. leak check      scripts/check-build.sh app/dist-root-new
                     (any dotfile, *.log or *.lock aborts before anything live changes)
  6. backup          scripts/backup-db.sh
                     (gzipped pg_dump into $BACKUP_DIR,
                     keeps the newest ${KEDU_BACKUP_KEEP:-14} dumps)
  7. swap            app/dist-root <-> app/dist-root-new  then dist-root-new -> app/dist-root.bak-$STAMP
                     (renameat2 RENAME_EXCHANGE: atomic; two renames if the kernel refuses)
  8. restart         ${SYSTEMCTL[*]} restart ${SYSTEMCTL_APPS[*]} (or KEDU_RESTART_CMD)
  9. smoke           curl $SMOKE_URL, up to $SMOKE_TRIES tries 2s apart
                     ok   -> prune every older app/dist-root.bak-*, record the sha in data/.deployed-sha
                     fail -> restore builds and code to the old commit, resync changed deps,
                             restart services, exit 1
EOF
  exit 0
fi

exec 9>"$LOCK"
flock -n 9 || { log "another deploy holds $LOCK; skipping"; exit 0; }

for cmd in git uv node npm npx curl flock python3; do
  require_cmd "$cmd"
done
if [ -z "${KEDU_RESTART_CMD:-}" ]; then
  require_cmd "${SYSTEMCTL[0]}"
fi
DEPLOY_START_MS=$(now_ms)
STEP_T0_MS=$DEPLOY_START_MS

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
log "1/9 update $ROOT to origin/$BRANCH"
[ "$(git rev-parse --abbrev-ref HEAD)" = "$BRANCH" ] || die "checkout is on $(git rev-parse --abbrev-ref HEAD), not $BRANCH"
git diff --quiet HEAD -- || die "checkout has uncommitted changes to tracked files"
OLD=${KEDU_DEPLOY_OLD_SHA:-$(git rev-parse HEAD)}
git fetch --quiet origin "$BRANCH"
git merge --ff-only --quiet "origin/$BRANCH" || die "origin/$BRANCH does not fast-forward from HEAD"
# Bash keeps running the version it started with; deploy the new code with the new recipe.
if [ -z "${KEDU_DEPLOY_REEXEC:-}" ] && ! git diff --quiet "$OLD" HEAD -- scripts/deploy.sh scripts/check-build.sh scripts/check-migrations.sh scripts/backup-db.sh scripts/backup-data.sh scripts/db-backup-lib.sh; then
  log "the deploy scripts changed; continuing with the new version"
  KEDU_DEPLOY_OLD_SHA="$OLD" KEDU_DEPLOY_REEXEC=1 exec "$ROOT/scripts/deploy.sh" "$@"
fi
SHA=$(git rev-parse HEAD)
log "at ${SHA:0:12}"
add_step update

log "2/9 dependencies"
uv sync --frozen --quiet
if [ ! -f "$APP/node_modules/.package-lock.json" ] || [ "$APP/package-lock.json" -nt "$APP/node_modules/.package-lock.json" ]; then
  (cd "$APP" && npm ci --no-audit --no-fund --loglevel=error)
fi
add_step deps

log "3/9 schema gate"
"$ROOT/scripts/check-migrations.sh" \
  || die "the server schema is behind supabase/migrations; nothing live changed"
add_step schema

log "4/9 build"
for t in "${TARGETS[@]}"; do
  rm -rf "$APP/$t-new"
  (cd "$APP" && npx vite build --outDir "$t-new" --emptyOutDir --logLevel warn) \
    || die "vite build for $t"
done
add_step build

log "5/9 leak check"
NEW_DIRS=()
for t in "${TARGETS[@]}"; do NEW_DIRS+=("$APP/$t-new"); done
if ! "$ROOT/scripts/check-build.sh" "${NEW_DIRS[@]}" 2>&1; then
  for t in "${TARGETS[@]}"; do rm -rf "$APP/$t-new"; done
  die "a build carries files that must never be served; live dirs untouched"
fi
add_step leak_check

log "6/9 database backup"
"$ROOT/scripts/backup-db.sh" || die "pre-deploy backup failed; nothing live changed"
add_step backup

log "7/9 swap builds in"
SWAPPED=()
CREATED=()
for t in "${TARGETS[@]}"; do
  if [ -e "$APP/$t" ]; then
    swap "$APP/$t-new" "$APP/$t"
    mv "$APP/$t-new" "$APP/$t.bak-$STAMP"
    SWAPPED+=("$t")
  else
    mv "$APP/$t-new" "$APP/$t"
    CREATED+=("$t")
  fi
done
add_step swap

rollback() {
  local failed=0 t
  log "rolling back builds and code to ${OLD:0:12}"
  for t in "${SWAPPED[@]}"; do
    if swap "$APP/$t.bak-$STAMP" "$APP/$t" && rm -rf "$APP/$t.bak-$STAMP"; then
      :
    else
      log "ROLLBACK FAILED: could not restore app/$t from app/$t.bak-$STAMP"
      failed=1
    fi
  done
  for t in "${CREATED[@]}"; do
    if ! rm -rf "${APP:?}/$t"; then
      log "ROLLBACK FAILED: could not remove newly created app/$t"
      failed=1
    fi
  done
  if [ "$(git rev-parse HEAD)" != "$OLD" ]; then
    if ! git reset --hard --quiet "$OLD"; then
      log "ROLLBACK FAILED: git reset --hard ${OLD:0:12}"
      failed=1
    fi
  fi
  if ! git diff --quiet "$OLD" "$SHA" -- uv.lock pyproject.toml; then
    if ! uv sync --frozen --quiet; then
      log "ROLLBACK FAILED: uv sync for ${OLD:0:12}"
      failed=1
    fi
  fi
  if ! git diff --quiet "$OLD" "$SHA" -- app/package-lock.json; then
    if ! (cd "$APP" && npm ci --no-audit --no-fund --loglevel=error); then
      log "ROLLBACK FAILED: npm ci for ${OLD:0:12}"
      failed=1
    fi
  fi
  if ! restart_services; then
    log "ROLLBACK FAILED: service restart"
    failed=1
  fi
  if [ "$failed" -ne 0 ]; then
    log "ROLLBACK INCOMPLETE: manual intervention required; wanted code and builds at ${OLD:0:12}"
    return 1
  fi
  log "rollback complete: code and builds at ${OLD:0:12}; services restarted"
}

log "8/9 restart services"
if ! restart_services; then
  if rollback; then
    die "service restart failed; rolled back builds and code to ${OLD:0:12}"
  fi
  die "service restart failed AND rollback was incomplete; see errors above"
fi
add_step restart

log "9/9 smoke: $SMOKE_URL"
for i in $(seq "$SMOKE_TRIES"); do
  if curl -sf -m 5 -o /dev/null "$SMOKE_URL"; then
    for t in "${TARGETS[@]}"; do
      find "$APP" -maxdepth 1 -name "$t.bak-*" ! -name "$t.bak-$STAMP" -exec rm -rf {} +
    done
    echo "$SHA" > "$DEPLOYED_SHA"
    add_step smoke
    record_ops_metric ok "$SHA"
    log "deployed ${SHA:0:12}; backups: ${SWAPPED[*]/%/.bak-$STAMP}"
    exit 0
  fi
  [ "$i" -lt "$SMOKE_TRIES" ] && sleep 2
done
if rollback; then
  die "smoke check never answered 2xx; rolled back builds and code to ${OLD:0:12}, services restarted"
fi
die "smoke check never answered 2xx AND rollback was incomplete; see errors above"
