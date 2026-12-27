#!/usr/bin/env bash
# Asserts that a database built from supabase/migrations matches what those migrations
# promise: every file applied and recorded, the expected tables and columns present, RLS on
# every public table, and the publishable key locked out of everything but videos and votes.
# Applies nothing. Run it after `supabase start` on a fresh volume (see ci.yml).
#
#   scripts/verify-migrations.sh                      # against `supabase start` on :54322
#   MIGRATION_DB_URL=postgresql://host/db scripts/verify-migrations.sh
set -euo pipefail

ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
MIGRATIONS="$ROOT/supabase/migrations"
PSQL=${KEDU_PSQL:-psql}
DB_URL=${MIGRATION_DB_URL:-postgresql://postgres:postgres@127.0.0.1:54322/postgres}
FAILED=0

die() { printf 'error: %s\n' "$*" >&2; exit 1; }

command -v "$PSQL" >/dev/null 2>&1 || die "psql not found; install postgresql-client"
[[ -n $DB_URL ]] || die "MIGRATION_DB_URL is empty"
[[ $DB_URL =~ ^postgres(ql)?:// ]] || die "MIGRATION_DB_URL must start with postgresql://"

check() { # check <label> <query returning one row per problem>
  local out
  if ! out=$("$PSQL" "$DB_URL" -X -q -A -t -v ON_ERROR_STOP=1 -c "$2" 2>&1); then
    printf '  FAIL  %s\n%s\n' "$1" "$(printf '%s' "$out" | sed 's/^/        /')"
    FAILED=1
    return
  fi
  if [[ -n $out ]]; then
    printf '  FAIL  %s\n%s\n' "$1" "$(printf '%s' "$out" | sed 's/^/        /')"
    FAILED=1
  else
    printf '  ok    %s\n' "$1"
  fi
}

mapfile -t files < <(find "$MIGRATIONS" -maxdepth 1 -name '*.sql' -print | LC_ALL=C sort)
((${#files[@]} > 0)) || die "no migrations in $MIGRATIONS"

versions=()
for f in "${files[@]}"; do
  base=${f##*/}
  [[ $base =~ ^[0-9]{14}_[a-z0-9_]+\.sql$ ]] \
    || die "migration name must be <14-digit version>_<name>.sql, got $base"
  versions+=("${base%%_*}")
done

# SQL list literal for the local versions, e.g. ('20260101000000'),('20260102000000').
values=$(printf "('%s')," "${versions[@]}")
values=${values%,}

private_tables="('artifacts_pub'),('concepts'),('curriculum'),('credit_ledger'),('frames'),
  ('goals'),('inference_cache'),('learners'),('mastery'),('monitored_channels'),('paths'),
  ('runs'),('transcripts'),('usage_events'),('video_evals'),('widget_events'),('kg_concept'),
  ('kg_frame_link'),('kg_edge'),('kg_widget_prior'),('topic_runs')"

echo "checking $DB_URL against ${#files[@]} migrations"
check "migration history table exists" "
  select 'missing supabase_migrations.schema_migrations'
  where to_regclass('supabase_migrations.schema_migrations') is null"
check "every migration is applied and recorded" "
  select v.version from (values $values) as v(version)
  where not exists (
    select 1 from supabase_migrations.schema_migrations m where m.version = v.version)"
check "expected tables exist" "
  select t.name from (values
    ('artifacts_pub'),('concepts'),('credit_ledger'),('curriculum'),('frames'),('goals'),
    ('inference_cache'),('kg_concept'),('kg_edge'),('kg_frame_link'),('kg_widget_prior'),
    ('learners'),('mastery'),('monitored_channels'),('paths'),('runs'),('topic_runs'),
    ('transcripts'),('usage_events'),('video_evals'),('videos'),('votes'),('widget_events')) as t(name)
  where to_regclass('public.' || t.name) is null"
check "columns added by later migrations exist" "
  select c.tbl || '.' || c.col from (values
    ('videos','owner'),('videos','created_at'),('videos','source'),('videos','status'),
    ('learners','credits'),('learners','auth_method'),('credit_ledger','delta'),
    ('frames','storage_path'),
    ('transcripts','segment_count'),('transcripts','language'),('transcripts','title'),
    ('transcripts','channel'),('transcripts','provenance'),('transcripts','grabber_source'),
    ('transcripts','fetched_at'),
    ('widget_events','t_frame_fetch_ms'),('widget_events','frame_source'),
    ('widget_events','inference_method'),('widget_events','country_code'),
    ('widget_events','provider'),('widget_events','cost_usd'),('widget_events','usage'),
    ('widget_events','cooldown_skips'),
    ('video_evals','edu_meter'),('video_evals','tier'),('video_evals','subscores'),
    ('video_evals','important_moments'),('video_evals','strengths'),('video_evals','issues'),
    ('video_evals','evidence'),('video_evals','judge_model')) as c(tbl,col)
  where not exists (
    select 1 from information_schema.columns
    where table_schema = 'public' and table_name = c.tbl and column_name = c.col)"
check "videos carries the source and status checks" "
  select v.conname from (values ('videos_source_check'),('videos_status_check')) v(conname)
  where not exists (
    select 1 from pg_constraint
    where conrelid = 'public.videos'::regclass and conname = v.conname)"

check "every public table has RLS enabled" "
  select c.relname from pg_class c
  where c.relnamespace = 'public'::regnamespace and c.relkind = 'r' and not c.relrowsecurity"
check "videos has its read, owner-update and owner-delete policies" "
  select p.polname from (values
    ('videos_public_read'),('videos_owner_update'),('videos_owner_delete')) p(polname)
  where not exists (
    select 1 from pg_policies
    where schemaname = 'public' and tablename = 'videos' and policyname = p.polname)"
check "votes has exactly the public read and own insert policies" "
  select 'votes policies: ' || string_agg(policyname, ', ' order by policyname)
  from pg_policies where schemaname = 'public' and tablename = 'votes'
  having array_agg(policyname::text order by policyname)
    is distinct from array['votes_own_insert','votes_public_read']"
check "frames has no policy (reads are server-side only)" "
  select 'frames policy: ' || policyname
  from pg_policies where schemaname = 'public' and tablename = 'frames'"

check "clients hold no privilege on private tables" "
  select t.name || ' -> ' || r.role
  from (values $private_tables) t(name), (values ('anon'),('authenticated')) r(role)
  where has_table_privilege(r.role, 'public.' || t.name,
          'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
     or has_any_column_privilege(r.role, 'public.' || t.name, 'SELECT,INSERT,UPDATE')"
check "anon can only read videos and votes" "
  select 'anon has ' || p.priv || ' on ' || t.name
  from (values ('videos'),('votes')) t(name),
       (values ('INSERT'),('UPDATE'),('DELETE'),('TRUNCATE')) p(priv)
  where has_table_privilege('anon', 'public.' || t.name, p.priv)
  union all
  select 'anon cannot select ' || t.name
  from (values ('videos'),('votes')) t(name)
  where not has_table_privilege('anon', 'public.' || t.name, 'SELECT')"
check "authenticated reads and deletes videos, but only updates the title" "
  select msg from (select case
    when not has_table_privilege('authenticated','public.videos','SELECT')
      then 'missing SELECT on videos'
    when not has_table_privilege('authenticated','public.videos','DELETE')
      then 'missing DELETE on videos'
    when has_table_privilege('authenticated','public.videos','INSERT')
      then 'authenticated can INSERT videos'
    when has_table_privilege('authenticated','public.videos','UPDATE')
      then 'authenticated can UPDATE a whole videos row'
    when not has_column_privilege('authenticated','public.videos','title','UPDATE')
      then 'missing UPDATE(title) on videos'
  end as msg) s where msg is not null"
check "authenticated votes without update or delete" "
  select msg from (select case
    when not has_column_privilege('authenticated','public.votes','voter','INSERT')
      then 'missing INSERT(artifact_id, voter) on votes'
    when has_table_privilege('authenticated','public.votes','UPDATE')
      then 'authenticated can UPDATE votes'
    when has_table_privilege('authenticated','public.votes','DELETE')
      then 'authenticated can DELETE votes'
  end as msg) s where msg is not null"
check "clients cannot use public sequences" "
  select c.relname || ' -> ' || r.role
  from pg_class c, (values ('anon'),('authenticated')) r(role)
  where c.relnamespace = 'public'::regnamespace and c.relkind = 'S'
    and has_sequence_privilege(r.role, c.oid, 'USAGE')"
check "new tables do not inherit client grants" "
  select r.rolname || ' default ' || d.defaclobjtype::text
  from pg_default_acl d
  join pg_namespace n on n.oid = d.defaclnamespace
  cross join lateral aclexplode(d.defaclacl) a
  join pg_roles r on r.oid = a.grantee
  where n.nspname = 'public' and pg_get_userbyid(d.defaclrole) = 'postgres'
    and r.rolname in ('anon','authenticated')"

check "frames bucket is private with the expected limits" "
  select 'frames bucket missing or misconfigured'
  where not exists (
    select 1 from storage.buckets
    where id = 'frames' and public = false and file_size_limit = 4194304
      and allowed_mime_types = array['image/jpeg'])"

if ((FAILED)); then
  printf '\nschema check failed\n' >&2
  exit 1
fi
printf '\nschema ok: %d migrations applied and verified\n' "${#files[@]}"
