"""Read side of the catalog for the dashboard: browse HackerTube's areas and categories,
Tristan's tier list, and any video's card, HN discussion and transcript state."""
import re
import threading

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse
from psycopg2.extras import RealDictCursor
from psycopg2.pool import ThreadedConnectionPool

from catalog import store

router = APIRouter(prefix="/api/catalog")
VID = re.compile(r"[A-Za-z0-9_-]{11}")
LONG_S = 40 * 60
STANCE_ORDER = "array_position(array['strong_rec','rec','reference','critical','joke'], m.stance)"

_pool: ThreadedConnectionPool | None = None
_pool_lock = threading.Lock()


def _query(sql: str, params=None, one=False):
    global _pool
    with _pool_lock:
        if _pool is None:
            _pool = ThreadedConnectionPool(1, 6, store.url(), cursor_factory=RealDictCursor)
    c = _pool.getconn()
    try:
        with c.cursor() as cur:
            cur.execute(sql, params or {})
            rows = [dict(r) for r in cur.fetchall()]
        c.rollback()
        return (rows[0] if rows else None) if one else rows
    except Exception:
        c.rollback()
        raise
    finally:
        _pool.putconn(c)


def transcript(vid: str) -> list[dict] | None:
    """Collected cues for `vid`, or None — never raises, so serve.py can always ask."""
    if not VID.fullmatch(vid or ""):
        return None
    try:
        row = _query("select cues from transcripts where video_id = %(v)s", {"v": vid}, one=True)
    except Exception:  # noqa: BLE001 - no catalog database just means no catalog transcript
        return None
    return row["cues"] if row else None


CARD = """
select v.vid, v.title, v.channel_name, v.duration_s, v.views, v.published,
  ht.summary, ht.why, ht.content_type, ht.level, ht.shelf_life, ht.score, ht.quote,
  ch.id as channel_id, ch.tier,
  coalesce(j.state, 'pending') as transcript,
  array_remove(array[case when ht.vid is not null then 'hackertube' end,
                     case when tt.vid is not null then 'tristantube' end], null) as sources
from catalog_video v
left join catalog_listing ht on ht.vid = v.vid and ht.source = 'hackertube'
left join catalog_listing tt on tt.vid = v.vid and tt.source = 'tristantube'
left join catalog_channel ch on ch.id = tt.channel_id
left join transcript_job j on j.vid = v.vid
"""

SORTS = {
    "best": "j.priority",
    "views": "v.views desc nulls last",
    "recent": "v.published desc nulls last, tt.rank desc",
    "long": "v.duration_s desc nulls last",
}


@router.get("/overview")
def overview():
    sources = _query("""
        select s.id, s.name, s.url, s.license, s.attribution, s.imported_at,
          count(l.vid) as videos,
          count(l.vid) filter (where j.state = 'done') as transcripts
        from catalog_source s left join catalog_listing l on l.source = s.id
        left join transcript_job j on j.vid = l.vid
        group by s.id order by s.id""")
    areas = _query("""
        select a.id, a.name, json_agg(json_build_object('id', c.id, 'name', c.name,
          'description', c.description, 'videos', coalesce(n.videos, 0),
          'transcripts', coalesce(n.transcripts, 0)) order by n.videos desc nulls last) as categories,
          sum(coalesce(n.videos, 0))::int as videos
        from catalog_area a join catalog_category c on c.area_id = a.id
        left join (select vc.category_id, count(*) as videos,
                     count(*) filter (where j.state = 'done') as transcripts
                   from catalog_video_category vc left join transcript_job j using (vid)
                   group by 1) n on n.category_id = c.id
        group by a.id order by videos desc""")
    queue = {r["state"]: r["n"] for r in _query(
        "select state, count(*) as n from transcript_job group by 1")}
    return {"sources": sources, "areas": areas, "queue": queue}


@router.get("/channels")
def channels():
    return _query("""
        select ch.id, ch.name, ch.url, ch.tier, ch.tag, ch.blurb, ch.featured,
          count(l.vid) as videos, count(l.vid) filter (where j.state = 'done') as transcripts
        from catalog_channel ch left join catalog_listing l on l.channel_id = ch.id
        left join transcript_job j on j.vid = l.vid
        group by ch.id order by ch.seq""")


@router.get("/videos")
def videos(source: str = "", area: str = "", category: str = "", channel: str = "",
           tier: str = "", q: str = "", long: bool = False, ready: bool = False,
           news: bool = False, sort: str = "best",
           offset: int = Query(0, ge=0), limit: int = Query(36, ge=1, le=100)):
    where, p = [], {"offset": offset, "limit": limit}
    if source == "hackertube":
        where.append("ht.vid is not null")
    elif source == "tristantube":
        where.append("tt.vid is not null")
    if category:
        where.append("exists (select 1 from catalog_video_category vc"
                     " where vc.vid = v.vid and vc.category_id = %(category)s)")
        p["category"] = category
    if area:
        where.append("exists (select 1 from catalog_video_category vc join catalog_category c"
                     " on c.id = vc.category_id where vc.vid = v.vid and c.area_id = %(area)s)")
        p["area"] = area
    if channel:
        where.append("ch.id = %(channel)s")
        p["channel"] = channel
    if tier:
        where.append("ch.tier = %(tier)s")
        p["tier"] = tier
    if q.strip():
        where.append("(v.title ilike %(q)s or v.channel_name ilike %(q)s or ht.summary ilike %(q)s"
                     " or ht.primary_topic ilike %(q)s or %(tag)s = any(ht.tags))")
        p["q"], p["tag"] = f"%{q.strip()}%", q.strip().lower()
    if long:
        where.append(f"v.duration_s >= {LONG_S}")
    if ready:
        where.append("j.state = 'done'")
    if not news:
        where.append("coalesce(ht.shelf_life, '') <> 'news'")
    sql = (CARD + (" where " + " and ".join(where) if where else "")
           + f" order by {SORTS.get(sort, SORTS['best'])} offset %(offset)s limit %(limit)s")
    return _query(sql, p)


@router.get("/video")
def video(vid: str):
    if not VID.fullmatch(vid or ""):
        return JSONResponse(status_code=400, content={"error": "not a YouTube video id"})
    card = _query(CARD + " where v.vid = %(v)s", {"v": vid}, one=True)
    if not card:
        return JSONResponse(status_code=404, content={"error": "not in the catalog", "vid": vid})
    p = {"v": vid}
    card["categories"] = _query("""
        select c.id, c.name, a.id as area, a.name as area_name from catalog_video_category vc
        join catalog_category c on c.id = vc.category_id join catalog_area a on a.id = c.area_id
        where vc.vid = %(v)s order by vc.rank""", p)
    card["channel"] = _query("""
        select ch.id, ch.name, ch.url, ch.tier, ch.tag, ch.blurb from catalog_listing l
        join catalog_channel ch on ch.id = l.channel_id where l.vid = %(v)s""", p, one=True)
    card["mentions"] = _query(f"""
        select m.hn_comment_id, m.author, m.month, m.story_title, m.stance, m.why, m.quote,
          m.body from hn_mention m where m.vid = %(v)s order by {STANCE_ORDER}, m.month desc""", p)
    card["related"] = _query("""
        select v.vid, v.title, v.channel_name, v.duration_s, r.shared from catalog_related r
        join catalog_video v on v.vid = r.related_vid where r.vid = %(v)s
        order by r.shared desc limit 12""", p)
    card["job"] = _query("""select state, attempts, last_status, last_attempt from transcript_job
        where vid = %(v)s""", p, one=True)
    return card
