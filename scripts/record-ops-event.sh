#!/usr/bin/env bash
# Record one ops metric (deploy duration, Docker image build time/size) in Supabase usage_events.
# Best-effort: callers ignore failures so a metrics outage never blocks a deploy or ingest.
#
#   scripts/record-ops-event.sh KIND STATUS DURATION_MS [METADATA_JSON]
set -euo pipefail

KIND=${1:?usage: record-ops-event.sh KIND STATUS DURATION_MS [METADATA_JSON]}
STATUS=${2:-ok}
DURATION_MS=${3:-0}
METADATA_JSON=${4:-'{}'}

SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
ROOT=$(cd -- "$SCRIPT_DIR/.." && pwd)
# shellcheck source=scripts/db-backup-lib.sh
. "$SCRIPT_DIR/db-backup-lib.sh"

db_load_env "${KEDU_ENV_FILE:-$ROOT/.env}"
DB_URL=${KEDU_APP_DB_URL:-${SUPABASE_DB_URL:-${BACKUP_DB_URL:-}}}
[ -n "$DB_URL" ] || { printf 'record-ops-event: no KEDU_APP_DB_URL\n' >&2; exit 1; }
command -v psql >/dev/null 2>&1 || { printf 'record-ops-event: psql not found\n' >&2; exit 1; }

psql "$DB_URL" -X -q -v ON_ERROR_STOP=1 \
  -v kind="$KIND" -v status="$STATUS" -v duration="$DURATION_MS" -v meta="$METADATA_JSON" <<'SQL'
insert into public.usage_events (kind, status, duration_ms, metadata)
values (:'kind', :'status', :'duration'::int, :'meta'::jsonb);
SQL
