"""Typed shapes and I/O for a video's on-disk data artifacts.

Single place that defines and reads/writes metadata.json, transcript.json, frames.json and
chapters.json, so the writers always emit normalized shapes and the readers reject malformed
values with context instead of each caller inventing its own fallback.
"""
from __future__ import annotations

import json
import math
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence, TypedDict, cast

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator


class Cue(TypedDict):
    start: float
    end: float
    text: str


class Frame(TypedDict):
    time: float
    file: str


class Chapter(TypedDict):
    start: float
    end: float | None
    title: str


ROOT_FIELD = "$"


@dataclass(frozen=True)
class ArtifactIssue:
    index: int | None
    field: str
    message: str


class ArtifactError(ValueError):
    kind = "invalid"

    def __init__(
        self,
        message: str,
        *,
        path: Path | None = None,
        issues: Sequence[ArtifactIssue] = (),
        partial: Any = None,
    ) -> None:
        super().__init__(message)
        self.path = path
        self.issues = tuple(issues)
        self.partial = partial

    @property
    def is_root(self) -> bool:
        return any(issue.field == ROOT_FIELD for issue in self.issues)


class ArtifactMissing(ArtifactError):
    kind = "missing"


class ArtifactCorrupt(ArtifactError):
    kind = "corrupt"


class ArtifactInvalid(ArtifactError):
    kind = "invalid"


class VideoMetaError(ArtifactInvalid):
    pass


class Detection(BaseModel):
    """Detected lesson classification; unrecognised keys survive a round-trip."""

    model_config = ConfigDict(extra="allow", strict=True)

    subject: str = ""
    target_language: str = ""
    lesson_type: str = ""
    confidence: float | None = None


_VIDEO_META_FIELDS = frozenset({
    "duration", "duration_source", "title", "channel", "description", "tags",
    "categories", "language", "transcript_source", "frames_source", "subject",
    "target_language", "lesson_type", "detection", "extra",
})


class VideoMeta(BaseModel):
    model_config = ConfigDict(extra="allow", strict=True)

    duration: float | None = None
    duration_source: str = ""
    title: str = ""
    channel: str = ""
    description: str = ""
    tags: list[str] = Field(default_factory=list)
    categories: list[str] = Field(default_factory=list)
    language: str = ""
    transcript_source: str = ""
    frames_source: str = ""
    subject: str = ""
    target_language: str = ""
    lesson_type: str = ""
    detection: Detection | None = None
    extra: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _fold_unknown_keys(cls, data: Any) -> Any:
        if not isinstance(data, Mapping):
            return data
        raw = cast(Mapping[str, Any], data)
        extra_raw = raw.get("extra")
        if "extra" in raw and not isinstance(extra_raw, Mapping):
            return data
        extra = dict(cast(Mapping[str, Any], extra_raw)) if isinstance(extra_raw, Mapping) else {}
        payload: dict[str, Any] = {}
        for key, value in raw.items():
            if key == "extra":
                continue
            if key in _VIDEO_META_FIELDS:
                payload[key] = value
            else:
                extra[key] = value
        if extra:
            payload["extra"] = extra
        return payload

    @classmethod
    def from_io(cls, raw: Any) -> VideoMeta:
        if not isinstance(raw, Mapping):
            raise VideoMetaError(
                "metadata.json must be a JSON object",
                issues=(ArtifactIssue(None, ROOT_FIELD, "metadata.json must be a JSON object"),),
            )
        try:
            return cls.model_validate(raw)
        except ValidationError as error:
            issues = tuple(
                ArtifactIssue(
                    None,
                    ".".join(str(part) for part in item.get("loc", ())) or ROOT_FIELD,
                    str(item.get("msg", "")),
                )
                for item in error.errors()
            )
            raise VideoMetaError(str(error), issues=issues) from None

    def to_io(self) -> dict[str, Any]:
        data: dict[str, Any] = self.model_dump(
            exclude_unset=True, exclude={"extra"}, mode="python")
        extra = dict(self.model_extra or {})
        extra.update(self.extra)
        data.update(extra)
        return data

    def get(self, key: str, default: Any = None) -> Any:
        if key in _VIDEO_META_FIELDS and key != "extra":
            return getattr(self, key)
        return self.extra.get(key, default)


def _finite_number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        return number if math.isfinite(number) else None
    return None


def _read_json_file(path: Path) -> Any:
    try:
        text = path.read_text()
    except FileNotFoundError:
        raise ArtifactMissing(f"{path.name} is missing", path=path) from None
    except OSError as error:
        raise ArtifactCorrupt(f"{path.name} is unreadable: {error}", path=path) from None
    try:
        return json.loads(text)
    except ValueError as error:
        raise ArtifactCorrupt(f"{path.name} is not valid JSON: {error}", path=path) from None


def _normalize_cue(raw: Any) -> Cue:
    if not isinstance(raw, Mapping):
        raise ValueError("transcript cue must be an object")
    source = cast(Mapping[str, Any], raw)
    start = _finite_number(source.get("start"))
    if start is None or start < 0:
        raise ValueError("transcript cue requires finite start >= 0")
    end_raw = source.get("end")
    if end_raw is None:
        end = start
    else:
        end_value = _finite_number(end_raw)
        if end_value is None:
            raise ValueError("transcript cue requires finite end")
        end = end_value
    if end < start:
        raise ValueError("transcript cue timestamps must satisfy 0 <= start <= end")
    text = source.get("text")
    if not isinstance(text, str) or not text.strip():
        raise ValueError("transcript cue requires non-empty text")
    return {"start": start, "end": end, "text": text}


def normalize_cues(raw: Any) -> list[Cue]:
    if not isinstance(raw, list):
        message = "transcript.json must be a list of cues"
        raise ArtifactInvalid(
            message, issues=(ArtifactIssue(None, ROOT_FIELD, message),), partial=[])
    cues: list[Cue] = []
    issues: list[ArtifactIssue] = []
    for cue_index, item in enumerate(cast(list[Any], raw)):
        try:
            cues.append(_normalize_cue(item))
        except ValueError as error:
            issues.append(ArtifactIssue(cue_index, "transcript", str(error)))
    if issues:
        raise ArtifactInvalid(
            f"transcript.json has {len(issues)} invalid cue(s)",
            issues=issues, partial=cues)
    return cues


def _normalize_frame(raw: Any, *, basename: bool = False) -> Frame:
    if not isinstance(raw, Mapping):
        raise ValueError("frame entry requires finite time >= 0 and a file name")
    source = cast(Mapping[str, Any], raw)
    time_value = _finite_number(source.get("time"))
    file_value = source.get("file")
    if (time_value is None or time_value < 0
            or not isinstance(file_value, str) or not file_value.strip()):
        raise ValueError("frame entry requires finite time >= 0 and a file name")
    name = file_value.strip()
    if basename:
        name = name.rsplit("/", 1)[-1]
        if name in ("", ".", "..") or "/" in name or "\\" in name:
            raise ValueError("frame entry requires a file name")
    return {"time": time_value, "file": name}


def normalize_frames(
    raw: Any, *, basename: bool = False, sort: bool = False,
) -> list[Frame]:
    if not isinstance(raw, list):
        message = "frames.json must be a list of frame entries"
        raise ArtifactInvalid(
            message, issues=(ArtifactIssue(None, ROOT_FIELD, message),), partial=[])
    frames: list[Frame] = []
    issues: list[ArtifactIssue] = []
    for frame_index, item in enumerate(cast(list[Any], raw)):
        try:
            frames.append(_normalize_frame(item, basename=basename))
        except ValueError as error:
            issues.append(ArtifactIssue(frame_index, "frames", str(error)))
    if issues:
        raise ArtifactInvalid(
            f"frames.json has {len(issues)} invalid frame entry(s)",
            issues=issues, partial=frames)
    if sort:
        frames.sort(key=lambda item: (item["time"], item["file"]))
    return frames


def _normalize_chapter(raw: Any) -> Chapter:
    if not isinstance(raw, Mapping):
        raise ValueError("chapter entry must be an object")
    source = cast(Mapping[str, Any], raw)
    start = _finite_number(source.get("start"))
    if start is None or start < 0:
        raise ValueError("chapter entry requires finite start >= 0")
    end_raw = source.get("end")
    end: float | None
    if end_raw is None:
        end = None
    else:
        end = _finite_number(end_raw)
        if end is None:
            raise ValueError("chapter entry requires finite end or null")
    title_raw = source.get("title")
    if title_raw is None:
        title = ""
    elif isinstance(title_raw, str):
        title = title_raw
    else:
        raise ValueError("chapter title must be a string")
    return {"start": start, "end": end, "title": title}


def normalize_chapters(raw: Any) -> list[Chapter]:
    if not isinstance(raw, list):
        message = "chapters.json must be a list of chapters"
        raise ArtifactInvalid(
            message, issues=(ArtifactIssue(None, ROOT_FIELD, message),), partial=[])
    chapters: list[Chapter] = []
    issues: list[ArtifactIssue] = []
    for chapter_index, item in enumerate(cast(list[Any], raw)):
        try:
            chapters.append(_normalize_chapter(item))
        except ValueError as error:
            issues.append(ArtifactIssue(chapter_index, "chapters", str(error)))
    if issues:
        raise ArtifactInvalid(
            f"chapters.json has {len(issues)} invalid chapter(s)",
            issues=issues, partial=chapters)
    return chapters


def load_video_meta(video_dir: Path) -> VideoMeta:
    path = video_dir / "metadata.json"
    if not path.exists():
        return VideoMeta()
    raw = _read_json_file(path)
    try:
        return VideoMeta.from_io(raw)
    except VideoMetaError as error:
        raise VideoMetaError(str(error), path=path, issues=error.issues) from None


def load_cues(video_dir: Path) -> list[Cue]:
    path = video_dir / "transcript.json"
    if not path.exists():
        return []
    raw = _read_json_file(path)
    try:
        return normalize_cues(raw)
    except ArtifactInvalid as error:
        raise ArtifactInvalid(
            str(error), path=path, issues=error.issues, partial=error.partial) from None


def load_frames(video_dir: Path) -> list[Frame]:
    path = video_dir / "frames.json"
    if not path.exists():
        return []
    raw = _read_json_file(path)
    try:
        return normalize_frames(raw)
    except ArtifactInvalid as error:
        raise ArtifactInvalid(
            str(error), path=path, issues=error.issues, partial=error.partial) from None


def load_chapters(video_dir: Path) -> list[Chapter]:
    path = video_dir / "chapters.json"
    if not path.exists():
        return []
    raw = _read_json_file(path)
    try:
        return normalize_chapters(raw)
    except ArtifactInvalid as error:
        raise ArtifactInvalid(
            str(error), path=path, issues=error.issues, partial=error.partial) from None


def _atomic_write_json(path: Path, payload: Any, *, sort_keys: bool = False) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{os.getpid()}.{time.time_ns()}.tmp")
    try:
        temp.write_text(json.dumps(payload, indent=1, default=str, sort_keys=sort_keys))
        os.replace(temp, path)
    except OSError:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return path


def write_video_meta(
    video_dir: Path, meta: VideoMeta | Mapping[str, Any], *, sort_keys: bool = False,
) -> Path:
    model = meta if isinstance(meta, VideoMeta) else VideoMeta.from_io(meta)
    return _atomic_write_json(video_dir / "metadata.json", model.to_io(), sort_keys=sort_keys)


def write_cues(video_dir: Path, cues: Sequence[Cue | Mapping[str, Any]]) -> Path:
    payload = normalize_cues([dict(cue) for cue in cues])
    return _atomic_write_json(video_dir / "transcript.json", payload)


def write_frames(video_dir: Path, frames: Sequence[Frame | Mapping[str, Any]]) -> Path:
    payload = normalize_frames([dict(frame) for frame in frames])
    return _atomic_write_json(video_dir / "frames.json", payload)


def write_chapters(video_dir: Path, chapters: Sequence[Chapter | Mapping[str, Any]]) -> Path:
    payload = normalize_chapters([dict(chapter) for chapter in chapters])
    return _atomic_write_json(video_dir / "chapters.json", payload)
