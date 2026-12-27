"""8kEdu agent dashboard API — read-only Supabase view + a live heartbeat trigger.

Lightweight (no VLM load): powers the /agent dashboard that lets judges SEE the
autonomy — the heartbeat runs feed, the curriculum building itself, the cache moat,
and the containment status.

Run:  uv run --with fastapi --with uvicorn --with psycopg2-binary agent/api.py
      GET  /agent/state       → runs + curriculum + cache stats + containment
      POST /agent/tick        → fire one heartbeat now (for the live demo)
      GET  /agent/containment → policy status from the scoutclaw sandbox
      GET  /agent/xposts      → recent X post attempts (agent/xpost.py)
"""
import argparse
import json
import os
import re
import subprocess
import sys
import urllib.request
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from agent import db, health, identity, kg, quality, tools, usage as usage_obs
from agent.redact import redact

# Load .env early so AGENT_HANDLE (and everything else) is set before routes fire.
db.load_env()

app = FastAPI()
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

ROOT = Path(__file__).resolve().parent.parent
DOCKER_HOST = "unix:///var/run/docker.sock"


def _handle() -> str:
    """Learner identity for this process. Isolates state on a shared Supabase."""
    return os.environ.get("AGENT_HANDLE", "demo")


def _failed(route: str, exc: Exception, message: str) -> str:
    """Clients get a fixed message; the redacted detail goes to the server log only."""
    print(f"! {route}: {type(exc).__name__}: {redact(exc, 400)}", file=sys.stderr)
    return message


def _caller(authorization: str | None) -> dict[str, Any] | None:
    if not isinstance(authorization, str) or not authorization.strip():
        return None
    verified = identity.verify(authorization)
    if verified is None:
        raise HTTPException(status_code=401, detail="session expired — sign in again")
    return verified


def _require_operator(authorization: str | None) -> dict[str, Any]:
    verified = _caller(authorization)
    if verified is None:
        raise HTTPException(status_code=401, detail="sign in required")
    if not identity.is_operator(verified):
        raise HTTPException(status_code=403, detail="operator access required")
    return verified


def _owner(authorization: str | None) -> str:
    """Who a published artifact belongs to. Anonymous publishing stays open, but cannot
    claim a signed-in user's handle."""
    verified = _caller(authorization)
    if verified is None:
        return "anon"
    handle = verified.get("handle")
    return handle if isinstance(handle, str) else "anon"


def _voter(authorization: str | None, supplied: str) -> str:
    verified = _caller(authorization)
    if verified is not None:
        uid = verified.get("uid")
        if isinstance(uid, str):
            return uid
    return f"anon:{(supplied or 'demo').strip()[:64]}"


@app.get("/agent/health")
def healthcheck():
    return health.payload()


@app.get("/agent/state")
def state():
    try:
        user_id = db.ensure_learner(_handle())
        return {"ok": True, **db.dashboard_state(user_id)}
    except Exception as e:
        return {"ok": False, "error": _failed("/agent/state", e, "dashboard state unavailable")}


@app.post("/agent/tick")
def tick(authorization: str | None = Header(default=None)):
    """Fire one heartbeat and return the decision — the agent wakes on demand for the demo."""
    _require_operator(authorization)
    from agent import loop
    try:
        user_id = db.ensure_learner(_handle())
        goal = db.active_goal(user_id)
        if goal is None:
            goal = {"id": db.set_goal(user_id, "master transformers from Karpathy's lecture"),
                    "goal_text": "master transformers from Karpathy's lecture"}
        decision = loop.tick(user_id, goal)
        return {"ok": True, "decision": decision}
    except Exception as e:
        return {"ok": False, "error": _failed("/agent/tick", e, "heartbeat failed")}


_containment_cache = {"data": None}


@app.get("/pub/config")
def pub_config():
    """Public Supabase config for the browser client (anon key is public by design)."""
    return {"url": os.environ.get("SUPABASE_URL", ""),
            "anon_key": os.environ.get("SUPABASE_PUBLISHABLE_KEY", "")}


@app.get("/agent/xposts")
def xposts(limit: int = 20):
    """Recent X post attempts, newest first, from the append-only log (agent/xpost.py)."""
    from agent import xpost
    return {"ok": True, "posts": xpost.recent(max(1, min(limit, 200)))}


@app.get("/agent/evals")
def evals(limit: int = 20):
    try:
        return {"ok": True, "evals": quality.recent_local_evals(max(1, min(limit, 200)))}
    except Exception as e:
        return {"ok": False, "error": _failed("/agent/evals", e, "evals unavailable"), "evals": []}


@app.get("/agent/analysis")
def analysis_reports(limit: int = 20):
    try:
        from agent import analysis_pipeline
        return {"ok": True,
                "reports": analysis_pipeline.recent_analysis_reports(max(1, min(limit, 200)))}
    except Exception as e:
        return {"ok": False, "error": _failed("/agent/analysis", e, "analysis reports unavailable"),
                "reports": []}


@app.get("/agent/library")
def library():
    """Cached videos grouped by genre — the live gallery, grown by the curator."""
    try:
        return {"ok": True, "videos": db.library_videos()}
    except Exception as e:
        return {"ok": False, "error": _failed("/agent/library", e, "library unavailable"), "videos": []}


def _pctile(sorted_values, p):
    if not sorted_values:
        return None
    idx = min(len(sorted_values) - 1, int(round((p / 100.0) * (len(sorted_values) - 1))))
    return sorted_values[idx]


@app.get("/agent/perf")
def perf(limit: int = 50, scope: str = "mine", authorization: str | None = Header(default=None)):
    """Recent widget_events + p50/p90/p99. scope='mine' filters to AGENT_HANDLE; anything
    else is the global view and needs an operator."""
    if scope != "mine":
        _require_operator(authorization)
    try:
        handle = _handle() if scope == "mine" else None
        events = db.recent_widget_events(handle=handle, limit=limit)
        totals = sorted([e["t_total_ms"] for e in events if e.get("t_total_ms") is not None])
        vlms = sorted([e["t_backend_ask_ms"] for e in events
                       if e.get("t_backend_ask_ms") is not None and not e.get("cache_hit")])
        hit_rate = round(sum(1 for e in events if e.get("cache_hit")) / len(events), 3) if events else 0.0
        # Only cold requests resolve a frame at all, so rates are over those, not every event.
        cold = [e for e in events if e.get("frame_source")]
        fetches = sorted([e["t_frame_fetch_ms"] for e in cold
                          if e.get("frame_source") == "remote" and e.get("t_frame_fetch_ms") is not None])

        def rate(src):
            return round(sum(1 for e in cold if e["frame_source"] == src) / len(cold), 3) if cold else 0.0

        return {
            "ok": True,
            "handle": handle,
            "count": len(events),
            "events": events,
            "aggregates": {
                "cache_hit_rate": hit_rate,
                "t_total_p50_ms": _pctile(totals, 50),
                "t_total_p90_ms": _pctile(totals, 90),
                "t_total_p99_ms": _pctile(totals, 99),
                "t_backend_ask_p50_ms": _pctile(vlms, 50),
                "t_backend_ask_p90_ms": _pctile(vlms, 90),
                "frame_fetch_p50_ms": _pctile(fetches, 50),
                "frame_remote_rate": rate("remote"),
                "frame_recover_rate": rate("recovered"),
                "frame_miss_rate": rate("miss"),
            },
        }
    except Exception as e:
        return {"ok": False, "error": _failed("/agent/perf", e, "performance data unavailable"),
                "events": [], "aggregates": {}}


@app.get("/agent/usage")
def usage(days: int = 7, authorization: str | None = Header(default=None)):
    """Operator-only freemium usage aggregates over Supabase telemetry (8KE-148)."""
    _require_operator(authorization)
    window = max(1, min(days, 90))
    try:
        return {"ok": True, **usage_obs.aggregate_usage(db.usage_rows(window), window)}
    except Exception as e:
        return {"ok": False, "error": _failed("/agent/usage", e, "usage data unavailable")}


# vllm-metal exposes a Prometheus /metrics endpoint per engine (vision :8000, brain :8001).
# We scrape both, keep only the handful of fields the live dashboard renders, and hide the
# port topology from the browser (avoids CORS + lets the client stay engine-agnostic).
_VLLM_METRICS_ENGINES = {"vision": 8000, "brain": 8001}
_VLLM_METRIC_LINE = re.compile(
    r'^vllm:(?P<name>[^\s{]+)(?:\{(?P<labels>[^}]*)\})?\s+(?P<value>[-+]?\d+(?:\.\d*)?(?:[eE][-+]?\d+)?)\s*$'
)
_VLLM_KEEP = {
    "num_requests_running", "num_requests_waiting",
    "kv_cache_usage_perc",
    "generation_tokens_total", "prompt_tokens_total",
    "prefix_cache_queries_total", "prefix_cache_hits_total",
    "mm_cache_queries_total", "mm_cache_hits_total",
    "num_preemptions_total",
}


def _scrape_vllm(port: int, timeout: float = 0.6) -> dict[str, Any] | None:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/metrics", timeout=timeout) as r:
            text = r.read().decode("utf-8", errors="replace")
    except Exception:
        return None
    out: dict[str, Any] = {}
    for line in text.splitlines():
        if not line or line.startswith("#"):
            continue
        m = _VLLM_METRIC_LINE.match(line)
        if not m:
            continue
        name, labels, value = m.group("name"), m.group("labels") or "", float(m.group("value"))
        if name in _VLLM_KEEP:
            out[name] = value
        elif name == "engine_sleep_state" and 'sleep_state="awake"' in labels:
            out["awake"] = int(value)
        elif name == "request_success_total":
            out["success_total"] = out.get("success_total", 0.0) + value
        elif name == "num_requests_running" and "model_name=" in labels:
            pass
        if "model_name" not in out:
            mn = re.search(r'model_name="([^"]+)"', labels)
            if mn:
                out["model_name"] = mn.group(1)
    return out or None


@app.get("/agent/vllm_metrics")
def vllm_metrics():
    """Snapshot of vllm-metal engine metrics for the live dashboard. Fails soft per engine."""
    return {"ok": True, "engines": {name: _scrape_vllm(port) for name, port in _VLLM_METRICS_ENGINES.items()}}


@app.get("/agent/containment")
def containment():
    """Live policy status from the scoutclaw sandbox (cached — the sandbox call is slow)."""
    if _containment_cache["data"] is not None:
        return _containment_cache["data"]
    env = {**os.environ, "DOCKER_HOST": os.environ.get("DOCKER_HOST", DOCKER_HOST),
           "NEMOCLAW_NO_POLICY_HINT": "1"}
    out = {"sandbox": "scoutclaw", "policy": "8kedu", "active": False,
           "allow": ["youtube", "apify", "supabase", "local-inference"], "denied_actions": 0}
    try:
        r = subprocess.run(["nemoclaw", "scoutclaw", "policy-list"],
                           capture_output=True, text=True, timeout=20, env=env)
        out["active"] = "8kedu" in r.stdout and "user-added" in r.stdout
    except Exception as e:
        out["error"] = _failed("/agent/containment", e, "containment status unavailable")
    try:
        r = subprocess.run(["nemoclaw", "scoutclaw", "logs", "--tail", "150"],
                           capture_output=True, text=True, timeout=20, env=env)
        out["denied_actions"] = r.stdout.count("DENIED")
    except Exception:
        pass
    _containment_cache["data"] = out
    return out


class GraphBuild(BaseModel):
    topic: str = "ai_stem"
    video_ids: list[str] = Field(default_factory=lambda: ["kCc8FmEb1nY"])


class RecursionReplay(BaseModel):
    topic: str = "ai_stem"
    target_video_id: str = "kCc8FmEb1nY"
    add_to_graph: bool = True


@app.get("/agent/graph")
def graph(topic: str = "ai_stem"):
    try:
        return {"ok": True, **kg.graph_snapshot(topic)}
    except Exception as e:
        return {"ok": False, "error": _failed("/agent/graph", e, "knowledge graph unavailable"),
                "nodes": [], "edges": [], "summary": {}}


@app.post("/agent/kg/build")
def graph_build(req: GraphBuild, authorization: str | None = Header(default=None)):
    _require_operator(authorization)
    try:
        return kg.build_graph(req.topic, req.video_ids)
    except Exception as e:
        return {"ok": False, "error": _failed("/agent/kg/build", e, "graph build failed")}


@app.get("/agent/recursion")
def recursion(topic: str = "ai_stem", limit: int = 30):
    try:
        return {"ok": True, "topic": topic, "runs": kg.recursion_runs(topic, limit)}
    except Exception as e:
        return {"ok": False, "error": _failed("/agent/recursion", e, "recursion runs unavailable"),
                "runs": []}


@app.post("/agent/recursion/replay")
def recursion_replay(req: RecursionReplay, authorization: str | None = Header(default=None)):
    _require_operator(authorization)
    try:
        return kg.replay_benchmark(req.topic, req.target_video_id, req.add_to_graph)
    except Exception as e:
        return {"ok": False, "error": _failed("/agent/recursion/replay", e, "replay failed")}


# ---------- R1: dynamic curriculum (Duolingo-style) ----------
class Propose(BaseModel):
    subject: str
    kind: str = "subject"   # how-to | concept | subject
    level: str = "beginner"


@app.post("/agent/learn/propose")
def learn_propose(req: Propose):
    """Learner says what to learn → agent finds videos → proposes 2 course paths."""
    try:
        user_id = db.ensure_learner(_handle())
        goal_id = db.set_goal(user_id, req.subject)
        with db.conn() as c, c.cursor() as cur:
            cur.execute("update goals set kind=%s, level=%s where id=%s", (req.kind, req.level, goal_id))
            c.commit()
        vids = tools.find_video(req.subject, 6)
        if not vids:
            return {"ok": False, "error": "no videos found"}
        titles = {v["id"]: v["title"] for v in vids}
        fast = vids[:3]
        deep = vids[:6]
        p_fast = db.create_path(goal_id, "Fast track",
                                f"The {len(fast)} essential videos to grasp {req.subject} quickly.",
                                [v["id"] for v in fast], len(fast) * 12)
        p_deep = db.create_path(goal_id, "Deep dive",
                                f"A thorough {len(deep)}-video path through {req.subject}, start to mastery.",
                                [v["id"] for v in deep], len(deep) * 15)
        paths = db.paths_for_goal(goal_id)
        for p in paths:
            p["videos"] = [{"id": vid, "title": titles.get(vid, vid)} for vid in p["video_ids"]]
        return {"ok": True, "goal_id": goal_id, "subject": req.subject, "kind": req.kind,
                "paths": paths, "titles": titles}
    except Exception as e:
        return {"ok": False, "error": _failed("/agent/learn/propose", e, "could not propose a course")}


class Choose(BaseModel):
    goal_id: int
    path_id: int
    titles: dict[str, Any] = {}


@app.post("/agent/learn/choose")
def learn_choose(req: Choose):
    try:
        n = db.choose_path(req.goal_id, req.path_id, req.titles)
        return {"ok": True, "units": n, **learn_course(req.goal_id)}
    except Exception as e:
        return {"ok": False, "error": _failed("/agent/learn/choose", e, "could not choose a path")}


@app.get("/agent/learn/course")
def learn_course(goal_id: int):
    with db.conn() as c, c.cursor() as cur:
        import psycopg2.extras
        cur2 = c.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        cur2.execute(
            "select c.unit, c.video_id, c.state, coalesce(nullif(c.lesson_title,''), v.title, c.video_id) as title, "
            "(select count(*) from concepts cc where cc.video_id=c.video_id) as widgets "
            "from curriculum c left join videos v on v.video_id=c.video_id "
            "where c.goal_id=%s order by coalesce(c.unit, c.seq)", (goal_id,))
        units = [dict(r) for r in cur2.fetchall()]
    return {"goal_id": goal_id, "units": units}


# ---------- R2: social remix network ----------
class Publish(BaseModel):
    video_id: str
    t_s: float = 0
    widget: str = ""
    title: str = ""
    spec: dict[str, Any]


@app.post("/pub/artifact")
def pub_publish(req: Publish, authorization: str | None = Header(default=None)):
    owner = _owner(authorization)
    try:
        aid = db.publish_artifact(owner, req.video_id, req.t_s,
                                  req.widget, req.title, req.spec)
        return {"ok": True, "id": aid}
    except Exception as e:
        return {"ok": False, "error": _failed("/pub/artifact", e, "could not publish")}


@app.get("/pub/feed")
def pub_feed(sort: str = "hot"):
    try:
        return {"ok": True, "items": db.feed(sort)}
    except Exception as e:
        return {"ok": False, "error": _failed("/pub/feed", e, "feed unavailable"), "items": []}


class Vote(BaseModel):
    artifact_id: int
    voter: str = ""


@app.post("/pub/vote")
def pub_vote(req: Vote, authorization: str | None = Header(default=None)):
    voter = _voter(authorization, req.voter)
    try:
        return {"ok": True, "votes": db.vote(req.artifact_id, voter)}
    except Exception as e:
        return {"ok": False, "error": _failed("/pub/vote", e, "could not record vote")}


class Fork(BaseModel):
    artifact_id: int


@app.post("/pub/fork")
def pub_fork(req: Fork, authorization: str | None = Header(default=None)):
    owner = _owner(authorization)
    try:
        nid = db.fork_artifact(req.artifact_id, owner)
        return {"ok": bool(nid), "id": nid}
    except Exception as e:
        return {"ok": False, "error": _failed("/pub/fork", e, "could not fork")}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8787)
    args = ap.parse_args()
    print(f"agent dashboard API → http://127.0.0.1:{args.port}/agent/state")
    uvicorn.run(app, host="127.0.0.1", port=args.port)


if __name__ == "__main__":
    main()
