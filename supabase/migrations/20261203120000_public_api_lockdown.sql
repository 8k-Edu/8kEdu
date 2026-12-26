-- The publishable key is served to every browser at /pub/config, but the baseline schema
-- granted anon INSERT/UPDATE/DELETE on every public table and enabled RLS only on videos
-- and frames. That key could therefore rewrite learners, credits and goals, poison the
-- concept cache, or truncate whole tables. Every other browser-facing read goes through
-- serve.py, the agent API, or the private frames bucket with the secret key; only votes
-- are written from the browser.

alter default privileges for role postgres in schema public
  revoke all on tables from anon, authenticated;
alter default privileges for role postgres in schema public
  revoke all on sequences from anon, authenticated;
alter default privileges for role postgres in schema public
  revoke all on routines from anon, authenticated;

revoke all on all sequences in schema public from anon, authenticated;
revoke all on all routines in schema public from anon, authenticated;

revoke all on
  public.artifacts_pub,
  public.concepts,
  public.curriculum,
  public.credit_ledger,
  public.goals,
  public.inference_cache,
  public.learners,
  public.mastery,
  public.monitored_channels,
  public.paths,
  public.runs,
  public.transcripts,
  public.votes,
  public.widget_events,
  public.kg_concept,
  public.kg_frame_link,
  public.kg_edge,
  public.kg_widget_prior,
  public.topic_runs
  from anon, authenticated;

alter table public.artifacts_pub enable row level security;
alter table public.concepts enable row level security;
alter table public.curriculum enable row level security;
alter table public.credit_ledger enable row level security;
alter table public.goals enable row level security;
alter table public.inference_cache enable row level security;
alter table public.learners enable row level security;
alter table public.mastery enable row level security;
alter table public.monitored_channels enable row level security;
alter table public.paths enable row level security;
alter table public.runs enable row level security;
alter table public.transcripts enable row level security;
alter table public.votes enable row level security;
alter table public.widget_events enable row level security;
alter table public.kg_concept enable row level security;
alter table public.kg_frame_link enable row level security;
alter table public.kg_edge enable row level security;
alter table public.kg_widget_prior enable row level security;
alter table public.topic_runs enable row level security;

-- Voting is the one browser write. Counts stay readable by signed-out visitors; a vote is
-- insert-only and must carry the caller's own auth.uid(), so nobody can vote as someone else.
-- Production still holds three older policy names from before this lockdown.
drop policy if exists votes_select on public.votes;
drop policy if exists votes_insert_own on public.votes;
drop policy if exists votes_delete_own on public.votes;
create policy votes_public_read on public.votes
  for select to anon, authenticated
  using (true);

create policy votes_own_insert on public.votes
  for insert to authenticated
  with check (voter = auth.uid()::text);

grant select on public.votes to anon, authenticated;
grant insert (artifact_id, voter) on public.votes to authenticated;

-- anon kept DELETE from the baseline's blanket grant. It had no policy, so RLS already
-- refused it, but the privilege has no reason to exist.
revoke delete on public.videos from anon;
