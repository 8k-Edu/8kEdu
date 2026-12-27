"""Read side of the catalog for the dashboard: browse HackerTube's areas and categories,
Tristan's tier list, followable feeds, and any video's card, HN discussion and transcript."""
import re
import threading
from typing import Any, Literal, cast, overload

from fastapi import APIRouter, Header, Query
from fastapi.responses import JSONResponse
from psycopg2.extras import RealDictCursor
from psycopg2.pool import ThreadedConnectionPool
from pydantic import BaseModel

from agent import identity
from catalog import store

router = APIRouter(prefix="/api/catalog")
VID = re.compile(r"[A-Za-z0-9_-]{11}")
FOLLOWER = re.compile(r"[A-Za-z0-9_-]{8,64}")
LONG_S = 40 * 60
STANCE_ORDER = "array_position(array['strong_rec','rec','reference','critical','joke'], m.stance)"

_pool: ThreadedConnectionPool | None = None
_pool_lock = threading.Lock()

# SQL rows are dynamic; callers narrow the fields they read.
Row = dict[str, Any]


@overload
def _query(sql: str, params: dict[str, object] | None = None, *,
           one: Literal[True], write: bool = False) -> Row | None: ...
@overload
def _query(sql: str, params: dict[str, object] | None = None, *,
           one: Literal[False] = False, write: bool = False) -> list[Row]: ...
def _query(sql: str, params: dict[str, object] | None = None, one: bool = False,
           write: bool = False) -> Row | None | list[Row]:
    global _pool
    with _pool_lock:
        if _pool is None:
            _pool = ThreadedConnectionPool(1, 6, store.url(), cursor_factory=RealDictCursor)
    c = _pool.getconn()
    try:
        with c.cursor() as cur:
            cur.execute(sql, params or {})
            rows: list[Row] = [dict(r) for r in cur.fetchall()] if cur.description else []
        c.commit() if write else c.rollback()
        return (rows[0] if rows else None) if one else rows
    except Exception:
        c.rollback()
        raise
    finally:
        _pool.putconn(c)


def transcript(vid: str) -> list[Row] | None:
    """Collected cues for `vid`, or None — never raises, so serve.py can always ask."""
    if not VID.fullmatch(vid or ""):
        return None
    try:
        row = _query("select cues from transcripts where video_id = %(v)s", {"v": vid}, one=True)
    except Exception:  # noqa: BLE001 - no catalog database just means no catalog transcript
        return None
    if row is None:
        return None
    return cast(list[Row], row["cues"])


CARD = """
select v.vid, v.title, v.channel_name, v.duration_s, v.views, v.published,
  coalesce(ht.summary, ov.summary) as summary, ov.key_points, coalesce(ht.primary_topic, ov.topic) as topic,
  ht.why, ht.content_type, coalesce(ht.level, ov.level) as level, ht.shelf_life, ht.score, ht.quote,
  (ht.stats->>'recommenders')::int as recommenders,
  ch.id as channel_id, ch.tier,
  ev.edu_meter, ev.tier as edu_meter_tier,
  coalesce(j.state, 'pending') as transcript,
  array_remove(array[case when ht.vid is not null then 'hackertube' end,
                     case when tt.vid is not null then 'tristantube' end,
                     case when yt.vid is not null then 'youtube' end], null) as sources
from catalog_video v
left join catalog_listing ht on ht.vid = v.vid and ht.source = 'hackertube'
left join catalog_listing tt on tt.vid = v.vid and tt.source = 'tristantube'
left join catalog_listing yt on yt.vid = v.vid and yt.source = 'youtube'
left join catalog_channel ch on ch.id = coalesce(tt.channel_id, yt.channel_id)
left join transcript_job j on j.vid = v.vid
left join catalog_overview ov on ov.vid = v.vid
left join lateral (
  select e.edu_meter, e.tier
  from public.video_evals e
  where e.vid = v.vid and e.status = 'ok' and e.edu_meter is not null
  order by e.rubric_version desc, e.created_at desc
  limit 1
) ev on true
"""

SORTS = {
    "best": "j.priority",
    "views": "v.views desc nulls last",
    "recent": "v.published desc nulls last, yt.rank nulls last, tt.rank desc",
    "long": "v.duration_s desc nulls last",
    # What HN keeps recommending lately, then the cards worth reading.
    "trending": "(ht.stats->>'last_year')::int desc nulls last, "
                "(ht.stats->>'recommenders')::int desc nulls last, j.priority",
    # A card with a summary and key points reads better than a bare title, so those lead.
    "foryou": "(ov.vid is null and ht.summary is null), (ov.vid is null), j.priority",
}

IN_CATEGORY = ("exists (select 1 from catalog_video_category vc"
               " where vc.vid = v.vid and vc.category_id = %({k})s)")
IN_AREA = ("exists (select 1 from catalog_video_category vc join catalog_category c"
           " on c.id = vc.category_id where vc.vid = v.vid and c.area_id = %({k})s)")
MATCHES = ("(v.title ilike %({k})s or v.channel_name ilike %({k})s or ht.summary ilike %({k})s"
           " or ov.summary ilike %({k})s or ht.primary_topic ilike %({k})s or ov.topic ilike %({k})s)")


def _feed_clause(feed_id: str, p: dict[str, object], n: int) -> str | None:
    """SQL for one feed's videos, with its parameters added to `p` under unique names."""
    kind, _, ref = feed_id.partition(":")
    k = f"f{n}"
    if kind == "cat":
        p[k] = ref
        return IN_CATEGORY.format(k=k)
    if kind == "area":
        p[k] = ref
        return IN_AREA.format(k=k)
    if kind == "ch":
        p[k] = ref
        return f"ch.id = %({k})s"
    if kind == "tier":
        p[k] = ref
        return f"ch.tier = %({k})s"
    if kind == "custom" and ref.isdigit():
        feed = _query("select keywords, area_id from catalog_feed where id = %(i)s",
                      {"i": int(ref)}, one=True)
        if feed is None:
            return None
        words = [w.strip() for w in feed["keywords"].split(",") if w.strip()][:12]
        if not words:
            return None
        parts = []
        for i, word in enumerate(words):
            p[f"{k}w{i}"] = f"%{word}%"
            parts.append(MATCHES.format(k=f"{k}w{i}"))
        clause = "(" + " or ".join(parts) + ")"
        if feed["area_id"]:
            p[f"{k}a"] = feed["area_id"]
            clause = f"({clause} and {IN_AREA.format(k=f'{k}a')})"
        return clause
    return None


def _cards(where: list[str], p: dict[str, object], sort: str, offset: int, limit: int,
           news: bool):
    if not news:
        where = where + ["coalesce(ht.shelf_life, '') <> 'news'"]
    p.update(offset=offset, limit=limit)
    sql = (CARD + (" where " + " and ".join(where) if where else "")
           + f" order by {SORTS.get(sort, SORTS['best'])} offset %(offset)s limit %(limit)s")
    return _query(sql, p)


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
        select ch.id, ch.source, ch.name, ch.url, ch.tier, ch.tag, ch.blurb, ch.featured,
          count(l.vid) as videos, count(l.vid) filter (where j.state = 'done') as transcripts
        from catalog_channel ch left join catalog_listing l on l.channel_id = ch.id
        left join transcript_job j on j.vid = l.vid
        group by ch.id order by ch.seq""")


@router.get("/videos")
def videos(source: str = "", area: str = "", category: str = "", channel: str = "",
           tier: str = "", q: str = "", long: bool = False, ready: bool = False,
           news: bool = False, sort: str = "best",
           offset: int = Query(0, ge=0), limit: int = Query(36, ge=1, le=100)):
    where: list[str] = []
    p: dict[str, object] = {}
    if source == "hackertube":
        where.append("ht.vid is not null")
    elif source == "tristantube":
        where.append("tt.vid is not null")
    elif source == "youtube":
        where.append("yt.vid is not null")
    if category:
        where.append(IN_CATEGORY.format(k="category"))
        p["category"] = category
    if area:
        where.append(IN_AREA.format(k="area"))
        p["area"] = area
    if channel:
        where.append("ch.id = %(channel)s")
        p["channel"] = channel
    if tier:
        where.append("ch.tier = %(tier)s")
        p["tier"] = tier
    if q.strip():
        where.append(f"({MATCHES.format(k='q')} or %(tag)s = any(ht.tags))")
        p["q"], p["tag"] = f"%{q.strip()}%", q.strip().lower()
    if long:
        where.append(f"v.duration_s >= {LONG_S}")
    if ready:
        where.append("j.state = 'done'")
    return _cards(where, p, sort, offset, limit, news)


# ── feeds ────────────────────────────────────────────────────────────────────────────────

FEEDS = """
with follows as (select feed_id, count(*) as followers,
                        bool_or(follower = %(me)s) as following
                 from catalog_follow group by feed_id),
per_cat as (select category_id, count(*) as n from catalog_video_category group by 1),
per_area as (select c.area_id, count(distinct vc.vid) as n from catalog_video_category vc
               join catalog_category c on c.id = vc.category_id group by 1),
per_channel as (select channel_id, count(*) as n from catalog_listing
                where channel_id is not null group by 1),
feeds as (
  select 'area:' || a.id as id, 'area' as kind, a.name, 'HackerTube' as owner,
         'Everything HN recommends in ' || lower(a.name) as description, pa.n as videos
  from catalog_area a left join per_area pa on pa.area_id = a.id
  union all
  select 'cat:' || c.id, 'category', c.name, 'HackerTube', c.description, pc.n
  from catalog_category c left join per_cat pc on pc.category_id = c.id
  union all
  select 'tier:' || ch.tier, 'tier', ch.tier || '-tier channels', 'Tristan Hume',
         'Every channel Tristan ranks ' || ch.tier || '-tier', sum(pch.n)
  from catalog_channel ch left join per_channel pch on pch.channel_id = ch.id
  where ch.tier is not null group by ch.tier
  union all
  select 'ch:' || ch.id, 'channel', ch.name,
         case when ch.source = 'youtube' then 'YouTube' else 'Tristan Hume' end,
         coalesce(nullif(ch.blurb, ''), ch.tier || '-tier on Tristan''s list'), pch.n
  from catalog_channel ch left join per_channel pch on pch.channel_id = ch.id
  union all
  select 'custom:' || f.id, 'custom', f.name, f.owner,
         coalesce(nullif(f.description, ''), 'Videos about ' || f.keywords), null
  from catalog_feed f
)
select f.*, coalesce(fo.followers, 0) as followers, coalesce(fo.following, false) as following
from feeds f left join follows fo on fo.feed_id = f.id
"""

# Among equally followed feeds, broad ones first: an area is a better first follow than a single
# channel, and Tristan's S tier than his D tier.
KIND_ORDER = ("array_position(array['area','custom','category','tier','channel'], f.kind),"
              " case when f.kind = 'tier' then f.id end")


def _browser_follower(follower: str) -> str:
    """A per-browser label for signed-out visitors. `auth-` is reserved for verified
    sessions so a client cannot name itself after an account."""
    return follower if FOLLOWER.fullmatch(follower or "") and not follower.startswith("auth-") else ""


def _caller(follower: str, authorization: str | None = None) -> tuple[str, bool]:
    """(follower key, whether a bearer token was verified). A bad token yields no key."""
    if identity.bearer(authorization):
        verified = identity.verify(authorization)
        if verified is None:
            return "", False
        handle = verified["handle"]
        return (handle if isinstance(handle, str) else ""), True
    return _browser_follower(follower), False


def _me(follower: str, authorization: str | None = None) -> str:
    return _caller(follower, authorization)[0]


@router.get("/feeds")
def feeds(follower: str = "", q: str = "", mine: bool = False,
          limit: int = Query(60, ge=1, le=400), authorization: str | None = Header(default=None)):
    """Discover: every followable feed, the most followed first. Yours: the ones you follow
    or made."""
    me = _me(follower, authorization)
    where: list[str] = []
    p: dict[str, object] = {"me": me, "limit": limit}
    if mine:
        where.append("(fo.following or (f.kind = 'custom' and f.owner = %(me)s))")
    if q.strip():
        where.append("(f.name ilike %(q)s or f.description ilike %(q)s)")
        p["q"] = f"%{q.strip()}%"
    rows = _query(FEEDS + (" where " + " and ".join(where) if where else "")
                  + f" order by followers desc, {KIND_ORDER}, videos desc nulls last"
                    " limit %(limit)s", p)
    return rows


class NewFeed(BaseModel):
    name: str
    keywords: str
    description: str = ""
    area_id: str | None = None
    follower: str


@router.post("/feeds")
def create_feed(req: NewFeed, authorization: str | None = Header(default=None)):
    me, verified = _caller(req.follower, authorization)
    if identity.bearer(authorization) and not verified:
        return JSONResponse(status_code=401, content={"error": "session expired — sign in again"})
    name, words = req.name.strip()[:80], req.keywords.strip()[:300]
    if not me or not name or not words:
        return JSONResponse(status_code=400, content={"error": "a feed needs a name and keywords"})
    row = _query("""insert into catalog_feed (name, description, keywords, area_id, owner)
                    values (%(n)s, %(d)s, %(k)s, %(a)s, %(o)s) returning id""",
                 {"n": name, "d": req.description.strip()[:300], "k": words,
                  "a": req.area_id or None, "o": me}, one=True, write=True)
    if row is None:
        return JSONResponse(status_code=500, content={"error": "could not create the feed"})
    feed_id = f"custom:{row['id']}"
    _query("insert into catalog_follow (feed_id, follower) values (%(f)s, %(m)s) on conflict do nothing",
           {"f": feed_id, "m": me}, write=True)
    return {"id": feed_id}


class Follow(BaseModel):
    feed_id: str
    follower: str
    on: bool = True


@router.post("/follow")
def follow(req: Follow, authorization: str | None = Header(default=None)):
    me, verified = _caller(req.follower, authorization)
    if identity.bearer(authorization) and not verified:
        return JSONResponse(status_code=401, content={"error": "session expired — sign in again"})
    if not me or _feed_clause(req.feed_id, {}, 0) is None:
        return JSONResponse(status_code=400, content={"error": "unknown feed"})
    if req.on:
        _query("insert into catalog_follow (feed_id, follower) values (%(f)s, %(m)s)"
               " on conflict do nothing", {"f": req.feed_id, "m": me}, write=True)
    else:
        _query("delete from catalog_follow where feed_id = %(f)s and follower = %(m)s",
               {"f": req.feed_id, "m": me}, write=True)
    row = _query("select count(*) as n from catalog_follow where feed_id = %(f)s",
                 {"f": req.feed_id}, one=True)
    followers = row["n"] if row is not None else 0
    return {"feed_id": req.feed_id, "following": req.on, "followers": followers}


@router.get("/feed")
def feed(tab: str = "foryou", follower: str = "", feed_id: str = "", q: str = "",
         offset: int = Query(0, ge=0), limit: int = Query(20, ge=1, le=60),
         authorization: str | None = Header(default=None)):
    """Explore's cards. foryou: the feeds you follow (everything, before you follow any);
    trending: what HN keeps recommending; a feed_id: that one feed."""
    me = _me(follower, authorization)
    where: list[str] = []
    p: dict[str, object] = {}
    if feed_id:
        clause = _feed_clause(feed_id, p, 0)
        if clause is None:
            return JSONResponse(status_code=404, content={"error": "unknown feed"})
        where.append(clause)
        sort = "foryou"
    elif tab == "trending":
        where.append("ht.vid is not null")
        sort = "trending"
    else:
        followed = [r["feed_id"] for r in _query(
            "select feed_id from catalog_follow where follower = %(m)s", {"m": me})]
        clauses = [c for c in (_feed_clause(f, p, i) for i, f in enumerate(followed))
                   if c is not None]
        if clauses:
            where.append("(" + " or ".join(clauses) + ")")
        sort = "foryou"
    if q.strip():
        where.append(MATCHES.format(k="q"))
        p["q"] = f"%{q.strip()}%"
    return _cards(where, p, sort, offset, limit, news=False)


@router.get("/video")
def video(vid: str):
    if not VID.fullmatch(vid or ""):
        return JSONResponse(status_code=400, content={"error": "not a YouTube video id"})
    card = _query(CARD + " where v.vid = %(v)s", {"v": vid}, one=True)
    if card is None:
        return JSONResponse(status_code=404, content={"error": "not in the catalog", "vid": vid})
    p: dict[str, object] = {"v": vid}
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


quality_router = APIRouter(prefix="/api/quality")


@quality_router.get("/{vid}")
def quality_eval(vid: str):
    if not VID.fullmatch(vid or ""):
        return JSONResponse(status_code=404, content={"ok": False, "error": "not scored"})
    try:
        row = _query(
            "select vid, rubric_version, score, edu_meter, tier, subscores, "
            "important_moments, widgets, strengths, issues, judge_model, created_at "
            "from public.video_evals "
            "where vid = %(vid)s and status = 'ok' and edu_meter is not null "
            "order by rubric_version desc, created_at desc limit 1",
            {"vid": vid}, one=True)
    except Exception:
        return JSONResponse(status_code=503, content={"ok": False, "error": "quality store unavailable"})
    if row is None:
        return JSONResponse(status_code=404, content={"ok": False, "error": "not scored"})
    scored = row.get("created_at")
    return {
        "ok": True,
        "vid": vid,
        "edu_meter": row.get("edu_meter"),
        "tier": row.get("tier"),
        "score": row.get("score"),
        "rubric_version": row.get("rubric_version"),
        "scored_at": scored.isoformat() if hasattr(scored, "isoformat") else str(scored or ""),
        "subscores": row.get("subscores") or {},
        "weights": {"correctness": 40, "interactivity": 20, "usefulness": 25, "coverage": 15},
        "widgets": row.get("widgets") or {},
        "important_moments": row.get("important_moments") or [],
        "strengths": row.get("strengths") or [],
        "issues": row.get("issues") or [],
        "judge_model": row.get("judge_model"),
    }
