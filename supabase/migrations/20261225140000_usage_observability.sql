-- Freemium usage observability inside Supabase (8KE-148): per-request inference
-- method/country/cost on widget_events, auth method on learners, and a private
-- usage_events log for ingest/analyze lifecycle. Private tables: service_role only.

alter table public.widget_events
  add column if not exists inference_method text,
  add column if not exists country_code text,
  add column if not exists provider text,
  add column if not exists cost_usd numeric(12, 6),
  add column if not exists usage jsonb,
  add column if not exists cooldown_skips integer not null default 0;

alter table public.learners
  add column if not exists auth_method text;

create table if not exists public.usage_events (
  id bigserial primary key,
  kind text not null,
  handle text,
  video_id text,
  status text,
  frames integer,
  duration_ms integer,
  inference_method text,
  provider text,
  model text,
  country_code text,
  cost_usd numeric(12, 6),
  error text,
  metadata jsonb,
  created_at timestamptz not null default now()
);

create index if not exists usage_events_time_idx on public.usage_events (created_at desc);
create index if not exists usage_events_handle_time_idx on public.usage_events (handle, created_at desc);

alter table public.usage_events enable row level security;
revoke all on public.usage_events from anon, authenticated;
grant all on public.usage_events to service_role;
grant usage, select on all sequences in schema public to service_role;
