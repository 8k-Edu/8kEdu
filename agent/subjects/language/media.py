"""Frame/audio media helpers for the language subject."""
from __future__ import annotations

import subprocess
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from agent.subjects.language.types import ClozeBox
from agent.video_meta import Frame


@dataclass(frozen=True)
class AudioClip:
    start: float
    end: float


def nearest_frame(frames: Sequence[Frame] | None, time: float) -> Frame | None:
    if frames is None or len(frames) == 0:
        return None
    return min(frames, key=lambda frame: abs(frame["time"] - time))


def clip_audio(
    video_path: Path, start: float, end: float, *, dest: Path | None = None,
) -> Path | None:
    """A short mono low-bitrate clip, or None when the video/ffmpeg is unavailable."""
    if end <= start or not video_path.is_file():
        return None
    target: Path | None = None
    try:
        if dest is None:
            target = Path(tempfile.mkdtemp(prefix="8kedu-clip-")) / f"clip_{int(start)}_{int(end)}.mp3"
        else:
            target = dest
        target.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [
                "ffmpeg", "-y", "-loglevel", "error",
                "-ss", f"{max(0.0, start):.3f}",
                "-i", str(video_path),
                "-t", f"{end - start:.3f}",
                "-vn", "-ac", "1", "-ar", "16000", "-b:a", "48k",
                str(target),
            ],
            check=True, capture_output=True, timeout=60,
        )
    except (OSError, subprocess.SubprocessError):
        if target is not None:
            target.unlink(missing_ok=True)
        return None
    if not target.is_file() or target.stat().st_size == 0:
        target.unlink(missing_ok=True)
        return None
    return target


def blank_cloze(image: Path, box: ClozeBox, dest: Path) -> Path:
    raise NotImplementedError("cloze image blanking lands with the language subject")
