#!/usr/bin/env bash
# Refuses a deploy when supabase/migrations holds a file the server has not applied.
# Read-only: it compares versions against supabase_migrations.schema_migrations and never
# applies anything. scripts/deploy.sh runs it before anything live changes.
#
#   scripts/check-migrations.sh
#
# Reads SUPABASE_DB_URL (and the rest of .env) from the repo root.
# KEDU_ALLOW_UNTRACKED_MIGRATIONS=1 downgrades a miss to a warning, for recovering from a
# database whose history table is behind reality; it still applies nothing.
set -euo pipefail

SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
ROOT=$(cd -- "$SCRIPT_DIR/.." && pwd)
# shellcheck source=scripts/db-backup-lib.sh
. "$SCRIPT_DIR/db-backup-lib.sh"

PSQL=${KEDU_PSQL:-psql}
MIGRATIONS="$ROOT/supabase/migrations"

db_load_env "${KEDU_ENV_FILE:-$ROOT/.env}"

DB_URL=${KEDU_APP_DB_URL:-${SUPABASE_DB_URL:-}}
[[ -n $DB_URL ]] || db_die "KEDU_APP_DB_URL is not set; cannot confirm the server schema is current (see docs/DEPLOY_ON_SERVER.md §4)"
[[ $DB_URL =~ ^postgres(ql)?:// ]] || db_die "KEDU_APP_DB_URL must start with postgresql://"
db_require_cmd "$PSQL" "psql not found; install postgresql-client (the deploy gate needs it)"
export PGCONNECT_TIMEOUT=${PGCONNECT_TIMEOUT:-20}

mapfile -t local_files < <(find "$MIGRATIONS" -maxdepth 1 -name '*.sql' -print | LC_ALL=C sort)
((${#local_files[@]} > 0)) || db_die "no migrations in $MIGRATIONS"

local_versions=()
for f in "${local_files[@]}"; do
  base=${f##*/}
  [[ $base =~ ^([0-9]{14})_[a-z0-9_]+\.sql$ ]] \
    || db_die "migration name must be <14-digit version>_<name>.sql, got $base"
  local_versions+=("${BASH_REMATCH[1]}")
done

query() { "$PSQL" "$DB_URL" -X -q -A -t -v ON_ERROR_STOP=1 "$@"; }

if ! err=$(query -c 'select 1' 2>&1 >/dev/null); then
  db_die "cannot reach the database at $(db_redact_url "$DB_URL"): ${err:-connection failed}"
fi

if [[ $(query -c "select to_regclass('supabase_migrations.schema_migrations') is not null") != t ]]; then
  printf 'warning: the server has no supabase_migrations.schema_migrations table, so its schema is untracked.\n'
  printf '         Cannot tell which migrations are applied; continuing without the gate.\n'
  printf '         Baseline it once with: supabase link --project-ref <project-ref> && supabase migration repair --status applied <versions>\n'
  exit 0
fi

mapfile -t server_versions < <(query -c \
  'select version from supabase_migrations.schema_migrations order by version')

missing=$(comm -23 <(printf '%s\n' "${local_versions[@]}" | LC_ALL=C sort) \
                   <(printf '%s\n' "${server_versions[@]}" | LC_ALL=C sort))
extra=$(comm -13 <(printf '%s\n' "${local_versions[@]}" | LC_ALL=C sort) \
                 <(printf '%s\n' "${server_versions[@]}" | LC_ALL=C sort))

if [[ -n $extra ]]; then
  printf 'warning: the server has migrations this checkout does not:\n'
  printf '%s\n' "$extra" | sed 's/^/  /'
fi

if [[ -z $missing ]]; then
  printf 'schema ok: all %d migrations are applied on %s\n' \
    "${#local_files[@]}" "$(db_redact_url "$DB_URL")"
  exit 0
fi

printf '%d migration(s) in supabase/migrations are not applied on the server:\n' \
  "$(printf '%s\n' "$missing" | wc -l | tr -d ' ')"
while read -r version; do
  for f in "${local_files[@]}"; do
    [[ ${f##*/} == "$version"_* ]] && printf '  %s\n' "${f##*/}"
  done
done <<< "$missing"

if [[ ${KEDU_ALLOW_UNTRACKED_MIGRATIONS:-} == 1 ]]; then
  printf 'warning: KEDU_ALLOW_UNTRACKED_MIGRATIONS=1, continuing with the schema behind the code\n'
  exit 0
fi

db_die "apply them before deploying:
       supabase link --project-ref <project-ref> && supabase db push
       Nothing live changed. Set KEDU_ALLOW_UNTRACKED_MIGRATIONS=1 only to unblock a
       database whose history table is behind reality."
