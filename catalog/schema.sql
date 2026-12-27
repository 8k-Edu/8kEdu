-- The curated-video catalog: what HackerTube and TristanTube list, and the transcripts we have
-- collected for it. Lives in its own database (KEDU_CATALOG_DB_URL), never the production one.
-- Idempotent: catalog/importer.py applies it on every run.

create table if not exists catalog_source (
  id          text primary key,
  name        text not null,
  url         text not null,
  license     text not null,
  attribution text not null,
  imported_at timestamptz,
  version     text
);

create table if not exists catalog_area (
  id     text primary key,
  source text not null references catalog_source(id),
  name   text not null,
  seq    int  not null
);

create table if not exists catalog_category (
  id          text primary key,
  area_id     text not null references catalog_area(id),
  name        text not null,
  description text not null default '',
  seq         int  not null
);
create index if not exists catalog_category_area on catalog_category(area_id);

create table if not exists catalog_channel (
  id       text primary key,
  source   text not null references catalog_source(id),
  name     text not null,
  url      text not null default '',
  tier     text,
  tag      text,
  avatar_url text not null default '',
  blurb    text,
  featured boolean not null default false,
  seq      int not null
);
alter table catalog_channel add column if not exists avatar_url text not null default '';

-- One row per YouTube video, whichever source listed it; the sources' views of it live in
-- catalog_listing, so a video both sites recommend is still one video.
create table if not exists catalog_video (
  vid          text primary key check (vid ~ '^[A-Za-z0-9_-]{11}$'),
  title        text not null,
  channel_name text not null default '',
  duration_s   int,
  views        bigint,
  published    timestamptz
);
create index if not exists catalog_video_views on catalog_video(views desc nulls last);
create index if not exists catalog_video_published on catalog_video(published desc nulls last);
create index if not exists catalog_video_duration on catalog_video(duration_s desc nulls last);

create table if not exists catalog_listing (
  source        text not null references catalog_source(id),
  vid           text not null references catalog_video(vid),
  rank          int  not null,
  channel_id    text references catalog_channel(id),
  score         real,
  summary       text,
  why           text,
  content_type  text,
  level         text,
  shelf_life    text,
  primary_topic text,
  tags          text[] not null default '{}',
  quote         jsonb,
  stats         jsonb,
  primary key (source, vid)
);
create index if not exists catalog_listing_channel on catalog_listing(channel_id);
create index if not exists catalog_listing_vid on catalog_listing(vid, channel_id);

create table if not exists catalog_video_category (
  vid         text not null references catalog_video(vid),
  category_id text not null references catalog_category(id),
  rank        int  not null,
  primary key (vid, category_id)
);
create index if not exists catalog_video_category_cat on catalog_video_category(category_id);

create table if not exists catalog_related (
  vid         text not null references catalog_video(vid),
  related_vid text not null references catalog_video(vid),
  shared      int  not null,
  primary key (vid, related_vid)
);
create index if not exists catalog_related_shared on catalog_related(vid, shared desc);

-- HN comments that link a video: the seed of the discussion shown beside it. ODC-BY, so every
-- row keeps its permalink and author for attribution.
create table if not exists hn_mention (
  hn_comment_id bigint not null,
  vid           text   not null references catalog_video(vid),
  author        text   not null,
  month         text   not null,
  story_title   text   not null default '',
  stance        text   not null,
  why           text   not null default '',
  quote         text   not null default '',
  body          text   not null default '',
  primary key (hn_comment_id, vid)
);
create index if not exists hn_mention_vid on hn_mention(vid);

-- Same columns as production's transcripts table, so pushing is a straight copy.
create table if not exists transcripts (
  video_id       text primary key,
  cues           jsonb not null default '[]',
  segment_count  int,
  language       text,
  title          text,
  channel        text,
  provenance     text,
  grabber_source text,
  created_at     timestamptz not null default now()
);

-- The collection queue. A job is never deleted: its state is the record of what happened.
create table if not exists transcript_job (
  vid          text primary key references catalog_video(vid),
  priority     bigint not null,
  state        text   not null default 'pending'
               check (state in ('pending', 'retry', 'done', 'no_captions')),
  attempts     int    not null default 0,
  nights       date[] not null default '{}',
  last_status  int,
  last_error   text,
  last_attempt timestamptz,
  next_try     timestamptz
);
create index if not exists transcript_job_due on transcript_job(state, next_try, priority);
create index if not exists transcript_job_priority on transcript_job(priority);

create table if not exists transcript_attempt (
  id      bigint generated always as identity primary key,
  vid     text not null,
  at      timestamptz not null default now(),
  status  int,
  outcome text not null,
  error   text,
  ms      int,
  cues    int,
  bytes   int,
  source  text
);
create index if not exists transcript_attempt_at on transcript_attempt(at);

-- What a lecture teaches, written from its transcript. HackerTube ships a summary for its own
-- videos; this is what gives the other 47k a card worth reading, and every video key points.
create table if not exists catalog_overview (
  vid        text primary key references catalog_video(vid),
  summary    text   not null,
  key_points text[] not null default '{}',
  topic      text,
  level      text,
  model      text   not null,
  in_tokens  int,
  out_tokens int,
  created_at timestamptz not null default now()
);
create index if not exists catalog_overview_created on catalog_overview(created_at);

-- Feeds people follow on Explore. Areas, categories and channels are feeds already (ids like
-- "cat:<id>", "ch:<channel id>"); only feeds someone writes themselves need a row here.
create table if not exists catalog_feed (
  id          bigint generated always as identity primary key,
  name        text not null,
  description text not null default '',
  keywords    text not null,
  area_id     text references catalog_area(id),
  owner       text not null,
  created_at  timestamptz not null default now()
);
create index if not exists catalog_feed_owner on catalog_feed(owner);

-- `follower` is a per-browser id until accounts reach the catalog.
create table if not exists catalog_follow (
  feed_id    text not null,
  follower   text not null,
  created_at timestamptz not null default now(),
  primary key (feed_id, follower)
);
create index if not exists catalog_follow_follower on catalog_follow(follower);

create table if not exists public.video_evals (
  vid text not null,
  rubric_version text not null,
  status text not null default 'ok',
  score integer,
  edu_meter text,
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
create index if not exists video_evals_ok_idx
  on public.video_evals (vid, rubric_version desc, created_at desc)
  where status = 'ok' and edu_meter is not null;

-- In Supabase, `public` is reachable through the REST API: RLS with no policy
-- keeps these backend-only. `transcripts` is left as the production migrations define it.
alter table catalog_source enable row level security;
alter table catalog_area enable row level security;
alter table catalog_category enable row level security;
alter table catalog_channel enable row level security;
alter table catalog_video enable row level security;
alter table catalog_listing enable row level security;
alter table catalog_video_category enable row level security;
alter table catalog_related enable row level security;
alter table hn_mention enable row level security;
alter table transcript_job enable row level security;
alter table transcript_attempt enable row level security;
alter table catalog_overview enable row level security;
alter table catalog_feed enable row level security;
alter table catalog_follow enable row level security;
alter table public.video_evals enable row level security;
