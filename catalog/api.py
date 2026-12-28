"""Read side of the catalog for the dashboard: browse HackerTube's areas and categories,
followable feeds, and any video's card, HN discussion and transcript."""
import hashlib
import json
import re
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from typing import Any, Generic, Literal, NamedTuple, TypeVar, cast, overload

from fastapi import APIRouter, Header, Query
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, Response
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

TTL_VIDEO = 600
TTL_OVERVIEW = 600
TTL_CHANNELS = 600
TTL_VIDEOS = 300
TTL_FEEDS = 120
TTL_FEED = 60
TTL_FOLLOWED = 30
CACHE_MAX_ENTRIES = 512

_pool: ThreadedConnectionPool | None = None
_pool_lock = threading.Lock()

# SQL rows are dynamic; callers narrow the fields they read.
Row = dict[str, Any]
CacheKey = tuple[object, ...]
T = TypeVar("T")


class _ResponseEntry(NamedTuple):
    body: bytes
    etag: str


class _TTLCache(Generic[T]):
    def __init__(self, max_entries: int) -> None:
        self._entries: OrderedDict[CacheKey, tuple[float, T]] = OrderedDict()
        self._lock = threading.Lock()
        self._max_entries = max_entries

    def get(self, key: CacheKey) -> T | None:
        now = time.monotonic()
        with self._lock:
            hit = self._entries.get(key)
            if hit is None:
                return None
            expires, value = hit
            if expires <= now:
                self._entries.pop(key, None)
                return None
            self._entries.move_to_end(key)
            return value

    def put(self, key: CacheKey, value: T, ttl: float) -> None:
        now = time.monotonic()
        with self._lock:
            self._entries[key] = (now + ttl, value)
            self._entries.move_to_end(key)
            if len(self._entries) > self._max_entries:
                for stale in [k for k, (expires, _) in self._entries.items() if expires <= now]:
                    del self._entries[stale]
            while len(self._entries) > self._max_entries:
                self._entries.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()


_response_cache: _TTLCache[_ResponseEntry] = _TTLCache(CACHE_MAX_ENTRIES)
_follow_state_cache: _TTLCache[tuple[tuple[str, ...], bool]] = _TTLCache(CACHE_MAX_ENTRIES)


def clear_cache() -> None:
    _response_cache.clear()
    _follow_state_cache.clear()


def _encode_json(data: object) -> bytes:
    return json.dumps(jsonable_encoder(data), ensure_ascii=False, allow_nan=False,
                      separators=(",", ":")).encode("utf-8")


def _etag_matches(header: str | None, etag: str) -> bool:
    if header is None:
        return False
    for candidate in header.split(","):
        tag = candidate.strip()
        if tag == "*":
            return True
        if tag.startswith("W/"):
            tag = tag[2:].strip()
        if tag == etag:
            return True
    return False


def _cached_json(key: CacheKey, ttl: int, private: bool, if_none_match: str | None,
                 produce: Callable[[], object]) -> Response:
    entry = _response_cache.get(key)
    if entry is None:
        data = produce()
        if isinstance(data, Response):
            return data
        body = _encode_json(data)
        entry = _ResponseEntry(body, '"' + hashlib.sha256(body).hexdigest() + '"')
        _response_cache.put(key, entry, ttl)
    headers = {
        "ETag": entry.etag,
        "Cache-Control": (
            f"{'private' if private else 'public'}, max-age={ttl}, "
            f"stale-while-revalidate={max(30, ttl // 5)}"
        ),
    }
    if _etag_matches(if_none_match, entry.etag):
        return Response(status_code=304, headers=headers)
    return Response(content=entry.body, media_type="application/json", headers=headers)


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
            _pool = ThreadedConnectionPool(
                1, 6, store.url(), cursor_factory=RealDictCursor,
                options="-c search_path=public")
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
  ov.summary, ov.key_points, nullif(ov.topic, '') as topic,
  ht.why, ht.content_type, ov.level, ht.shelf_life, ht.score, ht.quote,
  (ht.stats->>'recommenders')::int as recommenders,
  ch.id as channel_id, ch.tier, nullif(to_jsonb(ch)->>'avatar_url', '') as channel_avatar,
  ev.edu_meter,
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
  select e.edu_meter
  from public.video_evals e
  where e.vid = v.vid and e.status = 'ok' and e.edu_meter is not null
  order by e.rubric_version desc, e.created_at desc
  limit 1
) ev on true
"""

# Missing upload dates are treated as very old, so they get no freshness boost.
AGE_DAYS = ("greatest(extract(epoch from (now() - "
            "coalesce(v.published, '1970-01-01'::timestamptz))) / 86400, 0)")

SORTS = {
    "best": "j.priority",
    "views": "v.views desc nulls last",
    "recent": "v.published desc nulls last, yt.rank nulls last, tt.rank desc",
    "long": "v.duration_s desc nulls last",
    # HN recommenders decayed by upload age; last_year and total recommenders break ties.
    "trending": "(greatest(coalesce((ht.stats->>'recommenders')::numeric, 0), 0)"
                f" / power({AGE_DAYS} + 2, 0.5)) desc, "
                "(ht.stats->>'last_year')::int desc nulls last, "
                "(ht.stats->>'recommenders')::int desc nulls last, j.priority",
    # Cards with a summary and key points lead; newer uploads rise within each group.
    "foryou": "(ov.vid is null), v.published desc nulls last, j.priority",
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
def overview(if_none_match: str | None = Header(default=None)) -> Response:
    def load() -> dict[str, object]:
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
    return _cached_json(("overview",), TTL_OVERVIEW, False, if_none_match, load)


@router.get("/channels")
def channels(if_none_match: str | None = Header(default=None)) -> Response:
    def load() -> list[Row]:
        return _query("""
            select ch.id, ch.source, ch.name, ch.url,
              nullif(to_jsonb(ch)->>'avatar_url', '') as avatar_url,
              ch.tier, ch.tag, ch.blurb, ch.featured,
              count(l.vid) as videos, count(l.vid) filter (where j.state = 'done') as transcripts
            from catalog_channel ch left join catalog_listing l on l.channel_id = ch.id
            left join transcript_job j on j.vid = l.vid
            group by ch.id order by ch.seq""")
    return _cached_json(("channels",), TTL_CHANNELS, False, if_none_match, load)


@router.get("/videos")
def videos(source: str = "", area: str = "", category: str = "", channel: str = "",
           tier: str = "", q: str = "", long: bool = False, ready: bool = False,
           news: bool = False, sort: str = "best",
           offset: int = Query(0, ge=0), limit: int = Query(36, ge=1, le=100),
           if_none_match: str | None = Header(default=None)) -> Response:
    key: CacheKey = ("videos", source, area, category, channel, tier, q.strip(), long, ready,
                     news, sort if sort in SORTS else "best", offset, limit)

    def load() -> list[Row]:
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

    return _cached_json(key, TTL_VIDEOS, False, if_none_match, load)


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
  select 'ch:' || ch.id, 'channel', ch.name,
         case when ch.source = 'youtube' then 'YouTube' else 'Tristan Hume' end,
         coalesce(nullif(ch.blurb, ''), 'Videos from ' || ch.name), pch.n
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
# channel.
KIND_ORDER = "array_position(array['area','custom','category','channel'], f.kind)"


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
          limit: int = Query(60, ge=1, le=400),
          authorization: str | None = Header(default=None),
          if_none_match: str | None = Header(default=None)) -> Response:
    """Discover: every followable feed, the most followed first. Yours: the ones you follow
    or made."""
    me = _me(follower, authorization)
    qn = q.strip()
    empty_mine = False
    if mine:
        followed, owns_custom = _follow_state(me)
        empty_mine = not followed and not owns_custom
        if empty_mine:
            key: CacheKey = ("feeds", "mine-empty", qn, limit)
        else:
            key = ("feeds", me, mine, qn, limit)
    else:
        key = ("feeds", me, mine, qn, limit)

    def load() -> list[Row]:
        if empty_mine:
            return []
        where: list[str] = []
        p: dict[str, object] = {"me": me, "limit": limit}
        if mine:
            where.append("(fo.following or (f.kind = 'custom' and f.owner = %(me)s))")
        if qn:
            where.append("(f.name ilike %(q)s or f.description ilike %(q)s)")
            p["q"] = f"%{qn}%"
        return _query(FEEDS + (" where " + " and ".join(where) if where else "")
                      + f" order by followers desc, {KIND_ORDER}, videos desc nulls last"
                        " limit %(limit)s", p)

    return _cached_json(key, TTL_FEEDS, True, if_none_match, load)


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
    clear_cache()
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
    clear_cache()
    row = _query("select count(*) as n from catalog_follow where feed_id = %(f)s",
                 {"f": req.feed_id}, one=True)
    followers = row["n"] if row is not None else 0
    return {"feed_id": req.feed_id, "following": req.on, "followers": followers}


def _follow_state(me: str) -> tuple[tuple[str, ...], bool]:
    key: CacheKey = ("follow-state", me)
    cached = _follow_state_cache.get(key)
    if cached is None:
        rows = _query("""
            select coalesce(array_agg(feed_id order by feed_id), '{}') as feeds,
              exists(select 1 from catalog_feed where owner = %(m)s) as owns_custom
            from catalog_follow where follower = %(m)s""", {"m": me})
        row = rows[0] if rows else {}
        followed = tuple(cast(list[str], row.get("feeds") or []))
        owns_custom = bool(row.get("owns_custom"))
        cached = (followed, owns_custom)
        _follow_state_cache.put(key, cached, TTL_FOLLOWED)
    return cached


def _followed(me: str) -> tuple[str, ...]:
    return _follow_state(me)[0]


@router.get("/feed")
def feed(tab: str = "foryou", follower: str = "", feed_id: str = "", q: str = "",
         offset: int = Query(0, ge=0), limit: int = Query(20, ge=1, le=60),
         authorization: str | None = Header(default=None),
         if_none_match: str | None = Header(default=None)) -> Response:
    """Explore's cards. foryou: the feeds you follow (everything, before you follow any);
    trending: what HN keeps recommending; a feed_id: that one feed."""
    me = _me(follower, authorization)
    qn = q.strip()
    followed: tuple[str, ...] = ()
    if feed_id:
        key: CacheKey = ("feed", "id", feed_id, qn, offset, limit)
    elif tab == "trending":
        key = ("feed", "trending", qn, offset, limit)
    else:
        followed = _followed(me)
        key = ("feed", "foryou", tuple(sorted(followed)), qn, offset, limit)

    def load() -> object:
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
            clauses = [c for c in (_feed_clause(f, p, i) for i, f in enumerate(followed))
                       if c is not None]
            if clauses:
                where.append("(" + " or ".join(clauses) + ")")
            sort = "foryou"
        if qn:
            where.append(MATCHES.format(k="q"))
            p["q"] = f"%{qn}%"
        return _cards(where, p, sort, offset, limit, news=False)

    return _cached_json(key, TTL_FEED, True, if_none_match, load)


@router.get("/video")
def video(vid: str, if_none_match: str | None = Header(default=None)) -> Response:
    if not VID.fullmatch(vid or ""):
        return JSONResponse(status_code=400, content={"error": "not a YouTube video id"})
    def load() -> object:
        card = _query(
            "with card as (" + CARD + " where v.vid = %(v)s) "
            "select card.*, "
            "coalesce((select json_agg(json_build_object("
            "'id', c.id, 'name', c.name, 'area', a.id, 'area_name', a.name"
            ") order by vc.rank) "
            "from catalog_video_category vc "
            "join catalog_category c on c.id = vc.category_id "
            "join catalog_area a on a.id = c.area_id "
            "where vc.vid = card.vid), '[]'::json) as categories, "
            "(select row_to_json(ch) from ("
            "select ch.id, ch.name, ch.url, "
            "nullif(to_jsonb(ch)->>'avatar_url', '') as avatar_url, "
            "ch.tier, ch.tag, ch.blurb "
            "from catalog_listing l join catalog_channel ch on ch.id = l.channel_id "
            "where l.vid = card.vid limit 1) ch) as channel, "
            "coalesce((select json_agg(json_build_object("
            "'hn_comment_id', m.hn_comment_id, 'author', m.author, 'month', m.month, "
            "'story_title', m.story_title, 'stance', m.stance, 'why', m.why, "
            "'quote', m.quote, 'body', m.body"
            f") order by {STANCE_ORDER}, m.month desc) "
            "from hn_mention m where m.vid = card.vid), '[]'::json) as mentions, "
            "coalesce((select json_agg(json_build_object("
            "'vid', rv.vid, 'title', rv.title, 'channel_name', rv.channel_name, "
            "'duration_s', rv.duration_s, 'shared', r.shared"
            ") order by r.shared desc) "
            "from (select related_vid, shared from catalog_related "
            "where vid = card.vid order by shared desc limit 12) r "
            "join catalog_video rv on rv.vid = r.related_vid), '[]'::json) as related, "
            "(select row_to_json(j) from ("
            "select state, attempts, last_status, last_attempt from transcript_job "
            "where vid = card.vid limit 1) j) as job "
            "from card",
            {"v": vid}, one=True)
        if card is None:
            return JSONResponse(status_code=404, content={"error": "not in the catalog", "vid": vid})
        return card

    try:
        return _cached_json(("video", vid), TTL_VIDEO, False, if_none_match, load)
    except store.NotConfigured:
        return JSONResponse(content={"error": "catalog offline", "vid": vid})


quality_router = APIRouter(prefix="/api/quality")


@quality_router.get("/{vid}")
def quality_eval(vid: str):
    if not VID.fullmatch(vid or ""):
        return JSONResponse(status_code=404, content={"ok": False, "error": "not scored"})
    try:
        row = _query(
            "select vid, rubric_version, score, edu_meter, subscores, "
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
