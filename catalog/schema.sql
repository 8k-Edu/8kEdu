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

create table if not exists catalog_channel (
  id       text primary key,
  source   text not null references catalog_source(id),
  name     text not null,
  url      text not null default '',
  tier     text,
  tag      text,
  blurb    text,
  featured boolean not null default false,
  seq      int not null
);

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
