"""Analyzed video → X post: quality gate, post copy, posting, verification and a post log.

  uv run python -m agent.xpost --video kCc8FmEb1nY            # dry run: log, never post
  uv run python -m agent.xpost --video kCc8FmEb1nY --live     # really post (needs X_* keys)
  uv run python -m agent.xpost --weekly                       # the curator's weekly job, now

Dry-run is the default everywhere; see agent/xclient.py. The weekly job runs from the
curator heartbeat (agent/curator.py) and posts exactly one video per week.
"""
import argparse
import json
import math
import os
import re
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Protocol
from urllib.request import Request, urlopen

# allow both `python -m agent.xpost` and `uv run agent/xpost.py`
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from agent import trypostclient, video_page, xclient  # noqa: E402
from agent.contracts import WidgetKind  # noqa: E402
from agent.redact import redact  # noqa: E402

DATA = video_page.DATA
# Runtime state under data/, so it is gitignored and kept out of the frontend build
# (app/vite.config.js RUNTIME_FILES), like the widget store.
LOG = DATA / "xposts.jsonl"
_log_lock = threading.Lock()

TWEET_LIMIT = 280
URL_WEIGHT = 23  # X counts every link as 23, whatever its length
DURATION_SLACK_S = 5.0
WEEK_S = 7 * 24 * 3600
RETRY_S = 24 * 3600
VERIFY_TIMEOUT_S = 10


RUBRIC_THRESHOLDS: dict[str, int] = {"edu-meter-v1": 60}
DEFAULT_MIN_EVAL_SCORE = 60


def min_widgets() -> int:
    return int(os.environ.get("KEDU_XPOST_MIN_WIDGETS", "5"))


def _env_min_score() -> int | None:
    raw = os.environ.get("KEDU_XPOST_MIN_SCORE", "").strip()
    if not raw:
        return None
    try:
        return max(0, min(100, int(raw)))
    except ValueError:
        return None


def min_eval_score(rubric_version: str | None = None) -> int:
    override = _env_min_score()
    if override is not None:
        return override
    if rubric_version is None:
        from agent import quality
        rubric_version = quality.RUBRIC_VERSION
    return RUBRIC_THRESHOLDS.get(rubric_version, DEFAULT_MIN_EVAL_SCORE)


def eval_threshold(rubric_version: str | None = None) -> int:
    return min_eval_score(rubric_version)


def load_eval(video_id: str, data: Path | None = None) -> dict[str, Any] | None:
    if not video_page.is_video_id(video_id):
        return None
    path = (data or DATA) / video_id / "eval.json"
    try:
        parsed = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _eval_score(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    score = float(value)
    if not math.isfinite(score) or score < 0 or score > 100:
        return None
    return score


def eval_reasons(video_id: str, data: Path | None = None) -> list[str]:
    from agent import quality
    found = load_eval(video_id, data)
    if found is None:
        return ["no EDU-METER eval — score the video before posting"]
    rubric = found.get("rubric_version")
    current = quality.RUBRIC_VERSION
    if rubric != current:
        return [f"stale EDU-METER eval: rubric {rubric} != {current}"]
    status = found.get("status")
    if status != "ok":
        label = status if isinstance(status, str) and status.strip() else "unknown"
        return [f"EDU-METER eval status is {label}"]
    score = _eval_score(found.get("score"))
    if score is None:
        return ["EDU-METER eval has a missing or invalid score"]
    minimum = eval_threshold(current)
    if score < minimum:
        return [f"quality score {score:g} below minimum {minimum}"]
    return []


# ---------- quality gate (8KE-10) ----------

def gate(video_id: str, data: Path | None = None, need: int | None = None) -> list[str]:
    """Reasons not to post this video; empty means it passes."""
    from analyze import valid
    data = data or DATA
    need = min_widgets() if need is None else need
    if not video_page.is_video_id(video_id):
        return [f"{video_id!r} is not a YouTube video id"]
    if not (data / video_id / "concepts.json").exists():
        return ["no concepts.json — the video has not been analyzed"]
    specs = [c for c in video_page.concepts(video_id, data) if c.get("has_concept")]
    reasons = []
    good = [c for c in specs if valid(c)]
    if len(good) < need:
        reasons.append(f"only {len(good)} valid widget specs (need {need})")
    if not any(str(c.get("text", "")).strip() for c in video_page.transcript(video_id, data)):
        reasons.append("no transcript")
    reasons += red_flags(specs, video_page.duration(video_id, data))
    reasons += eval_reasons(video_id, data)
    return reasons


def red_flags(specs: list[dict[str, Any]], duration: float | None) -> list[str]:
    """Cheap signs a widget was hallucinated rather than read off the lecture."""
    flags = []
    if duration is None:
        flags.append("video duration unknown, so widget times can't be checked")
    for spec in specs:
        name = spec.get("title") or spec.get("widget") or "untitled"
        t = spec.get("time")
        if not isinstance(t, (int, float)) or t < 0:
            flags.append(f"widget {name!r} has no valid time")
        elif duration is not None and t > duration + DURATION_SLACK_S:
            flags.append(f"widget {name!r} at {t:.0f}s is past the video's end ({duration:.0f}s)")
        if not str(spec.get("explanation") or "").strip():
            flags.append(f"widget {name!r} has an empty explanation")
        if not str(spec.get("title") or "").strip():
            flags.append(f"a {spec.get('widget', '?')} widget has no title")
    return flags


# ---------- post copy (8KE-7) ----------

COPY_SYSTEM = (
    "You write one post for X (Twitter) announcing that a YouTube lecture is now available as "
    "interactive widgets on 8kEdu. Be concrete and plain; no hype words, no emoji, no links. "
    'Reply with JSON only: {"hook": <one line, under 90 characters>, '
    '"bullets": [<2 or 3 items, each under 60 characters, each naming what one widget lets you '
    'explore>], "hashtags": [<2 or 3 hashtags without spaces>]}.'
)

URL = re.compile(r"https?://\S+")
HASHTAG = re.compile(r"[^\w]", re.UNICODE)
ML_KINDS = {WidgetKind.SOFTMAX, WidgetKind.ATTENTION, WidgetKind.MATRIX_MUL}


def x_length(text: str) -> int:
    """X's weighted length: links count 23, Latin-range code points 1, everything else 2.
    Ranges are twitter-text v3's; counting emoji per code point overcounts ZWJ sequences,
    which only errs on the short side."""
    total = 0
    for part in URL.split(text):
        for ch in part:
            cp = ord(ch)
            light = cp <= 4351 or 8192 <= cp <= 8205 or 8208 <= cp <= 8223 or 8242 <= cp <= 8247
            total += 1 if light else 2
    return total + URL_WEIGHT * len(URL.findall(text))


def compose(hook: str, bullets: list[str], hashtags: list[str], link: str) -> str:
    parts = [hook]
    if bullets:
        parts.append("\n".join(f"• {b}" for b in bullets))
    if hashtags:
        parts.append(" ".join(hashtags))
    parts.append(link)
    return "\n\n".join(parts)


def _clean_line(text, limit: int) -> str:
    line = " ".join(URL.sub("", str(text or "")).split()).strip(" •-")
    return line if len(line) <= limit else line[: limit - 1].rstrip() + "…"


def _clean_tags(tags) -> list[str]:
    out = []
    for tag in tags or []:
        word = HASHTAG.sub("", str(tag))
        if word and not word.isdigit() and f"#{word}" not in out:
            out.append(f"#{word}")
    return out[:3]


def fit(hook: str, bullets: list[str], hashtags: list[str], link: str) -> str | None:
    """The fullest version that fits 280: shed the third bullet, then hashtags."""
    for n_bullets in (len(bullets), 2):
        for n_tags in (len(hashtags), 1, 0):
            text = compose(hook, bullets[:n_bullets], hashtags[:n_tags], link)
            if x_length(text) <= TWEET_LIMIT:
                return text
    return None


def _highlights(specs: list[dict[str, Any]], n: int = 3) -> list[dict[str, Any]]:
    """One spec per widget kind, so the bullets show range rather than three softmaxes."""
    seen, out = set(), []
    for spec in specs:
        if spec.get("widget") not in seen and spec.get("title"):
            seen.add(spec["widget"])
            out.append(spec)
    return out[:n]


def template_copy(summary: dict[str, Any], link: str) -> dict[str, Any]:
    """Deterministic copy for when the LLM is down or its answer doesn't fit."""
    title = summary.get("title") or ""
    picks = _highlights(summary["specs"])
    kinds = {s.get("widget") for s in summary["specs"]}
    tags = ["#MachineLearning", "#8kEdu"] if kinds & ML_KINDS else ["#LearnOnline", "#8kEdu"]
    for title_limit in (90, 60, 40):
        hook = (f"{_clean_line(title, title_limit)}, now as widgets you can play with:"
                if title else f"This lecture is now {summary['widgets']} widgets you can play with:")
        for bullet_limit in (60, 45, 32):
            bullets = [_clean_line(s["title"], bullet_limit) for s in picks]
            text = fit(hook, bullets, tags, link)
            if text is not None:
                return {"text": text, "source": "template", "hook": hook, "bullets": bullets,
                        "hashtags": tags}
    hook = f"{summary['widgets']} interactive widgets from one lecture:"
    return {"text": compose(hook, [], [], link), "source": "template", "hook": hook,
            "bullets": [], "hashtags": []}


def _llm_prompt(summary: dict[str, Any]) -> str:
    lines = [f"Lecture: {summary.get('title') or '(untitled)'}",
             f"{summary['widgets']} widgets. Some of them:"]
    for spec in _highlights(summary["specs"], 6):
        lines.append(f"- {spec['widget']}: {spec['title']} — {_clean_line(spec.get('explanation'), 200)}")
    return "\n".join(lines)


def generate_copy(video_id: str, link: str,
                  llm: Callable[[str, str], dict[str, Any]] | None = None,
                  data: Path | None = None,
                  diagnostics: dict[str, Any] | None = None) -> dict[str, Any]:
    """{"text", "source": "llm" | "template", ...}. The link is always appended here, never
    written by the model."""
    summary = video_page.summary(video_id, data)
    if llm is not None:
        try:
            out = llm(COPY_SYSTEM, _llm_prompt(summary))
            hook = _clean_line(out.get("hook"), 120)
            bullets = [_clean_line(b, 80) for b in out.get("bullets") or [] if _clean_line(b, 80)][:3]
            tags = _clean_tags(out.get("hashtags"))
            if hook and len(bullets) >= 2:
                text = fit(hook, bullets, tags, link)
                if text is not None:
                    return {"text": text, "source": "llm", "hook": hook, "bullets": bullets,
                            "hashtags": tags}
        except Exception as e:  # an unreachable or garbled model must never block the post
            if diagnostics is not None:
                diagnostics["copy_error"] = redact(e, 300)
            print(f"[xpost] llm copy failed, using the template: {str(e)[:120]}")
    return template_copy(summary, link)


# ---------- post log + verification (8KE-11) ----------

def record(entry: dict[str, Any], log: Path | None = None) -> dict[str, Any]:
    path = log or LOG
    path.parent.mkdir(parents=True, exist_ok=True)
    with _log_lock, path.open("a") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return entry


def recent(limit: int = 20, log: Path | None = None) -> list[dict[str, Any]]:
    try:
        lines = (log or LOG).read_text().splitlines()
    except OSError:
        return []
    out = []
    for line in reversed(lines):
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
        if len(out) >= limit:
            break
    return out


def verify_link(url: str, video_id: str, opener=urlopen) -> bool:
    """The link resolves to the share page itself, not the SPA fallback: a 200 that carries
    this video's og:url. Without the nginx /v/ block the fallback also answers 200."""
    try:
        with opener(Request(url, headers={"User-Agent": "8kEdu-xpost-check"}),
                    timeout=VERIFY_TIMEOUT_S) as r:
            if getattr(r, "status", 200) != 200:
                return False
            page = r.read(512 * 1024).decode("utf-8", "replace")
    except Exception:
        return False
    og_url = re.search(r'<meta property="og:url" content="([^"]*)"', page)
    return bool(og_url and f"/v/{video_id}" in og_url.group(1)
                and 'property="og:title"' in page and 'property="og:image"' in page)


def keyframe(video_id: str, data: Path | None = None) -> Path | None:
    """The first good widget's frame if it's on disk, else any frame. Frames are gitignored
    and may live only in the private bucket; then the post goes out text-only."""
    frames = (data or DATA) / video_id / "frames"
    candidates: list[str] = []
    for spec in video_page.concepts(video_id, data):
        name = spec.get("frame")
        if spec.get("has_concept") and isinstance(name, str) and name:
            safe = Path(name).name
            if safe not in candidates:
                candidates.append(safe)
            if (frames / name).is_file():
                return frames / name
    found = sorted(frames.glob("*.jpg")) if frames.is_dir() else []
    if found:
        return found[0]
    from agent import storage
    for name in candidates[:3]:
        try:
            blob = storage.fetch_frame(video_id, name)
        except Exception:
            blob = None
        if blob is not None and len(blob) > 0:
            path = frames / name
            try:
                frames.mkdir(parents=True, exist_ok=True)
                path.write_bytes(blob)
                return path
            except OSError:
                pass
    return _thumbnail_keyframe(video_id, frames)


def _thumbnail_keyframe(video_id: str, frames: Path) -> Path | None:
    try:
        request = Request(f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
                          headers={"User-Agent": "8kEdu-xpost-check"})
        with urlopen(request, timeout=VERIFY_TIMEOUT_S) as response:
            if getattr(response, "status", 200) != 200:
                return None
            blob = response.read(4 * 1024 * 1024)
        if not blob:
            return None
        frames.mkdir(parents=True, exist_ok=True)
        path = frames / "thumbnail.jpg"
        path.write_bytes(blob)
        return path
    except Exception:
        return None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _default_llm(attempts: list[Any] | None = None) -> Callable[[str, str], dict[str, Any]]:
    from agent import brain
    def decide(system: str, user: str) -> dict[str, Any]:
        return brain.decide(system, user, attempts=attempts)
    return decide


class PostClient(Protocol):
    live: bool

    def upload_media(self, path: Path, /) -> str | None: ...

    def post(self, text: str, media_ids: list[str] | None = None, /) -> dict[str, Any]: ...


def run_one(video_id: str, live: bool = False, title: str = "", use_llm: bool = True,
            check_link: bool = False, trigger: str = "manual", client: PostClient | None = None,
            llm: Callable[[str, str], dict[str, Any]] | None = None,
            log: Callable[[str], None] = print, opener=urlopen) -> dict[str, Any]:
    """Gate → copy → (dry-run) post → verify → log. Always returns the logged entry."""
    entry = {"ts": _now(), "video_id": video_id, "trigger": trigger, "live": live,
             "tweet_id": None, "link": video_page.public_url(video_id), "link_resolved": None,
             "edu_meter": None, "quality_score": None,
             "rubric_version": None, "judge_model": None}
    found = load_eval(video_id)
    if isinstance(found, dict):
        entry.update(
            edu_meter=found.get("edu_meter"),
            quality_score=found.get("score"),
            rubric_version=found.get("rubric_version"),
            judge_model=found.get("judge_model") or None,
        )
    if title and video_page.is_video_id(video_id) and (DATA / video_id).is_dir():
        video_page.remember_title(video_id, title)
    reasons = gate(video_id)
    if reasons:
        log(f"[xpost] {video_id} skipped by the quality gate: " + "; ".join(reasons))
        return record({**entry, "status": "skipped", "reasons": reasons})
    try:
        attempts: list[Any] = []
        diagnostics: dict[str, Any] = {}
        copy = generate_copy(video_id, entry["link"],
                             (llm or _default_llm(attempts)) if use_llm else None,
                             diagnostics=diagnostics)
        if attempts:
            entry["model_attempts"] = attempts
            final = attempts[-1].get("final_model") or attempts[-1].get("model")
            if final:
                entry["final_model"] = str(final)
        if "copy_error" in diagnostics:
            entry["copy_error"] = diagnostics["copy_error"]
        entry.update(text=copy["text"], copy_source=copy["source"], chars=x_length(copy["text"]))
        if client is None:
            client = trypostclient.client(live=live, log=log)
        frame = keyframe(video_id)
        entry["media"] = frame.name if frame else None
        media_ids = []
        if frame:
            try:
                media_id = client.upload_media(frame)
                media_ids = [media_id] if media_id is not None else []
            except xclient.XError as e:  # a failed image shouldn't cost the week's post
                entry["media_error"] = redact(e, 200)
                log(f"[xpost] keyframe upload failed, posting text-only: {entry['media_error']}")
        else:
            log(f"[xpost] no keyframe on disk for {video_id}; text-only post")
        posted = client.post(copy["text"], media_ids)
        entry["tweet_id"] = posted["id"]
        entry["via"] = "trypost" if isinstance(client, trypostclient.TryPostClient) else "x"
        entry["status"] = "posted" if client.live else "dry_run"
        if client.live or check_link:
            entry["link_resolved"] = verify_link(entry["link"], video_id, opener)
    except Exception as e:
        entry.update(status="error", error=redact(e, 300))
        log(f"[xpost] {video_id} failed: {entry['error']}")
    return record(entry)


# ---------- weekly job (8KE-9) ----------

def _ts(entry: dict[str, Any]) -> float:
    try:
        return datetime.fromisoformat(entry["ts"]).timestamp()
    except (KeyError, TypeError, ValueError):
        return 0.0


def due(now: float | None = None, log: Path | None = None) -> bool:
    """One post a week. A week whose attempt failed retries daily, not every heartbeat."""
    now = time.time() if now is None else now
    weekly = [e for e in recent(200, log) if e.get("trigger") == "weekly"]
    if any(e.get("status") in ("posted", "dry_run") and now - _ts(e) < WEEK_S for e in weekly):
        return False
    return not any(now - _ts(e) < RETRY_S for e in weekly)


def _trending_candidates() -> list[dict[str, Any]]:
    from agent import trending
    manifest = trending.select(now=datetime.now(timezone.utc), days=7, count=10,
                               per_query_limit=6, max_workers=4)
    return list(manifest.get("candidates") or [])


def pick_video(find: Callable[[str, int], list[dict[str, Any]]] | None = None,
               week: int | None = None,
               log: Path | None = None,
               selector: Callable[[], list[dict[str, Any]]] | None = None,
               ) -> dict[str, Any] | None:
    """Pick the best unposted recent trending lecture, falling back to curator seeds."""
    from agent import curator, tools
    legacy_find = find is not None
    find = find or tools.find_video
    seeds = curator.GENRES["ai_stem"]
    week = datetime.now(timezone.utc).isocalendar().week if week is None else week
    # A gate skip is final for that video, or each daily retry would re-pick it all week;
    # an error (a yt-dlp 403, an X 5xx) may be transient, so it stays eligible.
    posted = {e.get("video_id") for e in recent(1000, log)
              if e.get("status") in ("posted", "dry_run", "skipped")}
    if not legacy_find or selector is not None:
        try:
            candidates = (selector or _trending_candidates)()
        except Exception:
            candidates = []
        for item in candidates:
            vid = str(item.get("vid") or item.get("id") or "")
            if video_page.is_video_id(vid) and vid not in posted:
                return {
                    "id": vid,
                    "title": str(item.get("title") or ""),
                    "channel": str(item.get("channel") or item.get("channel_name") or ""),
                    "query": f"trending:{item.get('category') or 'recent'}",
                    "trending": item,
                }
    for i in range(len(seeds)):
        query = seeds[(week + i) % len(seeds)]
        for video in find(query, 5):
            if video_page.is_video_id(video.get("id", "")) and video["id"] not in posted:
                return {**video, "query": query}
    return None


def ensure_analyzed(video: dict[str, Any]) -> None:
    if not (DATA / video["id"] / "concepts.json").exists():
        from agent import curator
        curator.process_new(video["id"], "ai_stem", video.get("title", ""), video.get("channel", ""))


def weekly_job(live: bool | None = None, force: bool = False, **kw) -> dict[str, Any] | None:
    """Exactly one video per run: pick → ingest + analyze → gate → copy → post. None when
    this week's post is already done."""
    if not force and not due():
        return None
    live = xclient.live_requested() if live is None else live
    video = pick_video()
    if video is None:
        return record({"ts": _now(), "video_id": None, "trigger": "weekly", "live": live,
                       "status": "skipped", "reasons": ["no fresh technical video found"]})
    try:
        ensure_analyzed(video)
    except Exception as e:
        return record({"ts": _now(), "video_id": video["id"], "trigger": "weekly", "live": live,
                       "status": "error", "error": redact(f"ingest/analyze failed: {e}", 250)})
    return run_one(video["id"], live=live, title=video.get("title", ""), trigger="weekly", **kw)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Post one analyzed video to X (dry-run by default).")
    which = ap.add_mutually_exclusive_group(required=True)
    which.add_argument("--video", help="YouTube id of an analyzed video under data/")
    which.add_argument("--weekly", action="store_true", help="run the weekly job now")
    ap.add_argument("--live", action="store_true", help="really post (else X_POST_LIVE=1)")
    ap.add_argument("--title", default="", help="video title for the copy and link preview")
    ap.add_argument("--no-llm", action="store_true", help="use the template copy, skip the LLM")
    ap.add_argument("--check-link", action="store_true",
                    help="GET the public link in a dry run too (always done after a live post)")
    args = ap.parse_args(argv)

    from agent import db
    db.load_env()
    live = xclient.live_requested(args.live)
    print(f"[xpost] mode: {'LIVE' if live else 'dry-run'}")
    use_llm = not args.no_llm
    check_link = args.check_link
    if args.weekly:
        entry = weekly_job(live=live, force=True, use_llm=use_llm, check_link=check_link)
    else:
        if not (DATA / args.video / "concepts.json").exists() and video_page.is_video_id(args.video):
            ensure_analyzed({"id": args.video, "title": args.title})
        entry = run_one(args.video, live=live, title=args.title,
                        use_llm=use_llm, check_link=check_link)
    if entry is not None and entry.get("text"):
        print(f"\n----- post ({entry['chars']}/{TWEET_LIMIT}, {entry['copy_source']}) -----\n"
              f"{entry['text']}\n-----")
    print("[xpost] logged:", json.dumps(entry, ensure_ascii=False))
    return 0 if entry is not None and entry.get("status") in ("posted", "dry_run") else 1


if __name__ == "__main__":
    sys.exit(main())
