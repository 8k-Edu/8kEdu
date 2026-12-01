-- Who a video belongs to, where it came from, and how far processing got (8KE-32).
--
-- Every existing row becomes a public pipeline video (owner null, source 'pipeline',
-- status 'ready'), so the committed sample and the agent's library read exactly as before.
-- Only uploads are private. serve.py and the agent write through the service role or a
-- direct Postgres connection, both of which bypass RLS; see agent/db.py record_video.
--
-- Precondition: agent/db_rest.py (the contained sandbox) must run with SUPABASE_SECRET_KEY.
-- It falls back to the publishable key, and that key can no longer write this table.

alter table public.videos
  add column if not exists owner uuid references auth.users(id) on delete set null,
  add column if not exists created_at timestamptz not null default now(),
  add column if not exists source text not null default 'pipeline',
  add column if not exists status text not null default 'ready';

alter table public.videos drop constraint if exists videos_source_check;
alter table public.videos add constraint videos_source_check
  check (source in ('upload', 'pipeline'));
alter table public.videos drop constraint if exists videos_status_check;
alter table public.videos add constraint videos_status_check
  check (status in ('queued', 'processing', 'ready', 'failed'));
-- An upload with no owner would fall under the public-read rule below.
alter table public.videos drop constraint if exists videos_upload_has_owner;
alter table public.videos add constraint videos_upload_has_owner
  check (source <> 'upload' or owner is not null);

create index if not exists videos_owner_idx on public.videos(owner) where owner is not null;

alter table public.videos enable row level security;

drop policy if exists videos_public_read on public.videos;
create policy videos_public_read on public.videos
  for select to anon, authenticated
  using (source = 'pipeline' or owner is null or owner = auth.uid());

drop policy if exists videos_owner_update on public.videos;
create policy videos_owner_update on public.videos
  for update to authenticated
  using (source = 'upload' and owner = auth.uid())
  with check (source = 'upload' and owner = auth.uid());

drop policy if exists videos_owner_delete on public.videos;
create policy videos_owner_delete on public.videos
  for delete to authenticated
  using (source = 'upload' and owner = auth.uid());

-- No insert policy: new rows come from the service role. The old blanket grants also carried
-- TRUNCATE, which RLS does not filter, so those go.
revoke truncate, references, trigger on public.videos from anon, authenticated;
revoke insert on public.videos from anon, authenticated;
-- Ownership and provenance are the server's to set, even on a row the caller owns.
revoke update on public.videos from anon, authenticated;
grant update (title) on public.videos to authenticated;
