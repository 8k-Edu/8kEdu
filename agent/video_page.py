"""What the outside world sees of one analyzed video: its public URL and link-preview tags.

Shared by serve.py (which renders the `/v/<id>` page) and agent/xpost.py (which links to it),
so the URL a post carries and the og:url the page declares can never drift apart.
"""
import html
import json
import os
import re
from pathlib import Path
from typing import Any

from agent._paths import contained
from agent.contracts import WidgetKind
from agent.video_meta import (
    ArtifactError,
    Chapter,
    Cue,
    Frame,
    VideoMeta,
    load_chapters,
    load_cues,
    load_frames,
    load_video_meta,
    write_video_meta,
)

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"

VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
DEFAULT_PUBLIC_URL = "https://8kedu.com"
SITE_NAME = "8kEdu"

WIDGET_NAMES: dict[str, str] = {
    WidgetKind.SOFTMAX: "softmax",
    WidgetKind.ATTENTION: "attention",
    WidgetKind.MATRIX_MUL: "matrix multiplication",
    WidgetKind.FUNCTION_PLOT: "function plots",
    WidgetKind.NOTEBOOK: "runnable code",
    WidgetKind.SPREADSHEET: "spreadsheets",
    WidgetKind.FLASHCARD: "flashcards",
    WidgetKind.CONJUGATION: "conjugation tables",
}


def is_video_id(video_id: str) -> bool:
    return bool(VIDEO_ID.match(video_id or ""))


def public_url(video_id: str, base: str | None = None) -> str:
    base = (base or os.environ.get("KEDU_PUBLIC_URL") or DEFAULT_PUBLIC_URL).rstrip("/")
    return f"{base}/v/{video_id}"


def thumbnail_url(video_id: str) -> str:
    # hqdefault exists for every public video; maxresdefault does not. Keyframes can't stand
    # in here: they are private (see app/vite.config.js hideCachedFrames).
    return f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg"


def _video_file(video_id: str, filename: str, data: Path | None = None) -> Path:
    base = data or DATA
    return contained(base, base / video_id / filename)


def _read_json(video_id: str, filename: str, data: Path | None, default: Any) -> Any:
    try:
        return json.loads(_video_file(video_id, filename, data).read_text())
    except (OSError, ValueError):
        return default


def _video_dir(video_id: str, data: Path | None = None) -> Path:
    base = data or DATA
    return contained(base, base / video_id)


def concepts(video_id: str, data: Path | None = None) -> list[dict[str, Any]]:
    found = _read_json(video_id, "concepts.json", data, [])
    return [c for c in found if isinstance(c, dict)] if isinstance(found, list) else []


def transcript(video_id: str, data: Path | None = None) -> list[Cue]:
    try:
        return load_cues(_video_dir(video_id, data))
    except (ArtifactError, ValueError):
        return []


def metadata(video_id: str, data: Path | None = None) -> VideoMeta | None:
    try:
        path = _video_file(video_id, "metadata.json", data)
        if not path.is_file():
            return None
        return load_video_meta(path.parent)
    except (ArtifactError, ValueError, OSError):
        return None


def duration(video_id: str, data: Path | None = None) -> float | None:
    """metadata.json's ffprobe duration; older ingests lack it, so fall back to the furthest
    point any pipeline output reaches."""
    data = data or DATA
    meta = metadata(video_id, data)
    known = meta.duration if meta is not None else None
    if known is not None and known > 0:
        return known
    try:
        video_dir = _video_dir(video_id, data)
    except ValueError:
        return None
    ends: list[float] = [cue["end"] for cue in transcript(video_id, data)]
    try:
        ends += [
            chapter["end"] if chapter["end"] is not None else chapter["start"]
            for chapter in load_chapters(video_dir)
        ]
    except ArtifactError:
        pass
    try:
        ends += [frame["time"] for frame in load_frames(video_dir)]
    except ArtifactError:
        pass
    return float(max(ends)) if ends else None


def remember_title(video_id: str, title: str, data: Path | None = None) -> None:
    """Keep a title beside ingest's metadata.json — the only per-video title on disk."""
    if not title:
        return
    path = _video_file(video_id, "metadata.json", data)
    meta = metadata(video_id, data) or VideoMeta()
    meta.title = title
    write_video_meta(path.parent, meta)


def widget_kinds(specs: list[dict[str, Any]]) -> list[str]:
    """Distinct widget kinds, most frequent first."""
    counts: dict[str, int] = {}
    for spec in specs:
        kind = spec.get("widget")
        if kind:
            counts[kind] = counts.get(kind, 0) + 1
    return sorted(counts, key=lambda k: -counts[k])


def summary(video_id: str, data: Path | None = None) -> dict[str, Any]:
    specs = [c for c in concepts(video_id, data) if c.get("has_concept")]
    kinds = [WIDGET_NAMES.get(k, k.replace("_", " ")) for k in widget_kinds(specs)]
    meta = metadata(video_id, data)
    title = meta.title if meta is not None else ""
    return {"video_id": video_id, "title": title, "widgets": len(specs), "kinds": kinds,
            "specs": specs}


def preview(video_id: str, base: str | None = None, data: Path | None = None) -> dict[str, Any]:
    s = summary(video_id, data)
    if s["widgets"]:
        title = (f'{s["title"]} — interactive' if s["title"]
                 else f'{s["widgets"]} interactive widgets from one lecture')
        what = ", ".join(s["kinds"][:4])
        description = (f'{s["widgets"]} interactive widgets ({what}) built from this lecture. '
                       f"Pause on any moment and play with the idea.")
    else:
        title = f"Lecture on {SITE_NAME}"
        description = "Turn a YouTube lecture into interactive widgets."
    return {"title": title, "description": description, "image": thumbnail_url(video_id),
            "url": public_url(video_id, base)}


def _attr(value: str) -> str:
    return html.escape(" ".join(str(value).split()), quote=True)


def meta_tags(p: dict[str, Any]) -> str:
    pairs = [
        ("property", "og:type", "website"),
        ("property", "og:site_name", SITE_NAME),
        ("property", "og:title", p["title"]),
        ("property", "og:description", p["description"]),
        ("property", "og:image", p["image"]),
        ("property", "og:url", p["url"]),
        ("name", "twitter:card", "summary_large_image"),
        ("name", "twitter:title", p["title"]),
        ("name", "twitter:description", p["description"]),
        ("name", "twitter:image", p["image"]),
        ("name", "description", p["description"]),
    ]
    tags = [f'<meta {k}="{name}" content="{_attr(v)}" />' for k, name, v in pairs]
    tags.append(f'<link rel="canonical" href="{_attr(p["url"])}" />')
    return "\n    ".join(tags)


def inject(index_html: str, p: dict[str, Any]) -> str:
    """Swap the page title and add the preview tags. Crawlers don't run JS, so these must be in
    the HTML the server returns."""
    start = index_html.find("<title>")
    if start != -1:
        end = index_html.find("</title>", start + len("<title>"))
        if end != -1:
            index_html = (index_html[:start] + f"<title>{_attr(p['title'])}</title>"
                          + index_html[end + len("</title>"):])
    return index_html.replace("</head>", f"    {meta_tags(p)}\n  </head>", 1)
