"""Mirror HackerTube and TristanTube into the catalog database and queue every video for a
transcript.

  uv run python -m catalog.importer                 # download both, import, queue
  uv run python -m catalog.importer --raw DIR       # re-import files already downloaded

Idempotent: re-running refreshes listings and priorities but never resets a job's history.
"""
import argparse
import json
from datetime import date
from pathlib import Path
from typing import Any

from psycopg2.extras import Json, execute_values

from catalog import sources, store

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_RAW = ROOT / "data" / "catalog-raw"

# Lower runs sooner. Evergreen HN picks first, then Tristan's tiers, then what a lecture
# assistant has least use for: news-of-the-week, music and comedy.
LOW_VALUE_TYPES = {"music", "comedy"}
TIER_BUCKET = {"S": 1, "A": 1, "B": 2, "C": 3, "D": 4}
LAST_BUCKET = 5
BUCKET_SPAN = 10_000_000


def bucket(listing: sources.Record) -> int:
    if listing["source"] == "hackertube":
        if listing.get("shelf_life") == "news" or listing.get("content_type") in LOW_VALUE_TYPES:
            return LAST_BUCKET
        return 0
    if listing["source"] == "youtube":  # channels followed whole (catalog/channels.py)
        return 0
    return TIER_BUCKET.get(listing.get("tier") or "", 4)


def priorities(listings: list[sources.Record]) -> dict[str, int]:
    """vid → priority. Within a bucket HackerTube keeps its own score order; Tristan's channels
    take turns, each most-watched first, so a wordless channel (Primitive Technology, Kiwami
    Japan) cannot fill a whole stretch of the night with caption-less videos.
    A video both list takes its better slot."""
    per_channel: dict[str, list[sources.Record]] = {}
    for listing in listings:
        if listing["source"] != "hackertube":
            per_channel.setdefault(listing.get("channel_id") or "", []).append(listing)
    turn = {}
    for rows in per_channel.values():
        # Shorts last: a 40-second clip is the least useful transcript a channel has.
        rows.sort(key=lambda l: (l.get("content_type") == "short", -(l.get("views") or 0), l["rank"]))
        turn.update({l["vid"]: i for i, l in enumerate(rows)})
    ranked: dict[int, list[tuple[tuple[int, ...], str]]] = {}
    for listing in listings:
        b = bucket(listing)
        if listing["source"] == "hackertube":
            key = (0, listing["rank"])
        else:
            key = (1, turn[listing["vid"]], -(listing.get("views") or 0), listing["rank"])
        ranked.setdefault(b, []).append((key, listing["vid"]))
    out: dict[str, int] = {}
    for b, rows in ranked.items():
        for i, (_, vid) in enumerate(sorted(rows)):
            p = b * BUCKET_SPAN + i
            out[vid] = min(p, out.get(vid, p))
    return out


def _upsert(cur, table: str, rows: list[sources.Record], key: tuple[str, ...],
            update: tuple[tuple[str, str], ...] = (), page: int = 2000):
    if not rows:
        return
    cols = list(rows[0])
    values = [[Json(r[c]) if isinstance(r[c], dict) else r[c] for c in cols] for r in rows]
    conflict = f"on conflict ({', '.join(key)}) "
    conflict += ("do update set " + ", ".join(f"{c} = {expr}" for c, expr in update)
                 if update else "do nothing")
    execute_values(cur, f"insert into {table} ({', '.join(cols)}) values %s {conflict}",
                   values, page_size=page)


def _replace(cur, table: str, rows: list[sources.Record], key: tuple[str, ...]):
    """Overwrite every column but the key — the source is the truth for what it lists."""
    if rows:
        _upsert(cur, table, rows, key,
                tuple((c, f"excluded.{c}") for c in rows[0] if c not in key))


def load(c, cat: sources.Catalog) -> None:
    sid = cat.source["id"]
    with c.cursor() as cur:
        src = {**cat.source, "version": cat.version}
        cur.execute(
            "insert into catalog_source (id, name, url, license, attribution, imported_at, version)"
            " values (%(id)s, %(name)s, %(url)s, %(license)s, %(attribution)s, now(), %(version)s)"
            " on conflict (id) do update set name=excluded.name, url=excluded.url,"
            " license=excluded.license, attribution=excluded.attribution,"
            " imported_at=now(), version=excluded.version", src)
        _replace(cur, "catalog_area", cat.areas, ("id",))
        _replace(cur, "catalog_category", cat.categories, ("id",))
        _replace(cur, "catalog_channel", cat.channels, ("id",))
        # A video both sources list keeps whichever knows more about it.
        _upsert(cur, "catalog_video", cat.videos, ("vid",), (
            ("title", "excluded.title"),
            ("channel_name", "coalesce(nullif(excluded.channel_name, ''), catalog_video.channel_name)"),
            ("duration_s", "coalesce(excluded.duration_s, catalog_video.duration_s)"),
            ("views", "coalesce(excluded.views, catalog_video.views)"),
            ("published", "coalesce(excluded.published, catalog_video.published)")))
        cur.execute("delete from catalog_listing where source = %s", (sid,))
        _upsert(cur, "catalog_listing", cat.listings, ("source", "vid"))
        if sid == "hackertube":
            cur.execute("delete from catalog_video_category")
            _upsert(cur, "catalog_video_category", cat.video_categories, ("vid", "category_id"))
            cur.execute("delete from catalog_related")
            _upsert(cur, "catalog_related", cat.related, ("vid", "related_vid"))
            _replace(cur, "hn_mention", cat.mentions, ("hn_comment_id", "vid"))
    c.commit()


def queue(c) -> int:
    """Seed or re-prioritise a job per video. History (attempts, state) is never touched."""
    with c.cursor() as cur:
        cur.execute(
            "select l.source, l.vid, l.rank, l.channel_id, l.shelf_life, l.content_type, ch.tier, v.views"
            " from catalog_listing l join catalog_video v using (vid)"
            " left join catalog_channel ch on ch.id = l.channel_id")
        prio = priorities([dict(r) for r in cur.fetchall()])
        execute_values(cur, "insert into transcript_job (vid, priority) values %s"
                       " on conflict (vid) do update set priority = excluded.priority",
                       list(prio.items()), page_size=5000)
        # Anything already held (an earlier run, or a lecture ingested by hand) is done.
        cur.execute("update transcript_job j set state = 'done' from transcripts t"
                    " where t.video_id = j.vid and j.state <> 'done'")
    c.commit()
    return len(prio)


def counts(c) -> dict[str, Any]:
    with c.cursor() as cur:
        cur.execute("""select
            (select count(*) from catalog_listing where source='hackertube') as hackertube_videos,
            (select count(*) from catalog_area) as areas,
            (select count(*) from catalog_category) as categories,
            (select count(*) from catalog_channel) as tristantube_channels,
            (select count(*) from catalog_listing where source='tristantube') as tristantube_videos,
            (select count(*) from catalog_video) as unique_videos,
            (select count(*) from hn_mention) as hn_mentions,
            (select count(*) from transcript_job) as jobs""")
        return dict(cur.fetchone())


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--raw", type=Path, default=None,
                    help="import files already downloaded here instead of fetching")
    args = ap.parse_args(argv)
    raw = args.raw or DEFAULT_RAW / date.today().isoformat()
    if not args.raw:
        print(f"downloading into {raw}")
        sources.download_tristantube(raw / "tristantube")
        sources.download_hackertube(raw / "hackertube")
    catalogs = [sources.read_tristantube(raw / "tristantube"),
                sources.read_hackertube(raw / "hackertube")]
    with store.connect() as c:
        store.apply_schema(c)
        for cat in catalogs:
            load(c, cat)
            print(f"{cat.source['name']}: {len(cat.listings)} videos")
        queue(c)
        print(json.dumps(counts(c), indent=1))


if __name__ == "__main__":
    main()
