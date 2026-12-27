"""Agent tools — the capabilities the heartbeat can invoke.
Each is a plain function; the loop calls them based on Nemotron's decision.
Network + exec here are what OpenShell contains.
"""
import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any
import urllib.request
from agent import db, quality
from agent.redact import redact

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"

# host uses `uv run yt-dlp`; the OpenShell sandbox has yt-dlp on PATH but no uv
YTDLP = ["uv", "run", "yt-dlp"] if shutil.which("uv") is not None else ["yt-dlp"]
if os.environ.get("KEDU_SANDBOX") == "1":
    YTDLP = YTDLP + ["--no-check-certificates"]  # proxy MITM; egress allowlist is the boundary
# see ingest.py — no JS runtime means YouTube downloads eventually 403
if shutil.which("deno") is None and shutil.which("node") is not None:
    YTDLP = YTDLP + ["--js-runtimes", "node"]


# ---------- FIND_VIDEO — discover a lecture for a concept ----------
def find_video(query: str, n: int = 3) -> list[dict[str, Any]]:
    """YouTube search via yt-dlp (fast, reliable for the live loop)."""
    out = subprocess.run(
        YTDLP + [f"ytsearch{n}:{query}", "--flat-playlist",
         "--print", "%(id)s\t%(title)s\t%(channel)s"],
        cwd=ROOT, capture_output=True, text=True, timeout=90)
    vids = []
    for line in out.stdout.strip().splitlines():
        parts = line.split("\t")
        if len(parts) >= 2:
            vids.append({"id": parts[0], "title": parts[1],
                         "channel": parts[2] if len(parts) > 2 else ""})
    return vids


# ---------- PROCESS_VIDEO — turn a video into interactive widgets (cache-aware) ----------
def _cache_count(video_id: str) -> int:
    return int(db.concepts_count(video_id))


def _upsert_from_disk(video_id: str) -> int:
    """Fill the Supabase global cache from a locally-processed video.
    Uses db.upsert_concepts so it works on host (psycopg2) and in-sandbox (PostgREST)."""
    concepts = json.loads((DATA / video_id / "concepts.json").read_text())
    return int(db.upsert_concepts(video_id, concepts))


def _score_if_needed(video_id: str, data: Path | None = None) -> dict[str, Any] | None:
    base = data or DATA
    if not (base / video_id / "concepts.json").exists():
        return None
    if quality.is_fresh_eval(video_id, data_dir=base):
        found = quality.load_eval(video_id, data_dir=base) or {}
        return {"status": found.get("status", "ok"), "score": found.get("score"),
                "edu_meter": found.get("edu_meter"), "tier": found.get("tier"),
                "rubric_version": found.get("rubric_version"), "skipped": True}
    try:
        result = quality.score_video(video_id, data_dir=base)
    except Exception as e:
        print(f"[tools] EDU-METER scoring failed for {video_id}: {redact(e, 160)}")
        return {"status": "error", "error": redact(e, 200)}
    info: dict[str, Any] = {key: result.get(key) for key in
                            ("status", "score", "edu_meter", "tier", "rubric_version")}
    if info.get("status") != "ok":
        print(f"[tools] EDU-METER {video_id}: {info.get('status')}")
    return info


def _with_eval(result: dict[str, Any], video_id: str) -> dict[str, Any]:
    info = _score_if_needed(video_id)
    if info is not None:
        result["eval"] = info
        if info.get("edu_meter") is not None:
            result["edu_meter"] = info["edu_meter"]
    return result


def process_video(video_id: str) -> dict[str, Any]:
    """1) Supabase cache hit → reuse (the moat). 2) local disk → fill cache. 3) run engine."""
    n = _cache_count(video_id)
    if n:
        return _with_eval(
            {"video_id": video_id, "source": "supabase-cache", "concepts": n, "reused": True},
            video_id)
    if (DATA / video_id / "concepts.json").exists():
        n = _upsert_from_disk(video_id)
        return _with_eval(
            {"video_id": video_id, "source": "disk→cache", "concepts": n}, video_id)
    # cold: run the engine (ingest + analyze). Slow; used for genuinely new videos.
    # host uses `uv run`; the sandbox has no uv, so fall back to bare python3 there.
    import shutil
    runner = ["uv", "run"] if shutil.which("uv") is not None else ["python3"]
    subprocess.run(runner + ["ingest.py", f"https://www.youtube.com/watch?v={video_id}"],
                   cwd=ROOT, timeout=600, check=True)
    subprocess.run(runner + ["analyze.py", "--backend", os.environ.get("KEDU_BACKEND", "lmstudio"),
                    f"--video={video_id}"],  # = form: YouTube IDs can start with '-'
                   cwd=ROOT, timeout=1800, check=True)
    n = _upsert_from_disk(video_id)
    return _with_eval({"video_id": video_id, "source": "engine", "concepts": n}, video_id)


# ---------- MONITOR — new uploads on a channel ----------
def _channel_url(channel: str) -> str:
    """Accept a handle (@karpathy), a channel id (UC…), or a full URL → uploads URL."""
    if channel.startswith("http"):
        return channel
    if channel.startswith("@"):
        return f"https://www.youtube.com/{channel}/videos"
    if channel.startswith("UC"):
        return f"https://www.youtube.com/channel/{channel}/videos"
    return f"https://www.youtube.com/@{channel}/videos"


def _monitor_apify(channel_url: str, max_items: int) -> list[dict[str, Any]]:
    """Apify YouTube scraper — the live-data sponsor path."""
    token = os.environ.get("APIFY_API_TOKEN", "")
    if not token:
        raise RuntimeError("no APIFY_API_TOKEN")
    payload = json.dumps({"startUrls": [{"url": channel_url}], "maxResults": max_items,
                          "type": "video"}).encode()
    req = urllib.request.Request(
        "https://api.apify.com/v2/acts/streamers~youtube-scraper/run-sync-get-dataset-items",
        data=payload,
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=120) as r:
        items = json.loads(r.read())
    return [{"id": it.get("id"), "title": it.get("title")} for it in items[:max_items] if it.get("id")]


def _monitor_ytdlp(channel_url: str, max_items: int) -> list[dict[str, Any]]:
    """yt-dlp fallback — fast, no token; keeps the live loop resilient."""
    out = subprocess.run(
        YTDLP + [channel_url, "--flat-playlist", f"--playlist-end={max_items}",
         "--print", "%(id)s\t%(title)s"],
        cwd=ROOT, capture_output=True, text=True, timeout=90)
    vids = []
    for line in out.stdout.strip().splitlines():
        parts = line.split("\t")
        if len(parts) >= 1 and parts[0]:
            vids.append({"id": parts[0], "title": parts[1] if len(parts) > 1 else ""})
    return vids


def monitor_channel(channel: str, max_items: int = 3) -> dict[str, Any]:
    """Recent uploads for a channel. Apify first (sponsor live-data), yt-dlp fallback."""
    url = _channel_url(channel)
    try:
        vids = _monitor_apify(url, max_items)
        if vids:
            return {"source": "apify", "videos": vids}
    except Exception as e:
        apify_err = redact(e, 120)
        try:
            vids = _monitor_ytdlp(url, max_items)
            return {"source": "yt-dlp (apify fallback)", "videos": vids, "apify_error": apify_err}
        except Exception as e2:
            return {"error": f"apify: {apify_err} | yt-dlp: {redact(e2, 120)}", "videos": []}
    return {"source": "apify", "videos": []}
