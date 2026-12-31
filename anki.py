"""Anki decks from lecture moments: one note per moment, carrying what was said, the widget's
title and explanation, a link back to that second of the video, and its keyframe.

Served by serve.py at GET /api/anki."""

import html
import io
import shutil
import tempfile
import zlib
from pathlib import Path
from typing import Any, Callable

import genanki

from agent._paths import file_within

# Anki keys notes to their model and deck ids, so both must stay fixed across exports or a
# re-import would duplicate every card instead of updating it.
MODEL_ID = 1_854_903_177
FIELDS = ["Front", "Back", "Quote", "Link", "Image", "Video", "Time"]

MODEL = genanki.Model(
    MODEL_ID, "8kEdu moment",
    fields=[{"name": f} for f in FIELDS],
    templates=[{
        "name": "Moment",
        "qfmt": "<div class=front>{{Front}}</div>{{#Quote}}<blockquote>{{Quote}}</blockquote>{{/Quote}}",
        "afmt": "{{FrontSide}}<hr id=answer><div>{{Back}}</div>{{Image}}"
                "<div class=link><a href=\"{{Link}}\">watch at {{Time}}</a></div>",
    }],
    css=".card{font-family:system-ui,sans-serif;font-size:18px;text-align:left;max-width:720px;margin:auto}"
        ".front{font-weight:700;font-size:22px}blockquote{color:#555;border-left:3px solid #3f8f18;"
        "margin:12px 0;padding-left:12px}img{max-width:100%;margin-top:12px}.link{margin-top:12px}",
)


def clock(t: float) -> str:
    s = max(0, int(t))
    h, m, sec = s // 3600, s % 3600 // 60, s % 60
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


def watch_link(video: str, t: float) -> str:
    return f"https://www.youtube.com/watch?v={video}&t={max(0, int(t))}s"


def pick_moments(
    concepts: list[dict[str, Any]], times: list[float], tolerance: float = 1.5,
) -> list[dict[str, Any]]:
    """The concept nearest each requested time, if one sits within `tolerance` seconds — the
    video page sends back the float it was given, but a rounded URL value must still match."""
    usable = [c for c in concepts if isinstance(c.get("time"), (int, float))]
    if not times:
        return sorted(usable, key=lambda c: c["time"])
    picked, seen = [], set()
    for t in times:
        best = min(usable, key=lambda c: abs(c["time"] - t), default=None)
        if best is not None and abs(best["time"] - t) <= tolerance and id(best) not in seen:
            seen.add(id(best))
            picked.append(best)
    return picked


def _text(value: object) -> str:
    return html.escape(str(value or "")).replace("\n", "<br>")


def build_deck(
    video: str,
    title: str,
    moments: list[dict[str, Any]],
    quote_for: Callable[[float], str],
    frame_for: Callable[[dict[str, Any]], str | Path | None],
) -> bytes:
    """`quote_for(t)` returns the transcript around a moment; `frame_for(concept)` returns a
    local jpg path or None. A moment without a frame still becomes a card."""
    deck = genanki.Deck(zlib.crc32(f"8kedu:{video}".encode()) & 0x7FFFFFFF, f"8kEdu::{title or video}")
    media = []
    with tempfile.TemporaryDirectory() as tmp:
        for c in moments:
            t = float(c["time"])
            image = ""
            src = frame_for(c)
            if src is not None:
                try:
                    safe_src = file_within(Path(src))
                except ValueError:
                    safe_src = None
                if safe_src is not None and safe_src.is_file():
                    # collection.media is one flat folder for every deck, so the name carries the video.
                    name = f"8kedu_{video}_{int(t * 10):07d}.jpg"
                    if Path(name).name != name:
                        raise ValueError(f"unsafe media name: {name}")
                    dest = file_within(Path(tmp) / name)
                    shutil.copyfile(safe_src, dest)
                    media.append(str(dest))
                    image = f'<img src="{name}">'
            deck.add_note(genanki.Note(
                model=MODEL,
                fields=[_text(c.get("title")) or f"Moment at {clock(t)}", _text(c.get("explanation")),
                        _text(quote_for(t)), watch_link(video, t), image, html.escape(video), clock(t)],
                guid=genanki.guid_for("8kedu", video, f"{t:.1f}"),
                tags=["8kedu", video] + ([c["widget"]] if isinstance(c.get("widget"), str) else []),
            ))
        buf = io.BytesIO()
        genanki.Package(deck, media_files=media).write_to_file(buf, timestamp=0)
    return buf.getvalue()
