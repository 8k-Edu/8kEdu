"""Frame/audio media helpers for the language subject (skeleton)."""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from agent.subjects.language.types import ClozeBox
from agent.video_meta import Frame


@dataclass(frozen=True)
class AudioClip:
    start: float
    end: float


def nearest_frame(frames: Sequence[Frame], time: float) -> Frame | None:
    if not frames:
        return None
    return min(frames, key=lambda frame: abs(frame["time"] - time))


def clip_audio(source: Path, clip: AudioClip, dest: Path) -> Path:
    raise NotImplementedError("audio clipping lands with the language subject")


def blank_cloze(image: Path, box: ClozeBox, dest: Path) -> Path:
    raise NotImplementedError("cloze image blanking lands with the language subject")
