---
name: kedu-catalog
description: Operate the 8kEdu curated catalog - the HackerTube + TristanTube mirror in local Postgres, the nightly transcript collection through the transcript grabber (IpRoyal proxy), and the summary/key-point cards written with the claude CLI. Use for "how's the collection going", "requeue failures", "refetch", "regenerate overviews", "import the lists again", transcript-grabber 401s, or anything about catalog/*.py and scripts/catalog-nightly.sh.
---

# The 8kEdu catalog

## Where things live

- **Database:** local Postgres, `KEDU_CATALOG_DB_URL=postgresql://kedu:kedu@localhost/kedu_catalog` (in `.env`). `catalog/store.py` refuses to run without it, or if it equals `SUPABASE_DB_URL`. Local first: pushing to Supabase was deliberately left for later.
- **Schema:** `catalog/schema.sql` (videos, channels, categories, listings, related, HN mentions, `transcripts`, `transcript_job`, `catalog_overview`, `catalog_feed`, `catalog_follow`).
- **API:** `catalog/api.py`, mounted at `/api/catalog/*` (`/feed`, `/feeds`, `/follow`, `/videos`, `/video`, `/channels`, `/overview`).
- **UI:** Explore (`app/src/ExploreFeed.jsx`), Library (`app/src/Library.jsx`), study guide (`app/src/StudyGuide.jsx`).

## Nightly collection

Cron: `30 21 * * * /home/projects/8kEdu/scripts/catalog-nightly.sh`. It runs `catalog.collect run` (stops starting new fetches at 01:50 and never runs into the 02:00–03:00 blackout of the other pipelines), then `catalog.overview`. Logs: `data/catalog-collect.log`, `data/catalog-overview.log`.

```bash
uv run python -m catalog.collect report --since "24 hours"   # what last night did
uv run python -m catalog.collect requeue retry               # or no_captions, to try those again
uv run python -m catalog.collect run --limit 50 --workers 2  # a small manual batch
```

Job states and retries: a 502/404 counts as "absent" and only gives up as `no_captions` after three different nights. Timeouts, 429 and 503 are transient and don't count. Breakers end the night on a run of proxy failures.

Calibration on 100 videos: p50 11.7s, p90 30.5s, about 37 KB stored per transcript, and about 1,700 videos a night at 2 workers (about a month for 53k; 4 workers is about two weeks). Raise `--workers` only after checking IpRoyal usage with the user.

## Whole YouTube channels

`catalog/channels.py` follows a channel whole (videos, Shorts, streams) as source `youtube`; each channel is a feed (`ch:youtube:<UC id>`) and a **Channels** tab in the Library.
```bash
uv run python -m catalog.channels add @Fireship https://www.youtube.com/@Vox   # list with yt-dlp, store, queue
uv run python -m catalog.channels list                                         # per-channel transcript progress
```
The nightly script runs `catalog.channels refresh` first, so new uploads join the queue. Channel videos sit in bucket 0 (ahead of Tristan's tiers), each channel taking turns, most viewed first, Shorts last. Followed so far (2026-12-06): Fireship, Johnny Harris, Vox (~4,000 uploads).

## The transcript grabber

`https://dev.perspectivity.co/transcriptgrabber/api/v1/transcript?url=<id>` (`transcripts.py`).
- Auth is **`Authorization: Bearer <KEDU_TRANSCRIPT_KEY>`** only. `X-API-Key` gets a 401 on every video. A 401/403 means the key, not the video, and must not be recorded as "no captions".
- `GET /api/transcript?video=<id>` on serve.py fetches on demand and stores it, so pages can show a transcript for a lecture nobody has run the pipeline on.
- The user's laptop runs its own serve.py for the extension and needs its own `KEDU_TRANSCRIPT_KEY` in its `.env`.

## Overview cards (summary + key points)

`uv run python -m catalog.overview [--limit N] [--workers 2]`, and `--cost` shows token usage by model.
- It uses the **claude CLI on the subscription** (model `haiku`), not OpenRouter: the user rejected OpenRouter on cost.
- Flags that keep each call around 600 tokens instead of about 300k: `claude -p --model haiku --output-format json --tools "" --no-session-persistence --strict-mcp-config --setting-sources "" --disable-slash-commands --system-prompt ...`, run from a temp cwd so the repo's CLAUDE.md isn't loaded.
- `--bare` breaks subscription auth ("Not logged in"), so don't use it.
- Transcripts under `MIN_CHARS` (1,500) are skipped in SQL, because the model makes a card up from the title.
