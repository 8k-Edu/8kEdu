#!/usr/bin/env bash
# Restore a backup-db.sh dump into an explicit scratch database. Never production.
set -euo pipefail
umask 077
export PGCONNECT_TIMEOUT=${PGCONNECT_TIMEOUT:-20}

SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
ROOT=$(cd -- "$SCRIPT_DIR/.." && pwd)
# shellcheck source=scripts/db-backup-lib.sh
. "$SCRIPT_DIR/db-backup-lib.sh"

DRY_RUN=0
DUMP=''

usage() {
  cat <<'EOF'
usage: restore-db.sh [--dry-run] <dump.sql.gz>

Restores into RESTORE_DB_URL, which must point at an empty scratch database.
RESTORE_DB_URL has no default, and the script refuses to run when it equals
SUPABASE_DB_URL or BACKUP_DB_URL.

  --dry-run   validate the dump and target without connecting or restoring
EOF
}

while (($#)); do
  case $1 in
    --dry-run) DRY_RUN=1; shift ;;
    -h|--help) usage; exit 0 ;;
    --) shift; break ;;
    -*) usage >&2; db_die "unknown argument: $1" ;;
    *) break ;;
  esac
done
(($# <= 1)) || db_die "only one dump may be restored"
DUMP=${1:-}
[[ -n $DUMP ]] || { usage >&2; db_die "a dump path is required"; }

db_load_env "${KEDU_ENV_FILE:-$ROOT/.env}"

PSQL=${KEDU_PSQL:-psql}

[[ -n ${RESTORE_DB_URL:-} ]] || db_die \
  "RESTORE_DB_URL is required: point it at a scratch database, never at production"
[[ $RESTORE_DB_URL =~ ^postgres(ql)?:// ]] || db_die "RESTORE_DB_URL must start with postgresql://"
for guarded in "${KEDU_APP_DB_URL:-}" "${SUPABASE_DB_URL:-}" "${BACKUP_DB_URL:-}"; do
  if [[ -n $guarded && $RESTORE_DB_URL == "$guarded" ]]; then
    db_die "refusing to restore over the source database (RESTORE_DB_URL matches SUPABASE_DB_URL/BACKUP_DB_URL)"
  fi
done

db_require_cmd gzip "gzip not found"
db_require_cmd "$PSQL" "psql not found; install postgresql-client"

[[ -f $DUMP ]] || db_die "dump not found: $DUMP"
[[ -s $DUMP ]] || db_die "dump is empty: $DUMP"
gzip -t "$DUMP" || db_die "not a valid gzip file: $DUMP"

printf 'restore source: %s\nrestore target: %s\n' "$DUMP" "$(db_redact_url "$RESTORE_DB_URL")"
if [[ $DRY_RUN == 1 ]]; then
  printf 'dry run ok: dump is readable and target is configured; nothing restored\n'
  exit 0
fi

if ! gzip -dc "$DUMP" | "$PSQL" "$RESTORE_DB_URL" -X -q -v ON_ERROR_STOP=1; then
  db_die "restore failed; the scratch database may be incomplete"
fi

COUNTS_SQL=$(cat <<'SQL'
select 'learners' as table_name, count(*) as row_count from public.learners
union all select 'videos', count(*) from public.videos
union all select 'concepts', count(*) from public.concepts
union all select 'transcripts', count(*) from public.transcripts
union all select 'kg_concept', count(*) from public.kg_concept
order by 1;
SQL
)
printf 'row counts in restored database:\n'
"$PSQL" "$RESTORE_DB_URL" -X -v ON_ERROR_STOP=1 -P pager=off -c "$COUNTS_SQL"
printf 'restore ok\n'
