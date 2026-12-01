-- Collected lecture transcripts, so a video is fetched from the grabber service once and
-- reused by every later request — its live fetches cost proxy bandwidth.
--
-- `transcripts` already exists in the baseline schema with just (video_id, cues), so this adds
-- the collection metadata rather than creating the table. provenance matters because the rows
-- are not equal: an ingest transcript is deduped and chaptered and must never be replaced by a
-- later collection.
--
-- Note the baseline's foreign key to videos(video_id): a transcript cannot be stored for a
-- video that has no videos row, and collection exists precisely for videos nobody has ingested.
-- agent/db.py therefore writes a minimal videos row first, from the grabber's own metadata.

alter table public.transcripts add column if not exists segment_count  int not null default 0;
alter table public.transcripts add column if not exists language       text;
alter table public.transcripts add column if not exists title          text;
alter table public.transcripts add column if not exists channel        text;
alter table public.transcripts add column if not exists provenance     text not null default 'grabber';
alter table public.transcripts add column if not exists grabber_source text;
alter table public.transcripts add column if not exists fetched_at     timestamptz not null default now();

create index if not exists transcripts_fetched_at_idx on public.transcripts (fetched_at desc);
