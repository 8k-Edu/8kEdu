"""Transcript collection — fetch a lecture's captions once, keep them for everyone after.

A video nobody has run ingest.py over has no transcript, and without one the assistant has
nothing to ground an answer in and the widget prompt carries no context. The grabber service
has an archive plus a live fetch, so asking it is how an unprocessed lecture gets cues at all.

Its live fetches cost real proxy bandwidth, so this never asks twice for the same video: a hit
is written to disk and to Postgres, and a video with no captions is remembered as such.
"""
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import NotRequired, TypedDict


class Cue(TypedDict):
    """A transcript cue, times in seconds."""

    start: float
    text: str
    end: NotRequired[float]


class Transcript(TypedDict):
    video_id: str
    cues: list[Cue]
    title: str
    channel: str
    language: str
    source: str
    bytes: int


VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")
DEFAULT_URL = "https://dev.perspectivity.co/transcriptgrabber/api/v1/transcript"
MAX_CUES = 20000
MAX_CUE_CHARS = 500
TIMEOUT = 20.0
# A video without captions stays without them, so re-asking only spends someone's bandwidth.
NEGATIVE_TTL = 6 * 3600

_lock = threading.Lock()
_in_flight: set[str] = set()
_no_captions: dict[str, float] = {}


class Unavailable(RuntimeError):
    """`status` is the service's HTTP code, or None when it was never reached."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


def service_url() -> str:
    return os.environ.get("KEDU_TRANSCRIPT_URL", DEFAULT_URL)


def cues_from(segments) -> list[Cue]:
    """The grabber's segments into our cue shape, dropping what we cannot use.

    `end` is derived by the service from the next segment's start, so a malformed pair can
    arrive reversed; a cue that ends before it begins would break any window search.
    """
    out: list[Cue] = []
    for segment in (segments or [])[:MAX_CUES]:
        try:
            text = str(segment["text"]).strip()[:MAX_CUE_CHARS]
            start = float(segment["start"])
        except (KeyError, TypeError, ValueError):
            continue
        if not text:
            continue
        try:
            end = float(segment.get("end", start))
        except (TypeError, ValueError):
            end = start
        out.append({"start": round(start, 2), "end": round(max(end, start), 2), "text": text})
    return out


def _recently_absent(video: str) -> bool:
    with _lock:
        until = _no_captions.get(video, 0)
    return until > time.time()


def _remember_absent(video: str) -> None:
    with _lock:
        _no_captions[video] = time.time() + NEGATIVE_TTL


def claim(video: str) -> bool:
    """True if this caller now owns the fetch for `video`. Two widgets made on the same lecture
    at once must not become two live fetches."""
    if _recently_absent(video):
        return False
    with _lock:
        if video in _in_flight:
            return False
        _in_flight.add(video)
        return True


def release(video: str) -> None:
    with _lock:
        _in_flight.discard(video)


def fetch(video: str, timeout: float = TIMEOUT) -> Transcript:
    """{video_id, cues, title, channel, language, source, bytes} or raise Unavailable.

    Only the id is sent: the caller may hold a full URL, and passing one on would let a
    crafted link steer what this server asks for.
    """
    if not VIDEO_ID.fullmatch(video or ""):
        raise Unavailable(f"not a YouTube video id: {video!r}")
    url = f"{service_url()}?{urllib.parse.urlencode({'url': video})}"
    headers = {"Accept": "application/json"}
    key = os.environ.get("KEDU_TRANSCRIPT_KEY", "").strip()
    if not key:
        # 401 so the nightly collector stops at once instead of burning the queue on it.
        raise Unavailable("KEDU_TRANSCRIPT_KEY is not set, so the transcript service refuses us", 401)
    # The service only reads the bearer header: X-API-Key alone is a 401 for every video.
    headers["Authorization"] = f"Bearer {key}"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers),
                                    timeout=timeout) as response:
            raw = response.read()
        payload = json.loads(raw)
    except urllib.error.HTTPError as error:
        # 502 is the service saying this video has no captions, or YouTube refused it.
        if error.code == 502:
            _remember_absent(video)
        if error.code in (401, 403):
            raise Unavailable("the transcript service refused our key (KEDU_TRANSCRIPT_KEY)",
                              error.code) from None
        raise Unavailable(f"{error.code} from the transcript service", error.code) from None
    except Exception as error:  # noqa: BLE001 - a collector must never be the thing that fails
        raise Unavailable(str(error)) from None

    cues = cues_from(payload.get("segments"))
    if not cues:
        _remember_absent(video)
        raise Unavailable("no usable cues in the response", 200)
    return {
        "video_id": payload.get("video_id") or video,
        "cues": cues,
        "title": payload.get("title") or "",
        "channel": payload.get("channel") or "",
        "language": payload.get("language") or "",
        "source": payload.get("source") or "",
        "bytes": len(raw),
    }
