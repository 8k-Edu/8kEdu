"""Supabase (Postgres) access — the agent's persistent memory + shared cache."""
import json
import os
import queue as _queue
import threading as _threading
from pathlib import Path
from typing import Any

import psycopg2
import psycopg2.extras


def load_env():
    env = Path(__file__).resolve().parent.parent / ".env"
    if env.exists():
        for line in env.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, _, v = line.partition("=")
                os.environ.setdefault(k.strip(), v.strip())


def database_url() -> str:
    load_env()
    return os.environ.get("KEDU_APP_DB_URL") or os.environ["SUPABASE_DB_URL"]


def conn():
    return psycopg2.connect(database_url(), connect_timeout=20)


def _one(cur: Any) -> dict[str, Any] | None:
    r = cur.fetchone()
    return dict(r) if r is not None else None


def _one_required(cur: Any) -> dict[str, Any]:
    """For `insert ... returning`: a row is part of the contract, not an option."""
    row = _one(cur)
    if row is None:
        raise RuntimeError("insert ... returning produced no row")
    return row


def ensure_learner(handle: str = "demo") -> Any:
    with conn() as c, c.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute("select user_id from learners where handle=%s", (handle,))
        row = _one(cur)
        if row is not None:
            return row["user_id"]
        cur.execute("insert into learners(handle) values (%s) returning user_id", (handle,))
        c.commit()
        return _one_required(cur)["user_id"]


def get_transcript(video_id):
    """Stored cues for a video, or None. Shared across machines, unlike the disk copy."""
    with conn() as c, c.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute("select cues, provenance from transcripts where video_id=%s", (video_id,))
        row = _one(cur)
        return row["cues"] if row is not None else None


def put_transcript(video_id, cues, provenance="grabber", language="", title="",
                   channel="", grabber_source=""):
    """Keep a transcript for reuse. First writer wins: an ingest transcript is deduped and
    chaptered, so a later collection must not be able to replace it."""
    with conn() as c, c.cursor() as cur:
        # transcripts.video_id references videos(video_id), and collection exists for videos
        # nobody has ingested — so the row they hang off has to be there first.
        cur.execute(
            "insert into videos (video_id, title, channel_name) values (%s,%s,%s)"
            " on conflict (video_id) do nothing", (video_id, title, channel))
        cur.execute(
            "insert into transcripts"
            " (video_id, cues, segment_count, language, title, channel, provenance, grabber_source)"
            " values (%s,%s,%s,%s,%s,%s,%s,%s) on conflict (video_id) do nothing",
            (video_id, json.dumps(cues), len(cues), language, title, channel,
             provenance, grabber_source))
        c.commit()
        return cur.rowcount > 0


def user_billing(handle="demo"):
    """Persistent credit balance. BYOK keys are intentionally not stored in Postgres."""
    uid = ensure_learner(handle)
    with conn() as c, c.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute("select credits from learners where user_id=%s", (uid,))
        row = _one(cur) or {"credits": 0}
        return {"handle": handle, "credits": int(row["credits"]), "has_own_key": False}


def spend_credit(handle, model="", n=1):
    """Atomically debit n credits. Returns the new balance, or None if insufficient."""
    uid = ensure_learner(handle)
    with conn() as c, c.cursor() as cur:
        cur.execute("update learners set credits = credits - %s where user_id=%s and credits >= %s "
                    "returning credits", (n, uid, n))
        row = cur.fetchone()
        if not row:
            return None
        cur.execute("insert into credit_ledger(user_id, delta, reason, model) values (%s,%s,%s,%s)",
                    (uid, -n, "cloud inference", model))
        c.commit()
        return int(row[0])


def refund_credit(handle, model="", n=1):
    uid = ensure_learner(handle)
    with conn() as c, c.cursor() as cur:
        cur.execute("update learners set credits = credits + %s where user_id=%s returning credits", (n, uid))
        balance = int(cur.fetchone()[0])
        cur.execute("insert into credit_ledger(user_id, delta, reason, model) values (%s,%s,%s,%s)",
                    (uid, n, "failed cloud inference refund", model))
        c.commit()
        return balance


# A refund row cancels one use, so a job that failed does not cost the learner a slot.
_DAILY_USE_SQL = ("select coalesce(sum(case when reason=%s then 1 when reason=%s then -1 else 0 end), 0) "
                  "from credit_ledger where user_id=%s and created_at >= date_trunc('day', now())")


def daily_use(handle, reason):
    """How many `reason` uses this learner has today (UTC), net of refunds."""
    uid = ensure_learner(handle)
    with conn() as c, c.cursor() as cur:
        cur.execute(_DAILY_USE_SQL, (reason, reason + " refund", uid))
        return int(cur.fetchone()[0])


def claim_daily_use(handle, reason, limit, model=""):
    """Record one `reason` use in credit_ledger if today's count is under `limit`.
    Returns the new count, or None when the limit is reached. The learner row is locked first
    so two requests at once cannot both take the last slot. delta is 0: a free-tier use
    spends no credits, it is only counted."""
    uid = ensure_learner(handle)
    with conn() as c, c.cursor() as cur:
        cur.execute("select 1 from learners where user_id=%s for update", (uid,))
        cur.execute(_DAILY_USE_SQL, (reason, reason + " refund", uid))
        used = int(cur.fetchone()[0])
        if used >= limit:
            c.rollback()
            return None
        cur.execute("insert into credit_ledger(user_id, delta, reason, model) values (%s,0,%s,%s)",
                    (uid, reason, model))
        c.commit()
        return used + 1


def release_daily_use(handle, reason, model=""):
    uid = ensure_learner(handle)
    with conn() as c, c.cursor() as cur:
        cur.execute("insert into credit_ledger(user_id, delta, reason, model) values (%s,0,%s,%s)",
                    (uid, reason + " refund", model))
        c.commit()


def set_goal(user_id: Any, goal_text: str) -> Any:
    with conn() as c, c.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute("select id from goals where user_id=%s and goal_text=%s and status='active'",
                    (user_id, goal_text))
        row = _one(cur)
        if row is not None:
            return row["id"]
        cur.execute("insert into goals(user_id,goal_text) values (%s,%s) returning id",
                    (user_id, goal_text))
        c.commit()
        return _one_required(cur)["id"]


def active_goal(user_id: Any) -> dict[str, Any] | None:
    with conn() as c, c.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute("select * from goals where user_id=%s and status='active' order by created_at limit 1",
                    (user_id,))
        return _one(cur)


def curriculum(goal_id: Any) -> list[dict[str, Any]]:
    with conn() as c, c.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute("select * from curriculum where goal_id=%s order by seq", (goal_id,))
        return [dict(r) for r in cur.fetchall()]


def ensure_video(video_id: str, title: str = "", channel_name: str = "") -> None:
    """Curriculum.video_id has an FK to videos — make sure the row exists first."""
    with conn() as c, c.cursor() as cur:
        # nullif on insert too, not just on conflict: readers fall back with
        # coalesce(v.title, ...), which '' defeats — an untitled row would render blank.
        cur.execute(
            "insert into videos(video_id,title,channel_name) values (%s,nullif(%s,''),%s) "
            "on conflict (video_id) do update set title=coalesce(nullif(excluded.title,''), videos.title)",
            (video_id, title, channel_name))
        c.commit()


def record_video(video_id: str, owner: str | None = None, source: str = "pipeline",
                 status: str = "processing", title: str = "") -> None:
    """Create or update a video's ownership row (supabase/migrations/*_video_ownership.sql).
    `owner` is an auth.users id. An existing owner and source are never replaced: a YouTube
    video stays a shared pipeline video whoever asks for it next."""
    with conn() as c, c.cursor() as cur:
        cur.execute(
            "insert into videos(video_id, title, owner, source, status) "
            "values (%s, nullif(%s,''), %s, %s, %s) "
            "on conflict (video_id) do update set status=excluded.status, "
            "owner=coalesce(videos.owner, excluded.owner), "
            "title=coalesce(nullif(excluded.title,''), videos.title)",
            (video_id, title, owner, source, status))
        c.commit()


def set_video_status(video_id: str, status: str) -> None:
    with conn() as c, c.cursor() as cur:
        cur.execute("update videos set status=%s where video_id=%s", (status, video_id))
        c.commit()


def upsert_frames(video_id, rows, title=""):
    """rows: [(t_s, storage_path)]. ensure_video first — frames.video_id has an FK to videos
    and a third of the library's frame dirs predate their videos row."""
    if not rows:
        return 0
    ensure_video(video_id, title)
    with conn() as c, c.cursor() as cur:
        cur.executemany(
            "insert into frames(video_id,t_s,storage_path) values (%s,%s,%s) "
            "on conflict (video_id,t_s) do update set storage_path=excluded.storage_path",
            [(video_id, t_s, path) for t_s, path in rows])
        c.commit()
    return len(rows)


def frames_manifest(video_id):
    """frames.json's shape, for machines with no local manifest. Each field comes from its own
    stored column — ingest derives `time` and the filename from the same float differently, so
    reconstructing either from the other mismatches about a third of frames."""
    with conn() as c, c.cursor() as cur:
        cur.execute("select t_s, storage_path from frames where video_id=%s order by t_s", (video_id,))
        return [{"time": float(t_s), "file": path.rsplit("/", 1)[-1]} for t_s, path in cur.fetchall()]


def frames_rows(video_id):
    """t_s → storage_path for everything already published, so a reprocess can skip what it
    already has instead of dropping and re-uploading the lot."""
    with conn() as c, c.cursor() as cur:
        cur.execute("select t_s, storage_path from frames where video_id=%s", (video_id,))
        return {float(t_s): path for t_s, path in cur.fetchall()}


def delete_frames_at(video_id, t_values):
    if not t_values:
        return 0
    with conn() as c, c.cursor() as cur:
        cur.execute("delete from frames where video_id=%s and t_s = any(%s)",
                    (video_id, list(t_values)))
        c.commit()
        return cur.rowcount


def add_to_curriculum(goal_id: Any, video_id: str, rationale: str, title: str = "",
                      channel_name: str = "") -> bool:
    ensure_video(video_id, title, channel_name)
    with conn() as c, c.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute("select 1 from curriculum where goal_id=%s and video_id=%s", (goal_id, video_id))
        if cur.fetchone():
            return False
        cur.execute("select coalesce(max(seq),0)+1 as n from curriculum where goal_id=%s", (goal_id,))
        seq = _one_required(cur)["n"]
        cur.execute("insert into curriculum(goal_id,seq,video_id,rationale,state) values (%s,%s,%s,%s,'planned')",
                    (goal_id, seq, video_id, rationale))
        c.commit()
        return True


def next_unprocessed(goal_id: Any) -> dict[str, Any] | None:
    with conn() as c, c.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute("select * from curriculum where goal_id=%s and state='planned' order by seq limit 1", (goal_id,))
        return _one(cur)


def mark_curriculum(cid: Any, state: str) -> None:
    with conn() as c, c.cursor() as cur:
        cur.execute("update curriculum set state=%s where id=%s", (state, cid))
        c.commit()


# ---------- inference_cache — frame-level moat: identical asks across users never recompute ----------
# The live ask path calls these per request, so they reuse one connection instead of paying
# a ~600ms pooler handshake each time (see the perf baseline). Guarded by a lock because
# uvicorn runs sync endpoints across a threadpool, and a psycopg2 connection isn't
# shareable across concurrent cursors.
_cache_conn = None
_cache_conn_lock = _threading.Lock()


def _cache_connection():
    global _cache_conn
    if _cache_conn is None or _cache_conn.closed:
        _cache_conn = psycopg2.connect(database_url(), connect_timeout=20)
    return _cache_conn


def _drop_cache_connection():
    global _cache_conn
    try:
        if _cache_conn:
            _cache_conn.close()
    except Exception:
        pass
    _cache_conn = None


def cache_get(prompt_hash):
    """Hit → return the stored result and bump the hits counter. Miss → None."""
    with _cache_conn_lock:
        for _attempt in (1, 2):
            try:
                c = _cache_connection()
                with c.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                    cur.execute("select result from inference_cache where prompt_hash=%s", (prompt_hash,))
                    row = cur.fetchone()
                    if not row:
                        c.commit()
                        return None
                    cur.execute("update inference_cache set hits = hits + 1 where prompt_hash=%s",
                                (prompt_hash,))
                c.commit()
                return row["result"]
            except Exception:
                _drop_cache_connection()
        return None


def cache_put(prompt_hash, video_id, model, result):
    with _cache_conn_lock:
        for _attempt in (1, 2):
            try:
                c = _cache_connection()
                with c.cursor() as cur:
                    cur.execute(
                        "insert into inference_cache(cache_key,video_id,model,prompt_hash,result,hits) "
                        "values (%s,%s,%s,%s,%s,0) on conflict (cache_key) do nothing",
                        (prompt_hash, video_id, model, prompt_hash, json.dumps(result)))
                c.commit()
                return
            except Exception:
                _drop_cache_connection()


# ---------- widget_events / usage_events — per-request observability ----------
_WIDGET_EVENT_KEYS = (
    "handle", "video_id", "t_s", "frame_file", "kind",
    "t_cache_lookup_ms", "t_backend_ask_ms", "t_parse_validate_ms", "t_total_ms",
    "cache_hit", "model", "final_model", "model_attempts", "spec_valid", "widget_kind", "error",
    "t_frame_fetch_ms", "frame_source", "inference_method", "country_code", "provider",
    "cost_usd", "usage", "cooldown_skips",
)
_USAGE_EVENT_KEYS = (
    "kind", "handle", "video_id", "status", "frames", "duration_ms",
    "inference_method", "provider", "model", "country_code", "cost_usd", "error", "metadata",
)
_EVENT_TABLES: dict[str, tuple[str, ...]] = {
    "widget_events": _WIDGET_EVENT_KEYS,
    "usage_events": _USAGE_EVENT_KEYS,
}
_JSON_EVENT_KEYS = {"model_attempts", "usage", "metadata"}


def _event_values(keys: tuple[str, ...], payload: dict[str, Any]) -> list[Any]:
    values: list[Any] = []
    for key in keys:
        value = payload.get(key)
        if key == "cooldown_skips" and value is None:
            value = 0
        if key in _JSON_EVENT_KEYS and value is not None:
            value = psycopg2.extras.Json(value)
        values.append(value)
    return values


def _log_event(table: str, keys: tuple[str, ...], payload: dict[str, Any]) -> None:
    cols = ",".join(keys)
    placeholders = ",".join(["%s"] * len(keys))
    values = _event_values(keys, payload)
    try:
        with conn() as c, c.cursor() as cur:
            cur.execute(f"insert into {table}({cols}) values ({placeholders})", values)
            c.commit()
    except Exception:
        pass  # observability must never break the request


def log_widget_event(payload: dict[str, Any]) -> None:
    """Synchronous single-row insert for tests / one-off callers.
    The hot path uses enqueue_widget_event instead."""
    _log_event("widget_events", _WIDGET_EVENT_KEYS, payload)


def log_usage_event(payload: dict[str, Any]) -> None:
    _log_event("usage_events", _USAGE_EVENT_KEYS, payload)


def record_auth_method(handle: str, method: str) -> None:
    """Remember how an auth-* account signed in; never overwrites a known method.
    Creates the learner row on first verified non-anonymous sign-in so account age has a
    real timestamp even for an account that has not spent a credit yet."""
    if not handle or method not in ("google", "email", "anonymous"):
        return
    with conn() as c, c.cursor() as cur:
        cur.execute(
            "update learners set auth_method=%s where handle=%s "
            "and (auth_method is null or auth_method='unknown')",
            (method, handle))
        if cur.rowcount == 0 and method != "anonymous":
            cur.execute("select 1 from learners where handle=%s limit 1", (handle,))
            if cur.fetchone() is None:
                cur.execute("insert into learners(handle, auth_method) values (%s,%s)",
                            (handle, method))
        c.commit()


# One writer thread + one reused connection drains the queue, so the hot path pays only a
# put_nowait instead of a connection handshake per event. See enqueue_widget_event.
_event_q: "_queue.Queue[tuple[str, dict[str, Any]]] | None" = None
_writer_lock = _threading.Lock()
_EVENT_Q_MAX = 1000
_EVENT_BATCH_MAX = 20


def _event_writer(q: "_queue.Queue[tuple[str, dict[str, Any]]]") -> None:
    c = None
    while True:
        batch = [q.get()]
        try:
            while len(batch) < _EVENT_BATCH_MAX:
                batch.append(q.get_nowait())
        except _queue.Empty:
            pass
        grouped: dict[str, list[dict[str, Any]]] = {}
        for table, payload in batch:
            grouped.setdefault(table, []).append(payload)
        for table, payloads in grouped.items():
            keys = _EVENT_TABLES[table]
            cols = ",".join(keys)
            placeholders = ",".join(["%s"] * len(keys))
            sql = f"insert into {table}({cols}) values ({placeholders})"
            try:
                rows = [_event_values(keys, e) for e in payloads]
            except Exception as error:  # noqa: BLE001 - one bad payload must not kill the writer
                print(f"! event writer dropped {len(payloads)} {table} row(s): "
                      f"{type(error).__name__}: {str(error)[:160]}", flush=True)
                continue
            for attempt in (1, 2):  # retry once: the pooler may have dropped an idle connection
                try:
                    if c is None or c.closed:
                        c = psycopg2.connect(database_url(), connect_timeout=20)
                    with c.cursor() as cur:
                        cur.executemany(sql, rows)
                    c.commit()
                    break
                except Exception as error:  # noqa: BLE001 - telemetry must never crash the app
                    try:
                        if c:
                            c.close()
                    except Exception:
                        pass
                    c = None
                    if attempt == 2:
                        print(f"! event writer dropped {len(payloads)} {table} row(s): "
                              f"{type(error).__name__}: {str(error)[:160]}", flush=True)


def _event_queue() -> "_queue.Queue[tuple[str, dict[str, Any]]]":
    global _event_q
    with _writer_lock:
        q = _event_q
        if q is None:
            load_env()
            q = _queue.Queue(maxsize=_EVENT_Q_MAX)
            _event_q = q
            _threading.Thread(target=_event_writer, args=(q,), daemon=True,
                              name="widget-event-writer").start()
        return q


def _enqueue(table: str, payload: dict[str, Any]) -> None:
    q = _event_q
    if q is None:
        q = _event_queue()
    try:
        q.put_nowait((table, payload))
    except _queue.Full:
        pass


def enqueue_widget_event(payload: dict[str, Any]) -> None:
    """Non-blocking hand-off to the writer thread. Drops the event if the queue is full —
    telemetry must never block or OOM the request path."""
    _enqueue("widget_events", payload)


def enqueue_usage_event(payload: dict[str, Any]) -> None:
    _enqueue("usage_events", payload)


def recent_widget_events(handle: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
    """Most recent widget_events, optionally scoped to a handle."""
    with conn() as c, c.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        if bool(handle):
            cur.execute(
                "select * from widget_events where handle=%s order by created_at desc limit %s",
                (handle, limit))
        else:
            cur.execute("select * from widget_events order by created_at desc limit %s", (limit,))
        return [dict(r) for r in cur.fetchall()]


def usage_rows(days: int) -> dict[str, list[dict[str, Any]]]:
    """Raw rows for GET /agent/usage; aggregation stays pure in agent/usage.py."""
    with conn() as c, c.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(
            "select to_char(l.created_at at time zone 'UTC','YYYY-MM-DD') as day, "
            "coalesce(nullif(l.auth_method,''),'unknown') as method, l.handle "
            "from learners l "
            "where l.created_at >= now() - make_interval(days => %s) "
            "and l.handle like 'auth-%%' "
            "and coalesce(l.auth_method,'') <> 'anonymous' "
            "order by l.created_at", (days,))
        accounts = [dict(r) for r in cur.fetchall()]
        cur.execute(
            "select handle, video_id, kind, model, final_model, provider, inference_method, "
            "country_code, cache_hit, spec_valid, widget_kind, error, t_total_ms, "
            "t_backend_ask_ms, cost_usd, usage, model_attempts, cooldown_skips, created_at "
            "from widget_events "
            "where created_at >= now() - make_interval(days => %s) "
            "order by created_at", (days,))
        widget_events = [dict(r) for r in cur.fetchall()]
        cur.execute(
            "select l.handle, "
            "to_char(cl.created_at at time zone 'UTC','YYYY-MM-DD') as day, "
            "coalesce(sum(-cl.delta), 0) as credits_spent "
            "from credit_ledger cl join learners l on l.user_id=cl.user_id "
            "where cl.created_at >= now() - make_interval(days => %s) "
            "group by l.handle, to_char(cl.created_at at time zone 'UTC','YYYY-MM-DD') "
            "order by 2", (days,))
        credit_ledger = [dict(r) for r in cur.fetchall()]
        cur.execute("select handle, credits from learners where handle is not null")
        balances = [dict(r) for r in cur.fetchall()]
        cur.execute(
            "select kind, handle, video_id, status, frames, duration_ms, inference_method, "
            "provider, model, country_code, cost_usd, error, metadata, created_at "
            "from usage_events "
            "where created_at >= now() - make_interval(days => %s) "
            "order by created_at", (days,))
        usage_events = [dict(r) for r in cur.fetchall()]
    return {"accounts": accounts, "widget_events": widget_events,
            "credit_ledger": credit_ledger, "balances": balances,
            "usage_events": usage_events}


# ---------- curator: grow the shared library per genre ----------
def set_video_genre(video_id: str, genre: str, title: str = "", channel_name: str = "") -> None:
    ensure_video(video_id, title, channel_name)
    with conn() as c, c.cursor() as cur:
        cur.execute("update videos set genre=%s where video_id=%s", (genre, video_id))
        c.commit()


def is_cached(video_id: str) -> bool:
    return concepts_count(video_id) > 0


def concepts_count(video_id: str) -> int:
    with conn() as c, c.cursor() as cur:
        cur.execute("select count(*) from concepts where video_id=%s", (video_id,))
        return int(cur.fetchone()[0])


def upsert_concepts(video_id: str, concepts: list[Any], model: str = "nemotron-3-nano-omni",
                    title: str = "") -> int:
    """Replace a video's cached concepts. Shared by tools._upsert_from_disk (host + sandbox)."""
    from agent.contracts import diagnostic_codes, error_diagnostics, validate_spec
    for index, concept in enumerate(concepts):
        errors = error_diagnostics(validate_spec(concept, index=index))
        if errors:
            raise ValueError(
                f"invalid concept spec at index {index}: {', '.join(diagnostic_codes(errors))}")
    ensure_video(video_id, title)
    with conn() as c, c.cursor() as cur:
        cur.execute("delete from concepts where video_id=%s", (video_id,))
        for cc in concepts:
            cur.execute("insert into concepts(video_id,t_s,widget,spec,model) values (%s,%s,%s,%s,%s)",
                        (video_id, cc.get("time"), cc.get("widget"), json.dumps(cc), model))
        c.commit()
    return len(concepts)


def video_genre(video_id):
    """Curator-assigned genre for a video, or None if unknown/uncached (→ caller falls back)."""
    with conn() as c, c.cursor() as cur:
        cur.execute("select genre from videos where video_id=%s", (video_id,))
        row = cur.fetchone()
        return row[0] if row and row[0] else None


def library_stats() -> list[dict[str, Any]]:
    """Per-genre: how many videos are cached, and how many widgets total."""
    with conn() as c, c.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(
            "select coalesce(v.genre,'unknown') as genre, "
            "count(distinct co.video_id) as videos, count(*) as widgets "
            "from concepts co left join videos v on v.video_id=co.video_id "
            "group by coalesce(v.genre,'unknown') order by videos")
        return [dict(r) for r in cur.fetchall()]


def library_videos():
    """Every cached video with its genre, title, and widget count — powers the live gallery."""
    with conn() as c, c.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(
            "select co.video_id, coalesce(v.genre,'unknown') as genre, "
            "coalesce(v.title, co.video_id) as title, coalesce(v.channel_name,'') as channel, "
            "count(*) as widgets, array_agg(distinct co.widget) as widget_kinds "
            "from concepts co left join videos v on v.video_id=co.video_id "
            "where co.widget is not null and co.widget <> 'none' "
            # The gallery is public and an upload's id is what keeps it private (serve.py
            # upload_file). By id, not videos.source, so it holds before the migration too.
            "and co.video_id not like 'up-%' "
            "group by co.video_id, v.genre, v.title, v.channel_name "
            "order by count(*) desc")
        return [dict(r) for r in cur.fetchall()]


def add_channel(user_id: Any, channel_id: str) -> Any:
    with conn() as c, c.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute("select id from monitored_channels where user_id=%s and channel_id=%s",
                    (user_id, channel_id))
        row = _one(cur)
        if row is not None:
            return row["id"]
        cur.execute("insert into monitored_channels(user_id,channel_id) values (%s,%s) returning id",
                    (user_id, channel_id))
        c.commit()
        return _one_required(cur)["id"]


def monitored_channels(user_id: Any) -> list[dict[str, Any]]:
    with conn() as c, c.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute("select * from monitored_channels where user_id=%s order by id", (user_id,))
        return [dict(r) for r in cur.fetchall()]


def mark_channel_checked(cid: Any, last_video_id: str | None) -> None:
    with conn() as c, c.cursor() as cur:
        cur.execute("update monitored_channels set last_checked=now(), last_video_id=%s where id=%s",
                    (last_video_id, cid))
        c.commit()


# ---------- R2: social remix network — public artifacts + votes ----------
def publish_artifact(owner, video_id, t_s, widget, title, spec, remixed_from=None):
    with conn() as c, c.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(
            "insert into artifacts_pub(owner,video_id,t_s,widget,title,spec,remixed_from) "
            "values (%s,%s,%s,%s,%s,%s,%s) returning id",
            (owner, video_id, t_s, widget, title, json.dumps(spec), remixed_from))
        c.commit()
        return _one_required(cur)["id"]


def feed(sort="hot", limit=30):
    order = ("(votes) desc, a.created_at desc" if sort == "hot" else "a.created_at desc")
    with conn() as c, c.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(
            f"select a.*, (select count(*) from votes v where v.artifact_id=a.id) as votes "
            f"from artifacts_pub a order by {order} limit %s", (limit,))
        return [dict(r) for r in cur.fetchall()]


def vote(artifact_id, voter="demo"):
    with conn() as c, c.cursor() as cur:
        cur.execute("insert into votes(artifact_id,voter) values (%s,%s) on conflict do nothing",
                    (artifact_id, voter))
        c.commit()
        cur.execute("select count(*) from votes where artifact_id=%s", (artifact_id,))
        return cur.fetchone()[0]


def fork_artifact(artifact_id, owner="demo"):
    with conn() as c, c.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute("select * from artifacts_pub where id=%s", (artifact_id,))
        src = _one(cur)
    if src is None:
        return None
    spec = src["spec"] if isinstance(src["spec"], dict) else json.loads(src["spec"])
    return publish_artifact(owner, src["video_id"], src["t_s"], src["widget"],
                            f"{src['title']} (remix)", spec, remixed_from=artifact_id)


# ---------- R1: dynamic curriculum — course paths ----------
def create_path(goal_id, label, rationale, video_ids, est_minutes, auto=False):
    with conn() as c, c.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(
            "insert into paths(goal_id,label,rationale,video_ids,est_minutes,auto) "
            "values (%s,%s,%s,%s,%s,%s) returning id",
            (goal_id, label, rationale, video_ids, est_minutes, auto))
        c.commit()
        return _one_required(cur)["id"]


def paths_for_goal(goal_id):
    with conn() as c, c.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute("select * from paths where goal_id=%s order by est_minutes", (goal_id,))
        return [dict(r) for r in cur.fetchall()]


def choose_path(goal_id, path_id, titles=None):
    """Materialize a chosen path into curriculum units (one unit per video)."""
    titles = titles or {}
    with conn() as c, c.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute("select video_ids from paths where id=%s", (path_id,))
        row = _one(cur)
        if row is None:
            return 0
        cur.execute("update goals set chosen_path_id=%s where id=%s", (path_id, goal_id))
        cur.execute("delete from curriculum where goal_id=%s", (goal_id,))
        c.commit()
    for i, vid in enumerate(row["video_ids"], 1):
        add_to_curriculum(goal_id, vid, f"unit {i} of the chosen path", title=titles.get(vid, ""))
        with conn() as c, c.cursor() as cur:
            cur.execute("update curriculum set unit=%s, lesson_title=%s where goal_id=%s and video_id=%s",
                        (i, titles.get(vid, f"Unit {i}"), goal_id, vid))
            c.commit()
    return len(row["video_ids"])


def log_run(user_id: Any, job: str, decided: Any, actions: Any, status: str) -> dict[str, Any]:
    with conn() as c, c.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(
            "insert into runs(user_id,job,decided,actions,status) values (%s,%s,%s,%s,%s) returning id,woke_at",
            (user_id, job, json.dumps(decided), json.dumps(actions), status))
        c.commit()
        return _one_required(cur)


def recent_runs(limit=10):
    with conn() as c, c.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute("select job,woke_at,status,decided from runs order by woke_at desc limit %s", (limit,))
        return [dict(r) for r in cur.fetchall()]


def dashboard_state(user_id, limit=12):
    """Everything the live agent dashboard shows, in one round-trip-ish read.

    Per-learner state (runs, curriculum, goals, channels) is filtered by user_id
    so teammates sharing this Supabase see only their own workspace. The cache
    stats (concepts_cached / videos_cached / infer_hits / infer_entries) stay
    global — that's the moat, shared by design.
    """
    with conn() as c, c.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(
            "select id, job, woke_at, status, decided, actions from runs "
            "where user_id=%s order by woke_at desc limit %s",
            (user_id, limit))
        runs = [dict(r) for r in cur.fetchall()]

        # scope the course to THIS learner's active goal (single-course dashboard view)
        cur.execute(
            "select id from goals where user_id=%s and status='active' "
            "order by created_at limit 1", (user_id,))
        grow = cur.fetchone()
        active_goal_id = grow["id"] if grow else None
        cur.execute(
            "select c.seq, c.video_id, c.rationale, c.state, "
            "coalesce(v.title, c.video_id) as title "
            "from curriculum c left join videos v on v.video_id = c.video_id "
            "where c.goal_id = %s order by c.seq", (active_goal_id,))
        curriculum = [dict(r) for r in cur.fetchall()]

        # the moat: concepts cached once, reusable by every learner at ~0 marginal cost
        cur.execute("select count(*) from concepts")
        concepts_cached = cur.fetchone()["count"]
        cur.execute("select count(distinct video_id) from concepts")
        videos_cached = cur.fetchone()["count"]
        # this learner's cache reuses = their ticks that hit Supabase instead of recomputing
        cur.execute(
            "select count(*) from runs where user_id=%s and actions->>'source' = 'supabase-cache'",
            (user_id,))
        cache_reuses = cur.fetchone()["count"]
        # frame-level cache: identical asks served without a VLM call (global)
        cur.execute("select coalesce(sum(hits),0) as h, count(*) as n from inference_cache")
        ic = cur.fetchone()
        infer_hits, infer_entries = int(ic["h"]), int(ic["n"])

        cur.execute(
            "select goal_text from goals where user_id=%s and status='active' "
            "order by created_at limit 1", (user_id,))
        g = cur.fetchone()
        goal = g["goal_text"] if g else None

        cur.execute(
            "select channel_id, last_checked, last_video_id from monitored_channels "
            "where user_id=%s order by id", (user_id,))
        channels = [dict(r) for r in cur.fetchall()]

        cur.execute(
            "select coalesce(v.genre,'unknown') as genre, count(distinct co.video_id) as videos "
            "from concepts co left join videos v on v.video_id=co.video_id "
            "group by coalesce(v.genre,'unknown') order by videos desc")
        library = [dict(r) for r in cur.fetchall()]

    return {
        "goal": goal,
        "runs": runs,
        "curriculum": curriculum,
        "channels": channels,
        "library": library,
        "cache": {
            "concepts_cached": concepts_cached,
            "videos_cached": videos_cached,
            "reuses": cache_reuses,
            # each reuse serves a full video's widgets to another learner for free
            "widgets_served_free": cache_reuses * (concepts_cached // max(1, videos_cached)),
            # frame-level cache (identical asks across users)
            "infer_hits": infer_hits,
            "infer_entries": infer_entries,
            "hit_rate": round(infer_hits / (infer_hits + infer_entries), 3) if infer_entries else 0.0,
            # a saved VLM call ≈ $0.002 (what the same inference would cost on a cloud VLM)
            "usd_saved": round((cache_reuses * concepts_cached + infer_hits) * 0.002, 2),
        },
    }


# --- sandbox DB path: raw Postgres can't cross the SNI egress proxy, so write via PostgREST ---
if os.environ.get("KEDU_DB_REST") == "1":
    from agent import db_rest as _db_rest

    # Rebind through globals(): ty 1.2.0 rejects `name = other_module.name` for two functions
    # with identical signatures, but this is a deliberate implementation swap.
    for _impl in (
        "ensure_learner", "set_goal", "active_goal", "ensure_video", "set_video_genre",
        "concepts_count", "is_cached", "upsert_concepts", "curriculum", "add_to_curriculum",
        "next_unprocessed", "mark_curriculum", "add_channel", "monitored_channels",
        "mark_channel_checked", "log_run", "library_stats", "record_video", "set_video_status",
    ):
        globals()[_impl] = getattr(_db_rest, _impl)
