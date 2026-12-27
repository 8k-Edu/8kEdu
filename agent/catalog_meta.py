from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence
from urllib.parse import urlsplit

LEVELS = {"intro", "intermediate", "advanced"}
DEFAULT_MODEL = "analysis-pipeline"
SUMMARY_PROMPT = """Title: {title}
Channel: {channel}

Transcript:
{text}

Widgets:
{widgets}

Reply with JSON only:
{{"summary": "one or two plain sentences on what this video teaches or shows",
  "key_points": ["3 to 5 specific things the viewer learns, each under 20 words"],
  "topic": "the subject in 2-4 words",
  "level": "intro | intermediate | advanced"}}"""
SUMMARY_SYSTEM = ("You write the card for a lecture in a catalog of the best educational videos on "
                  "YouTube. Be concrete about what the viewer will learn; never hype.")
AVATAR_IDS = ("avatar_uncropped", "7")
AVATAR_HOSTS = {"yt3.googleusercontent.com", "yt3.ggpht.com"}
AVATAR_SIZE = "=s176-c-k-c0x00ffffff-no-rj"
_AVATAR_SUFFIX = re.compile(r"=[^/=]+$")


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temp.write_text(json.dumps(payload, indent=2, default=str))
    os.replace(temp, path)


def _transcript_text(cues: Sequence[Mapping[str, Any]], limit: int = 12000) -> str:
    texts = [str(cue.get("text") or "").strip() for cue in cues]
    joined = " ".join(text for text in texts if text)
    return joined[:limit]


def _widget_lines(specs: Sequence[Mapping[str, Any]], limit: int = 12) -> str:
    lines = []
    for spec in specs[:limit]:
        title = str(spec.get("title") or "").strip()
        explanation = str(spec.get("explanation") or "").strip()
        if title or explanation:
            lines.append(f"- {title}: {explanation}")
    return "\n".join(lines)


def validate_overview(data: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(data, Mapping):
        return None
    summary = str(data.get("summary") or "").strip()[:600]
    raw_points = data.get("key_points")
    points = [str(item).strip()[:200] for item in raw_points if str(item).strip()][:5] if isinstance(raw_points, list) else []
    if not summary or not points:
        return None
    topic_value = str(data.get("topic") or "").strip()[:60]
    level_value = str(data.get("level") or "").strip().lower()
    return {
        "summary": summary,
        "key_points": points,
        "topic": topic_value or None,
        "level": level_value if level_value in LEVELS else None,
    }


def parse_reply(reply: str) -> dict[str, Any] | None:
    raw = (reply or "").strip()
    if raw.startswith("```"):
        raw = raw.strip("`").removeprefix("json").strip()
    start, end = raw.find("{"), raw.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        parsed = json.loads(raw[start:end + 1])
    except ValueError:
        return None
    return validate_overview(parsed)


def fallback_overview(*, specs: Sequence[Mapping[str, Any]] = (),
                      moments: Sequence[Mapping[str, Any]] = (),
                      strengths: Sequence[str] = (), title: str = "",
                      genre: str = "") -> dict[str, Any]:
    labels = [str(m.get("label") or "").strip() for m in moments if str(m.get("label") or "").strip()]
    widget_titles = [str(s.get("title") or "").strip() for s in specs if str(s.get("title") or "").strip()]
    points = (labels or widget_titles or [str(s).strip() for s in strengths if str(s).strip()])[:5]
    if not points:
        points = ["Interactive widgets for this lecture"]
    if labels:
        summary = "Interactive widgets covering " + "; ".join(labels[:2])[:280] + "."
    elif strengths:
        summary = str(strengths[0])[:300]
    elif title:
        summary = f"Interactive widgets for {title}."
    else:
        summary = "Interactive widgets for this lecture."
    topic = genre.strip()[:60] if genre and genre != "auto" else None
    return {"summary": summary, "key_points": points, "topic": topic, "level": None}


def generate_overview(video_id: str, *, cues: Sequence[Mapping[str, Any]],
                      specs: Sequence[Mapping[str, Any]],
                      moments: Sequence[Mapping[str, Any]] = (),
                      strengths: Sequence[str] = (), title: str = "",
                      channel: str = "", genre: str = "",
                      backend: Any | None = None) -> dict[str, Any]:
    prompt = SUMMARY_PROMPT.format(
        title=title or video_id, channel=channel or "unknown",
        text=_transcript_text(cues), widgets=_widget_lines(specs))
    ask_text = getattr(backend, "ask_text", None)
    if callable(ask_text):
        try:
            try:
                reply = ask_text(prompt, system=SUMMARY_SYSTEM)
            except TypeError:
                reply = ask_text(prompt)
            parsed = parse_reply(reply if isinstance(reply, str) else str(reply))
            if parsed is not None:
                model = str(getattr(backend, "model_name", "") or DEFAULT_MODEL)
                return {**parsed, "model": model}
        except Exception:
            pass
    return {**fallback_overview(specs=specs, moments=moments, strengths=strengths,
                                title=title, genre=genre), "model": "deterministic"}


def write_overview(video_id: str, data_dir: Path | str, overview: Mapping[str, Any]) -> Path:
    path = Path(data_dir) / video_id / "overview.json"
    payload = {"vid": video_id, **dict(overview), "updated_at": _now()}
    _write_json(path, payload)
    return path


def _now() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def normalize_avatar(value: object) -> str:
    if not isinstance(value, str) or not value:
        return ""
    parts = urlsplit(value)
    if parts.scheme != "https" or parts.hostname not in AVATAR_HOSTS:
        return ""
    path = _AVATAR_SUFFIX.sub("", parts.path)
    if not path or path == "/":
        return ""
    return f"https://{parts.hostname}{path}{AVATAR_SIZE}"


def avatar_url(data: Mapping[str, Any] | None) -> str:
    thumbs = (data or {}).get("thumbnails") or []
    for wanted in AVATAR_IDS:
        for thumb in thumbs:
            if isinstance(thumb, Mapping) and str(thumb.get("id") or "") == wanted:
                url = normalize_avatar(thumb.get("url"))
                if url:
                    return url
    return ""


def _default_channel_runner(video_id: str, timeout: float) -> dict[str, Any] | None:
    cmd = [sys.executable, "-m", "yt_dlp", "--skip-download", "--no-warnings", "-J", "--",
           f"https://www.youtube.com/watch?v={video_id}"]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    try:
        parsed = json.loads(result.stdout)
    except ValueError:
        return None
    return parsed if isinstance(parsed, dict) else None


def resolve_channel(video_id: str, *,
                    runner: Callable[[str, float], Mapping[str, Any] | None] | None = None,
                    timeout: float = 30.0) -> dict[str, Any]:
    data = (runner or _default_channel_runner)(video_id, timeout)
    if not isinstance(data, Mapping):
        return {}
    channel_id = str(data.get("channel_id") or "").strip()
    channel_url = str(data.get("channel_url") or "").strip()
    if not channel_url and channel_id:
        channel_url = f"https://www.youtube.com/channel/{channel_id}"
    avatar = avatar_url(data)
    if not avatar and channel_url:
        avatar = _fetch_channel_avatar(channel_url, timeout=timeout)
    return {
        "title": str(data.get("title") or "").strip(),
        "channel": str(data.get("channel") or data.get("uploader") or "").strip(),
        "channel_id": channel_id,
        "channel_url": channel_url,
        "avatar_url": avatar,
    }


def _fetch_channel_avatar(channel_url: str, timeout: float = 30.0) -> str:
    try:
        from catalog import channels as catalog_channels
        data = catalog_channels._flat(f"{catalog_channels.channel_url(channel_url)}/videos")
        return catalog_channels.avatar_url(data) if isinstance(data, Mapping) else ""
    except Exception:
        return ""


def _db_sync(video_id: str, data_dir: Path | str, overview: Mapping[str, Any],
             channel_meta: Mapping[str, Any], *, write_db: bool) -> bool:
    if not write_db:
        return False
    try:
        from agent import db
        db.load_env()
        db_url = os.environ.get("KEDU_APP_DB_URL") or os.environ.get("SUPABASE_DB_URL")
        if db_url is None or db_url == "":
            return False
        meta = _read_json(Path(data_dir) / video_id / "metadata.json")
        meta_map = meta if isinstance(meta, Mapping) else {}
        title = str(channel_meta.get("title") or meta_map.get("title") or "").strip() or video_id
        channel_name = str(channel_meta.get("channel") or meta_map.get("channel") or "").strip()
        duration_raw = channel_meta.get("duration_s", meta_map.get("duration"))
        duration = int(round(float(duration_raw))) if isinstance(duration_raw, (int, float)) and duration_raw > 0 else None
        channel_id = str(channel_meta.get("channel_id") or meta_map.get("channel_id") or "").strip()
        channel_url = str(channel_meta.get("channel_url") or "").strip()
        avatar = str(channel_meta.get("avatar_url") or meta_map.get("avatar_url") or "").strip()
        channel_row_id = f"youtube:{channel_id}" if channel_id else ""
        with db.conn() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "insert into catalog_video (vid, title, channel_name, duration_s) values (%s,%s,%s,%s) "
                    "on conflict (vid) do update set title=coalesce(nullif(catalog_video.title,''), excluded.title), "
                    "channel_name=coalesce(nullif(catalog_video.channel_name,''), excluded.channel_name), "
                    "duration_s=coalesce(catalog_video.duration_s, excluded.duration_s)",
                    (video_id, title, channel_name, duration))
                if channel_name:
                    if channel_row_id:
                        cursor.execute(
                            "insert into catalog_source (id,name,url,license,attribution,imported_at) "
                            "values ('youtube','YouTube channels','https://www.youtube.com','YouTube terms; links and metadata only','Analyzed channels',now()) "
                            "on conflict (id) do nothing")
                        cursor.execute("select coalesce(max(seq), -1) + 1 from catalog_channel")
                        next_seq = cursor.fetchone()[0]
                        cursor.execute(
                            "insert into catalog_channel (id,source,name,url,tier,tag,avatar_url,blurb,featured,seq) "
                            "values (%s,'youtube',%s,%s,null,'analyzed',%s,%s,false,%s) "
                            "on conflict (id) do update set name=coalesce(nullif(excluded.name,''), catalog_channel.name), "
                            "url=coalesce(nullif(excluded.url,''), catalog_channel.url), "
                            "avatar_url=coalesce(nullif(excluded.avatar_url,''), catalog_channel.avatar_url)",
                            (channel_row_id, channel_name, channel_url, avatar,
                             f"Every upload from {channel_name} on YouTube", next_seq))
                        cursor.execute(
                            "insert into catalog_listing (source,vid,rank,channel_id,content_type) "
                            "values ('youtube',%s,0,%s,'video') on conflict (source,vid) do nothing",
                            (video_id, channel_row_id))
                    else:
                        cursor.execute(
                            "update catalog_channel set avatar_url=%s where name=%s and avatar_url=''",
                            (avatar, channel_name)) if avatar else None
                cursor.execute(
                    "insert into catalog_overview (vid, summary, key_points, topic, level, model) "
                    "select %s,%s,%s,%s,%s,%s where exists (select 1 from catalog_video where vid=%s) "
                    "on conflict (vid) do update set summary=excluded.summary, key_points=excluded.key_points, "
                    "topic=coalesce(excluded.topic, catalog_overview.topic), "
                    "level=coalesce(excluded.level, catalog_overview.level), model=excluded.model, created_at=now()",
                    (video_id, overview.get("summary") or "", list(overview.get("key_points") or []),
                     overview.get("topic"), overview.get("level"), overview.get("model") or DEFAULT_MODEL,
                     video_id))
            connection.commit()
        return True
    except Exception:
        return False


def apply_catalog_metadata(video_id: str, data_dir: Path | str, *, cues: Sequence[Mapping[str, Any]],
                           specs: Sequence[Mapping[str, Any]],
                           moments: Sequence[Mapping[str, Any]] = (),
                           strengths: Sequence[str] = (), title: str = "", channel: str = "",
                           genre: str = "", backend: Any | None = None,
                           write_db: bool = True, resolve_remote: bool = True,
                           channel_runner: Callable[[str, float], Mapping[str, Any] | None] | None = None) -> dict[str, Any]:
    meta = _read_json(Path(data_dir) / video_id / "metadata.json")
    meta_map = meta if isinstance(meta, Mapping) else {}
    channel_meta: dict[str, Any] = {}
    if resolve_remote and (write_db or not meta_map.get("avatar_url")):
        channel_meta = resolve_channel(video_id, runner=channel_runner)
    title = title or str(channel_meta.get("title") or meta_map.get("title") or "")
    channel = channel or str(channel_meta.get("channel") or meta_map.get("channel") or "")
    overview = generate_overview(video_id, cues=cues, specs=specs, moments=moments,
                                 strengths=strengths, title=title, channel=channel,
                                 genre=genre, backend=backend)
    path = write_overview(video_id, data_dir, overview)
    synced = _db_sync(video_id, data_dir, overview, channel_meta, write_db=write_db)
    return {"overview": overview, "path": str(path), "synced": synced, "channel": channel_meta}
