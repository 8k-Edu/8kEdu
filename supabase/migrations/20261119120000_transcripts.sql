-- Collected lecture transcripts, so a video is fetched from the grabber service once and
-- reused by every later request — its live fetches cost proxy bandwidth.
--
-- provenance records where a row came from, because they are not equal: an ingest transcript
-- is deduped and chaptered, so it must never be replaced by a later collection.

create table if not exists transcripts (
  video_id       text primary key,
  cues           jsonb not null,
  segment_count  int not null default 0,
  language       text,
  title          text,
  channel        text,
  provenance     text not null default 'grabber',  -- 'ingest' | 'grabber' | 'extension'
  grabber_source text,                             -- what the service said: cache | archive | live
  fetched_at     timestamptz not null default now()
);

create index if not exists transcripts_fetched_at_idx on transcripts (fetched_at desc);
