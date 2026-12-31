"""Ingest a YouTube lecture: video + transcript + keyframes.

Usage: uv run ingest.py <youtube_url_or_id> [--out data]
Outputs: <out>/video.mp4, <out>/metadata.json, <out>/transcript.json, <out>/frames/f_<sec>.jpg
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from typing import Any

# host uses `uv run yt-dlp`; the sandbox has yt-dlp on PATH but no uv
YTDLP = ["uv", "run", "yt-dlp"] if shutil.which("uv") is not None else ["yt-dlp"]
# YouTube signs format URLs with JS that yt-dlp has to execute; without a runtime the
# extraction path is deprecated and downloads start 403ing. Only deno is enabled by default.
if shutil.which("deno") is None and shutil.which("node") is not None:
    YTDLP = YTDLP + ["--js-runtimes", "node"]
# inside the OpenShell sandbox, TLS is MITM'd by the egress proxy (which is the real security
# boundary — it allowlists youtube/googlevideo); yt-dlp's certifi doesn't trust that CA.
if os.environ.get("KEDU_SANDBOX") == "1":
    YTDLP = YTDLP + ["--no-check-certificates"]
from pathlib import Path

from agent.video_meta import (
    Chapter,
    Cue,
    Frame,
    VideoMeta,
    write_chapters,
    write_cues,
    write_frames,
    write_video_meta,
)

MAX_FRAMES = 120
FRAME_HEIGHT = 720  # enough for VLM to read code/equations


def run(cmd: list[str], check: bool = True, timeout: int | None = None) -> int:
    print("+", " ".join(cmd))
    return subprocess.run(cmd, check=check, timeout=timeout).returncode


def download(url: str, out: Path) -> Path:
    """Video is required (merge to mkv — always works); subs are best-effort."""
    existing = sorted(out.glob("video.mp4")) + sorted(out.glob("video.mkv")) + sorted(out.glob("video.webm"))
    if not existing:
        run(YTDLP + [
            "-f", "bv*[height<=480]+ba/b[height<=480]/b",
            "--merge-output-format", "mkv",
            "-o", str(out / "video.%(ext)s"),
            url,
        ])
        # subs: separate, non-fatal — many videos have none
        run(YTDLP + [
            "--skip-download",
            "--write-auto-subs", "--write-subs", "--sub-langs", "en.*",
            "-o", str(out / "video.%(ext)s"), url,
        ], check=False)
    found = sorted(out.glob("video.mp4")) + sorted(out.glob("video.mkv")) + sorted(out.glob("video.webm"))
    return found[0]


def parse_vtt(out: Path) -> list[Cue]:
    """VTT → [{start: sec, end: sec, text}], deduped rolling captions."""
    vtts = sorted(out.glob("video*.vtt"))
    if not vtts:
        print("! no subtitles — continuing with frames only (empty transcript)")
        return []
    ts = re.compile(
        r"(\d+):(\d+):(\d+)\.(\d+)\s*-->\s*(\d+):(\d+):(\d+)\.(\d+)"
    )
    cues: list[Cue] = []
    for block in vtts[0].read_text().split("\n\n"):
        m = ts.search(block)
        if not m:
            continue
        g = [int(x) for x in m.groups()]
        start = g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000
        end = g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000
        # drop the rest of the timestamp line (cue settings like align/position)
        lines = block[m.end():].splitlines()[1:] or block[m.end():].splitlines()
        clean = [re.sub(r"<[^>]+>", "", ln).strip() for ln in lines]
        clean = [ln for ln in clean if ln]
        if not clean:
            continue
        # rolling auto-subs: first line repeats the previous cue — keep the last line
        text = clean[-1]
        if cues and (text == cues[-1]["text"] or not text):
            continue
        cues.append({"start": round(start, 2), "end": round(end, 2), "text": text})
    return cues


def duration_sec(video: Path) -> float:
    if shutil.which("ffprobe") is not None:
        p = subprocess.run(
            ["ffprobe", "-v", "quiet", "-show_entries", "format=duration",
             "-of", "csv=p=0", str(video)],
            capture_output=True, text=True, check=True,
        )
        return float(p.stdout.strip())
    # sandbox: only ffmpeg (via imageio-ffmpeg) — parse "Duration: HH:MM:SS.ss" from its stderr
    p = subprocess.run(["ffmpeg", "-i", str(video)], capture_output=True, text=True)
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+\.?\d*)", p.stderr)
    if not m:
        return float(MAX_FRAMES * 10)  # unknown → default sampling cadence
    h, mm, ss = m.groups()
    return int(h) * 3600 + int(mm) * 60 + float(ss)


def extract_frames(video: Path, out: Path, duration: float | None = None) -> list[Frame]:
    """Uniform sampling: MAX_FRAMES frames, timestamp = index * interval."""
    frames_dir = out / "frames"
    frames_dir.mkdir(exist_ok=True)
    for old in frames_dir.glob("*.jpg"):
        old.unlink()
    dur = duration if duration is not None else duration_sec(video)
    interval = max(dur / MAX_FRAMES, 10)
    run([
        "ffmpeg", "-y", "-i", str(video),
        "-vf", f"fps=1/{interval},scale=-2:{FRAME_HEIGHT}",
        "-q:v", "3",
        str(frames_dir / "seq_%06d.jpg"),
    ])
    meta: list[Frame] = []
    for i, raw in enumerate(sorted(frames_dir.glob("seq_*.jpg"))):
        sec = i * interval  # fps filter emits first frame at t≈0, then every interval
        final = frames_dir / f"f_{int(sec):06d}.jpg"
        raw.rename(final)
        meta.append({"time": round(sec, 1), "file": final.name})
    return meta


def write_metadata(out: Path, duration: float, meta: VideoMeta | None = None) -> None:
    payload = (meta or VideoMeta()).model_copy(update={"duration": round(duration, 3)})
    write_video_meta(out, payload)


FRAME_LEAD_S = 2  # section starts this far before the target so the cut lands on a keyframe


def fetch_one_frame(vid: str, t_s: float, frame_file: str, frames_dir: Path,
                    timeout: int | None = 60) -> Path | None:
    """One keyframe from YouTube, for a moment whose jpg exists nowhere.

    Mirrors download()'s 480p selector and extract_frames()' recipe: the library is 480p
    upscaled to 720, so a sharper source would read differently to the VLM. frame_file must
    come from the manifest — `time` is round(sec, 1) while the filename is int(sec)."""
    start = max(0.0, t_s - FRAME_LEAD_S)
    dest = frames_dir / frame_file
    try:
        frames_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory() as td:
            run(YTDLP + [
                "--download-sections", f"*{start}-{t_s + 5}",
                "--force-keyframes-at-cuts",
                "-f", "bv*[height<=480]+ba/b[height<=480]/b",
                "-o", str(Path(td) / "clip.%(ext)s"),
                f"https://www.youtube.com/watch?v={vid}",
            ], timeout=timeout)
            clips = sorted(Path(td).glob("clip.*"))
            if not clips:
                return None
            # --force-keyframes-at-cuts makes the clip start at `start`, so the seek into it
            # is the lead-in, never the absolute timestamp.
            run(["ffmpeg", "-y", "-loglevel", "error", "-ss", str(t_s - start),
                 "-i", str(clips[0]), "-frames:v", "1",
                 "-vf", f"scale=-2:{FRAME_HEIGHT}", "-q:v", "3", str(dest)], timeout=timeout)
        return dest if dest.exists() and dest.stat().st_size else None
    except Exception as e:
        print(f"! frame recovery failed for {vid}@{t_s}: {e}")
        return None


METADATA_PRINT = (
    '{"title":%(title|"")j,"channel":%(channel|"")j,"description":%(description|"")j,'
    '"tags":%(tags|[])j,"categories":%(categories|[])j,"language":%(language|"")j}'
)


def _as_str(value: object) -> str:
    return value if isinstance(value, str) else ""


def _as_str_list(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, str)]


def fetch_metadata(url: str) -> VideoMeta:
    try:
        p = subprocess.run(
            YTDLP + ["--skip-download", "--print", METADATA_PRINT, url],
            capture_output=True, text=True, timeout=60,
        )
        if p.returncode != 0:
            raise RuntimeError(f"yt-dlp exited {p.returncode}")
        raw: Any = json.loads(p.stdout.strip() or "{}")
    except Exception as e:
        print(f"! metadata fetch failed: {e}")
        return VideoMeta()
    if not isinstance(raw, dict):
        return VideoMeta()
    return VideoMeta(
        title=_as_str(raw.get("title")),
        channel=_as_str(raw.get("channel")),
        description=_as_str(raw.get("description")),
        tags=_as_str_list(raw.get("tags")),
        categories=_as_str_list(raw.get("categories")),
        language=_as_str(raw.get("language")),
    )


def fetch_chapters(url: str, out: Path) -> list[Chapter]:
    p = subprocess.run(
        YTDLP + ["--skip-download", "--print", "%(chapters)j", url],
        capture_output=True, text=True,
    )
    try:
        raw: Any = json.loads(p.stdout.strip() or "null") or []
    except json.JSONDecodeError:
        raw = []
    chapters: list[Chapter] = [
        {
            "start": float(c["start_time"]),
            "end": float(c["end_time"]) if c.get("end_time") is not None else None,
            "title": str(c["title"]),
        }
        for c in raw
        if isinstance(c, dict)
    ]
    write_chapters(out, chapters)
    return chapters


def _publish_plan(published: dict[float, str], wanted: dict[float, str],
                  on_disk: set[str]) -> tuple[list[tuple[float, str]], list[str], list[float]]:
    """(to_upload, to_remove, gone), keyed on t_s — the frames primary key. Pure, so the
    reconcile reads without a bucket in the way. Reconciling beats pruning: a frame recovered
    on demand is already analyzed under its filename, so only keys the new manifest has truly
    orphaned land in to_remove."""
    to_upload: list[tuple[float, str]] = []
    stale: list[str] = []
    for t_s, name in wanted.items():
        previous = published.get(t_s)
        if name not in on_disk or (previous is not None and previous.rsplit("/", 1)[-1] == name):
            continue
        if previous is not None:
            stale.append(previous)
        to_upload.append((t_s, name))
    gone = [t_s for t_s in published if t_s not in wanted]
    return to_upload, stale + [published[t_s] for t_s in gone], gone


def upload_frames(vid: str, out: Path, frames: list[Frame], on_upload=None) -> int:
    """Publish `frames`, uploading only what isn't there already. Raises — callers decide
    what's fatal. scripts/backfill_frames.py drives this too."""
    from agent import db, storage
    db.load_env()  # `uv run ingest.py <url>` sources no .env of its own
    if not storage.enabled():
        return 0
    storage.ensure_bucket()

    frames_dir = out / "frames"
    to_upload, to_remove, gone = _publish_plan(
        db.frames_rows(vid), {fr["time"]: fr["file"] for fr in frames},
        {p.name for p in frames_dir.glob("*.jpg")})

    rows = []
    for t_s, name in to_upload:
        rows.append((t_s, storage.upload_frame(vid, frames_dir / name)))
        if on_upload:
            on_upload()
    storage.remove_objects(to_remove)
    db.delete_frames_at(vid, gone)
    db.upsert_frames(vid, rows)
    return len(rows)


def publish_frames(vid: str, out: Path, frames: list[Frame]) -> int:
    """Best-effort upload_frames: a failed publish must not fail an ingest whose local analyze
    works either way. Not in extract_frames(), which never learns the video id."""
    if os.environ.get("KEDU_FRAME_REMOTE") == "0":
        return 0
    try:
        return upload_frames(vid, out, frames)
    except Exception as e:
        print(f"! frame upload skipped: {e}")
        return 0


def video_id(url: str) -> str:
    m = re.search(r"(?:v=|youtu\.be/|embed/)([\w-]{11})", url) or re.match(r"^([\w-]{11})$", url)
    if not m:
        sys.exit(f"can't parse video id from {url}")
    return str(m.group(1))


UPLOAD_ID = re.compile(r"up-[0-9a-f]{12}")  # mirrors serve.py UPLOAD_ID


def ingest_file(src: Path, vid: str, out: Path) -> dict[str, int]:
    """An uploaded video: keyframes only. It has no YouTube page, so there are no captions or
    chapters to fetch, and every yt-dlp step is skipped."""
    out.mkdir(parents=True, exist_ok=True)
    video = out / f"video{src.suffix.lower()}"
    if src.resolve() != video.resolve():
        shutil.copyfile(src, video)
    duration = duration_sec(video)
    frames = extract_frames(video, out, duration)
    write_video_meta(
        out, VideoMeta(duration=round(duration, 3),
                       extra={"source": "upload", "filename": src.name}))
    write_cues(out, [])
    write_chapters(out, [])
    write_frames(out, frames)
    published = publish_frames(vid, out, frames)
    return {"frames": len(frames), "published": published}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("url", nargs="?", help="YouTube URL or id (omit with --file)")
    ap.add_argument("--file", default=None, help="a local video to ingest instead of downloading")
    ap.add_argument("--id", default=None, help="with --file: the upload id (up-<12 hex>)")
    ap.add_argument("--out", default=None, help="default: data/<videoId>")
    args = ap.parse_args()
    if args.file:
        if not args.id or not UPLOAD_ID.fullmatch(args.id):
            sys.exit("--file needs --id up-<12 hex>")
        out = Path(args.out) if args.out else Path("data") / args.id
        done = ingest_file(Path(args.file), args.id, out)
        print(f"done: {done['frames']} frames, {done['published']} frames published → {out}/")
        return
    if not args.url:
        sys.exit("give a YouTube URL, or --file with --id")
    out = Path(args.out) if args.out else Path("data") / video_id(args.url)
    out.mkdir(parents=True, exist_ok=True)

    video = download(args.url, out)
    cues = parse_vtt(out)
    duration = duration_sec(video)
    frames = extract_frames(video, out, duration)
    chapters = fetch_chapters(args.url, out)
    meta = fetch_metadata(args.url)

    write_metadata(out, duration, meta)
    write_cues(out, cues)
    write_frames(out, frames)
    published = publish_frames(video_id(args.url), out, frames)
    print(f"done: {len(cues)} cues, {len(frames)} frames, {len(chapters)} chapters, "
          f"{published} frames published → {out}/")


if __name__ == "__main__":
    main()
