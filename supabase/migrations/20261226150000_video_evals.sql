-- EDU-METER scores per analyzed video (8KE-185/186): latest rubric row per vid drives the
-- public Explore meter and /api/quality/<vid>. Service-role only; clients never read this table.

create table if not exists public.video_evals (
  vid text not null,
  rubric_version text not null,
  status text not null default 'ok',
  score integer,
  edu_meter text,
  tier text,
  subscores jsonb not null default '{}'::jsonb,
  important_moments jsonb not null default '[]'::jsonb,
  widgets jsonb not null default '{}'::jsonb,
  strengths jsonb not null default '[]'::jsonb,
  issues jsonb not null default '[]'::jsonb,
  evidence jsonb not null default '{}'::jsonb,
  input_hash text,
  judge_model text,
  runtime_ms integer,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  primary key (vid, rubric_version)
);

create index if not exists video_evals_latest_idx
  on public.video_evals (vid, rubric_version desc, created_at desc);

alter table public.video_evals enable row level security;
revoke all on public.video_evals from anon, authenticated;
grant all on public.video_evals to service_role;
