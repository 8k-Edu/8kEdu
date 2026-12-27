#!/usr/bin/env bash
# Nightly logical backup of the Supabase Postgres database. Safe for cron/systemd.
# See docs/DEPLOY_ON_SERVER.md "Database backups".
set -euo pipefail
umask 077
export PGCONNECT_TIMEOUT=${PGCONNECT_TIMEOUT:-20}

SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
ROOT=$(cd -- "$SCRIPT_DIR/.." && pwd)
# shellcheck source=scripts/db-backup-lib.sh
. "$SCRIPT_DIR/db-backup-lib.sh"

DIR=''
KEEP=''
DRY_RUN=0

usage() {
  cat <<'EOF'
usage: backup-db.sh [--dry-run] [--dir DIR] [--keep N]

  --dry-run   validate the URL, tools and paths without connecting or writing
  --dir DIR   dump directory (default: KEDU_BACKUP_DIR or /home/ubuntu/src/8kEdu/backups/db)
  --keep N    newest dumps to keep (default: KEDU_BACKUP_KEEP or 14)

Source URL: BACKUP_DB_URL, else KEDU_APP_DB_URL, else SUPABASE_DB_URL. `.env` is loaded from the repo root.
EOF
}

while (($#)); do
  case $1 in
    --dry-run) DRY_RUN=1; shift ;;
    --dir)
      (($# >= 2)) || db_die "--dir needs a value"
      DIR=$2
      shift 2
      ;;
    --keep)
      (($# >= 2)) || db_die "--keep needs a value"
      KEEP=$2
      shift 2
      ;;
    -h|--help) usage; exit 0 ;;
    *) usage >&2; db_die "unknown argument: $1" ;;
  esac
done

db_load_env "${KEDU_ENV_FILE:-$ROOT/.env}"

DIR=${DIR:-${KEDU_BACKUP_DIR:-/home/ubuntu/src/8kEdu/backups/db}}
KEEP=${KEEP:-${KEDU_BACKUP_KEEP:-14}}
PG_DUMP=${KEDU_PG_DUMP:-pg_dump}
DB_URL=${BACKUP_DB_URL:-${KEDU_APP_DB_URL:-${SUPABASE_DB_URL:-}}}

[[ -n $DB_URL ]] || db_die "KEDU_APP_DB_URL is not set (or pass BACKUP_DB_URL)"
[[ $DB_URL =~ ^postgres(ql)?:// ]] || db_die "database URL must start with postgresql://"
[[ $KEEP =~ ^[1-9][0-9]*$ ]] || db_die "retention must be a positive integer, got $KEEP"
db_require_cmd "$PG_DUMP" "pg_dump not found; install postgresql-client"
db_require_cmd gzip "gzip not found"
db_check_dir "$DIR" || exit 1

if [[ $DRY_RUN == 1 ]]; then
  printf 'dry run ok\n  target: %s\n  retention: %s newest dumps\n  pg_dump: %s\n' \
    "$DIR" "$KEEP" "$("$PG_DUMP" --version 2>/dev/null || printf '%s' "$PG_DUMP")"
  exit 0
fi

mkdir -p -- "$DIR"
db_check_dir "$DIR" || exit 1

TS=$(date -u +%Y%m%dT%H%M%SZ)
FINAL="$DIR/kedu-$TS.sql.gz"
[[ ! -e $FINAL ]] || db_die "refusing to overwrite existing dump: $FINAL"
TMP="$DIR/.kedu-$TS.sql.gz.partial.$$"
cleanup() {
  if [[ -n ${TMP:-} ]]; then
    rm -f -- "$TMP"
  fi
}
trap cleanup EXIT

printf 'backing up database to %s\n' "$FINAL"
if ! "$PG_DUMP" --no-owner --no-privileges --clean --if-exists --no-password \
  --lock-wait-timeout=60s --dbname "$DB_URL" --file=- | gzip -9 > "$TMP"; then
  db_die "pg_dump failed (see errors above)"
fi

[[ -s $TMP ]] || db_die "dump is empty"
gzip -t "$TMP" || db_die "dump is not valid gzip"
mv -- "$TMP" "$FINAL"
TMP=''
printf 'backup ok: %s (%s bytes)\n' "$FINAL" "$(wc -c < "$FINAL" | tr -d ' ')"
prune_backups "$DIR" "$KEEP"
