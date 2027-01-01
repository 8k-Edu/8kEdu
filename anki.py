"""Anki decks from lecture moments and language-learning cards.

Served by serve.py at GET /api/anki and GET /api/anki/deck."""

import html
import io
import re
import shutil
import tempfile
import zlib
from pathlib import Path
from typing import Any, Callable

import genanki

from agent._paths import file_within
from agent.subjects.language.types import Card

# Anki keys notes to their model and deck ids, so both must stay fixed across exports or a
# re-import would duplicate every card instead of updating it.
MODEL_ID = 1_854_903_177
FIELDS = ["Front", "Back", "Quote", "Link", "Image", "Video", "Time"]

LANGUAGE_CLOZE_MODEL_ID = 1_854_903_178
LANGUAGE_BASIC_MODEL_ID = 1_854_903_179
LANGUAGE_CLOZE_FIELDS = ["Text", "Back", "Audio", "Image", "Link", "Time"]
LANGUAGE_BASIC_FIELDS = ["Front", "Back", "Audio", "Image", "Link", "Time"]

_CSS = (
    ".card{font-family:system-ui,sans-serif;font-size:18px;text-align:left;max-width:720px;"
    "margin:auto}.front{font-weight:700;font-size:22px}"
    "img{max-width:100%;height:auto;margin-top:12px}.link{margin-top:12px}"
    ".card.nightMode{color:#e6e6e6;background:#1f1f1f}"
    ".nightMode blockquote{color:#aaa}.nightMode a{color:#8bc34a}"
)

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

LANGUAGE_CLOZE_MODEL = genanki.Model(
    LANGUAGE_CLOZE_MODEL_ID, "8kEdu language cloze",
    fields=[{"name": f} for f in LANGUAGE_CLOZE_FIELDS],
    templates=[{
        "name": "Cloze",
        "qfmt": "<div class=front>{{cloze:Text}}</div>",
        "afmt": "{{cloze:Text}}<hr id=answer><div>{{Back}}</div>{{Audio}}{{Image}}"
                "{{#Link}}<div class=link><a href=\"{{Link}}\">watch at {{Time}}</a></div>{{/Link}}",
    }],
    css=_CSS,
    model_type=genanki.Model.CLOZE,
)

LANGUAGE_BASIC_MODEL = genanki.Model(
    LANGUAGE_BASIC_MODEL_ID, "8kEdu language",
    fields=[{"name": f} for f in LANGUAGE_BASIC_FIELDS],
    templates=[{
        "name": "Card",
        "qfmt": "<div class=front>{{Front}}</div>",
        "afmt": "{{FrontSide}}<hr id=answer><div>{{Back}}</div>{{Audio}}{{Image}}"
                "{{#Link}}<div class=link><a href=\"{{Link}}\">watch at {{Time}}</a></div>{{/Link}}",
    }],
    css=_CSS,
)

_CLOZE_MARKUP = re.compile(r"\{\{c\d+::(.*?)\}\}")
_MEDIA_SUFFIX = re.compile(r"\.[a-z0-9]{1,5}")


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


def _embed_media(
    tmp: Path, name: str, src: str | Path | None, media: list[str], seen: set[str],
) -> bool:
    if src is None:
        return False
    try:
        safe_src = file_within(Path(src))
    except ValueError:
        return False
    if not safe_src.is_file():
        return False
    # collection.media is one flat folder for every deck, so the name carries the video.
    if Path(name).name != name:
        raise ValueError(f"unsafe media name: {name}")
    if name in seen:
        return True
    dest = file_within(tmp / name)
    shutil.copyfile(safe_src, dest)
    media.append(str(dest))
    seen.add(name)
    return True


def _media_suffix(path: Path, default: str) -> str:
    suffix = path.suffix.lower()
    return suffix if _MEDIA_SUFFIX.fullmatch(suffix) else default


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
    media: list[str] = []
    seen: set[str] = set()
    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        for c in moments:
            t = float(c["time"])
            name = f"8kedu_{video}_{int(t * 10):07d}.jpg"
            image = (
                f'<img src="{name}">'
                if _embed_media(tmp_dir, name, frame_for(c), media, seen)
                else ""
            )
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


def _basic_front(card: Card) -> str:
    if card.kind == "sentence":
        return _CLOZE_MARKUP.sub("____", card.front)
    return card.front


def _language_tags(card: Card) -> list[str]:
    return list(dict.fromkeys(tag for tag in ["8kedu", card.source, *card.tags] if tag))


def _language_link(card: Card) -> str:
    return watch_link(card.source, card.time) if card.source else ""


def build_language_deck(
    cards: list[Card],
    title: str,
    *,
    media_for: Callable[[Card], tuple[Path | None, Path | None]],
) -> bytes:
    """`media_for(card)` returns `(audio_path, image_path)` and may return None for either.
    A card without media still becomes a note; every card keeps a deterministic guid."""
    key = next((card.source for card in cards if card.source), title)
    deck = genanki.Deck(
        zlib.crc32(f"8kedu:language:{key}".encode()) & 0x7FFFFFFF,
        f"8kEdu::{title or key} language",
    )
    media: list[str] = []
    seen: set[str] = set()
    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        for card in cards:
            audio_src, image_src = media_for(card)
            slug = card.source or "video"
            stem = f"8kedu_{slug}_{int(card.time * 10):07d}_{card.kind}"
            audio_name = stem + _media_suffix(audio_src, ".mp3") if audio_src else ""
            image_name = stem + _media_suffix(image_src, ".jpg") if image_src else ""
            audio = (
                f"[sound:{audio_name}]"
                if audio_src and _embed_media(tmp_dir, audio_name, audio_src, media, seen)
                else ""
            )
            image = (
                f'<img src="{image_name}">'
                if image_src and _embed_media(tmp_dir, image_name, image_src, media, seen)
                else ""
            )
            link = _language_link(card)
            common = [audio, image, link, clock(card.time)]
            if card.kind == "cloze":
                deck.add_note(genanki.Note(
                    model=LANGUAGE_CLOZE_MODEL,
                    fields=[_text(card.front), _text(card.back), *common],
                    guid=genanki.guid_for(
                        "8kedu", "language", card.source, f"{card.time:.1f}", card.kind,
                        card.word or card.front,
                    ),
                    tags=_language_tags(card),
                ))
            else:
                deck.add_note(genanki.Note(
                    model=LANGUAGE_BASIC_MODEL,
                    fields=[_text(_basic_front(card)), _text(card.back), *common],
                    guid=genanki.guid_for(
                        "8kedu", "language", card.source, f"{card.time:.1f}", card.kind,
                        card.word or card.front,
                    ),
                    tags=_language_tags(card),
                ))
        buf = io.BytesIO()
        genanki.Package(deck, media_files=media).write_to_file(buf, timestamp=0)
    return buf.getvalue()
