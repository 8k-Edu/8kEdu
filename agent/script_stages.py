"""Script-first stage primitives: plan moments from the script, sample frames, brief the visuals.

The planner reads the timestamped transcript and the duration only, so whether a moment exists
never depends on a frame. Frames are sampled afterwards around each moment's teaching time and
the vision stage describes every sampled frame in one request. The protocols below are the whole
contract; `analysis_pipeline.VideoContext` satisfies `ScriptSource` structurally.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Protocol

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

import analyze
from agent.contracts import is_finite_number

MIN_MOMENT_GAP_S = 12.0
PREFER_AFTER_S = 1.5
PLANNER_SCRIPT_CHARS = 40000
CHAPTER_RADIUS_S = 45.0
DEFAULT_MAX_PX = 768
MAX_TERMS = 12
MAX_LIST_ITEMS = 12


class ScriptStageError(RuntimeError):
    """A script-first stage could not produce a usable result."""


class ModelOutputError(ScriptStageError):
    """A model answered with something that is not the requested JSON contract."""


class NoFramesError(ScriptStageError):
    """A moment has no sampled frame to show the vision stage."""


class ScriptSource(Protocol):
    @property
    def video_dir(self) -> Path: ...

    @property
    def cues(self) -> Sequence[Mapping[str, Any]]: ...

    @property
    def frames(self) -> Sequence[Mapping[str, Any]]: ...

    @property
    def duration(self) -> float | None: ...


class TextBackend(Protocol):
    def complete_json(self, prompt: str, system: str | None = None, *,
                      schema: dict[str, Any] | None = None,
                      max_tokens: int | None = None) -> str: ...


class VisionBackend(Protocol):
    def ask_images_json(self, frames: Sequence[Path], prompt: str,
                        system: str | None = None, max_px: int | None = None, *,
                        schema: dict[str, Any] | None = None,
                        max_tokens: int | None = None) -> str: ...


def _clean_items(items: list[str], limit: int = MAX_LIST_ITEMS) -> list[str]:
    cleaned: list[str] = []
    for item in items:
        text = item.strip()[:200]
        if text and text.lower() not in {kept.lower() for kept in cleaned}:
            cleaned.append(text)
    return cleaned[:limit]


def _text_value(value: object) -> str:
    """Normalize the scalar/list/null variants models emit for one text field."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, Mapping):
        return "; ".join(
            f"{key}: {text}" for key, item in value.items()
            if (text := _text_value(item)))
    if isinstance(value, Sequence):
        return "; ".join(part for part in (_text_value(item) for item in value) if part)
    return str(value)


def _text_list(value: object) -> list[str]:
    """Normalize a scalar, list, or null into the list of strings a contract expects."""
    if value is None:
        return []
    if isinstance(value, (str, int, float, bool)):
        return [_text_value(value)]
    if isinstance(value, Mapping):
        return [_text_value(value)]
    if isinstance(value, Sequence):
        items: list[str] = []
        for item in value:
            nested = _text_list(item)
            items.extend(part for part in nested if part)
        return items
    return [str(value)]


class ScriptMoment(BaseModel):
    """One concept chapter, with the instant a widget should appear."""

    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    start: float = Field(ge=0.0)
    end: float = Field(ge=0.0)
    title: str = Field(min_length=1)
    key_idea: str = Field(min_length=1)
    importance: int = Field(ge=1, le=3)
    teaching_time: float = Field(ge=0.0)
    key_terms: list[str] = Field(default_factory=list)
    suggested_pattern: str = ""

    @field_validator("key_terms", mode="after")
    @classmethod
    def _clean_terms(cls, terms: list[str]) -> list[str]:
        return _clean_items(terms, MAX_TERMS)

    @model_validator(mode="after")
    def _order(self) -> ScriptMoment:
        if self.end < self.start:
            raise ValueError(f"end {self.end} precedes start {self.start}")
        if not self.start <= self.teaching_time <= self.end:
            clamped = min(max(self.teaching_time, self.start), self.end)
            return self.model_copy(update={"teaching_time": clamped})
        return self

    def within(self, duration: float | None) -> ScriptMoment | None:
        """Clip the chapter to the video; None when it starts past the end."""
        if duration is None or duration <= 0:
            return self
        if self.start >= duration:
            return None
        end = min(self.end, duration)
        teaching = min(self.teaching_time, end)
        if end == self.end and teaching == self.teaching_time:
            return self
        return self.model_copy(update={"end": end, "teaching_time": teaching})


class ScriptPlan(BaseModel):
    """Planner output: the moments it chose, plus what this stage had to drop."""

    moments: list[ScriptMoment] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class SampledFrame(BaseModel):
    """A frame from the video's manifest, chosen around one moment's teaching time."""

    model_config = ConfigDict(frozen=True, extra="ignore", str_strip_whitespace=True)

    time: float = Field(ge=0.0)
    file: str = Field(min_length=1)
    reason: str = ""

    def path_in(self, video_dir: Path) -> Path:
        name = Path(self.file).name
        if name in ("", ".", ".."):
            raise ScriptStageError(f"unsafe frame file {self.file!r}")
        return Path(video_dir) / "frames" / name


class FrameObservation(BaseModel):
    """What one sampled frame shows, and whether it carries the moment's claim."""

    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    file: str = Field(min_length=1)
    description: str = ""
    relevant: bool = True

    @field_validator("description", mode="before")
    @classmethod
    def _coerce_description(cls, value: object) -> str:
        return _text_value(value)


class VisualBrief(BaseModel):
    """What the vision stage saw on screen for one moment."""

    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    claim: str = Field(min_length=1)
    observations: list[FrameObservation] = Field(default_factory=list)
    primary_frame: str = Field(min_length=1)
    frame_visual: str = ""
    on_screen_text: str = ""
    numbers: list[str] = Field(default_factory=list)
    bounds: list[str] = Field(default_factory=list)
    terms_introduced: list[str] = Field(default_factory=list)
    what_not_to_invent: list[str] = Field(default_factory=list)
    best_interaction: str = ""
    manipulable: bool = True

    @field_validator("claim", "primary_frame", "frame_visual", "on_screen_text",
                     "best_interaction", mode="before")
    @classmethod
    def _coerce_text(cls, value: object) -> str:
        return _text_value(value)

    @field_validator("numbers", "bounds", "terms_introduced", "what_not_to_invent",
                     mode="before")
    @classmethod
    def _coerce_lists(cls, value: object) -> list[str]:
        return _text_list(value)

    @field_validator("numbers", "bounds", "terms_introduced", "what_not_to_invent",
                     mode="after")
    @classmethod
    def _clean_lists(cls, items: list[str]) -> list[str]:
        return _clean_items(items)

    def bind_primary_frame(self, frames: Sequence[SampledFrame]) -> VisualBrief:
        """Point primary_frame at a sampled file, accepting a bare or prefixed filename."""
        by_name = {Path(frame.file).name: frame.file for frame in frames}
        canonical = by_name.get(Path(self.primary_frame).name)
        if canonical is None:
            sampled = ", ".join(sorted(by_name)) or "none"
            raise ModelOutputError(
                f"primary_frame {self.primary_frame!r} is not one of the sampled frames "
                f"({sampled})")
        if canonical == self.primary_frame:
            return self
        return self.model_copy(update={"primary_frame": canonical})


def format_script(cues: Sequence[Mapping[str, Any]],
                  limit: int = PLANNER_SCRIPT_CHARS) -> str:
    """Timestamped cue lines for the planner. `agent.quality.format_transcript` is the same
    shape but importing it pulls in psycopg2 and the db layer."""
    lines: list[str] = []
    total = 0
    for cue in cues:
        text = cue.get("text")
        start = cue.get("start")
        if not isinstance(text, str) or not text.strip() or not is_finite_number(start):
            continue
        end = cue.get("end", start)
        end_value = float(end) if is_finite_number(end) else float(start)
        line = f"[{float(start):.1f}-{end_value:.1f}s] {text.strip()}"
        total += len(line) + 1
        if total > limit:
            break
        lines.append(line)
    return "\n".join(lines)


def chapter_text(source: ScriptSource, moment: ScriptMoment,
                 radius: float = CHAPTER_RADIUS_S) -> str:
    """The teacher's words around the moment (see `analyze.transcript_window`)."""
    return analyze.transcript_window(source.cues, moment.teaching_time, radius=radius)


def _error_summary(error: ValidationError) -> str:
    first = error.errors()[0]
    location = ".".join(str(part) for part in first["loc"])
    return f"{location}: {first['msg']}" if location else str(first["msg"])


def _manifest_frames(frames: Sequence[Mapping[str, Any]]) -> list[SampledFrame]:
    seen: set[str] = set()
    parsed: list[SampledFrame] = []
    for frame in frames:
        time_value = frame.get("time")
        name = frame.get("file")
        if not is_finite_number(time_value) or time_value < 0:
            continue
        if not isinstance(name, str):
            continue
        clean = Path(name.strip()).name
        if clean in ("", ".", "..") or clean in seen:
            continue
        seen.add(clean)
        parsed.append(SampledFrame(time=float(time_value), file=clean))
    return sorted(parsed, key=lambda frame: (frame.time, frame.file))


def _sample_reason(frame_time: float, target: float) -> str:
    delta = frame_time - target
    if abs(delta) < 0.5:
        return "at"
    return "after" if delta > 0 else "before"


def _select(moments: Sequence[ScriptMoment], duration: float | None, count: int,
            warnings: list[str]) -> list[ScriptMoment]:
    fitted: list[ScriptMoment] = []
    for moment in moments:
        clipped = moment.within(duration)
        if clipped is None:
            warnings.append(f"dropped moment {moment.title!r}: starts past the video end")
            continue
        fitted.append(clipped)
    if not fitted:
        raise ModelOutputError("every planned moment starts past the video end")
    kept: list[ScriptMoment] = []
    for moment in sorted(fitted, key=lambda item: (-item.importance, item.teaching_time)):
        if any(abs(moment.teaching_time - other.teaching_time) < MIN_MOMENT_GAP_S
               for other in kept):
            warnings.append(
                f"dropped moment {moment.title!r}: within {MIN_MOMENT_GAP_S:.0f}s of a kept one")
            continue
        kept.append(moment)
    if len(kept) > count:
        warnings.append(f"kept the {count} most important of {len(kept)} distinct moments")
        kept = kept[:count]
    return sorted(kept, key=lambda item: item.teaching_time)


PLANNER_SYSTEM = (
    "You segment a lecture script into concept chapters. You get a timestamped transcript and "
    "the video duration, and nothing else. Find the distinct concepts the teacher states and "
    "place each interactive learning moment at the instant a concept has just been stated. "
    "Work only from the script: no frames, no guesses about slides. JSON only.")

VISION_SYSTEM = (
    "You ground one lecture moment in the frames the video shows around it. You get the "
    "teacher's script for the moment and every sampled frame. Describe only what is visible, "
    "mark the frame that best shows the claim and name it in primary_frame. Never invent "
    "numbers, labels, or diagrams that are not on screen. JSON only.")


def _planner_prompt(source: ScriptSource, count: int) -> str:
    duration = f"{source.duration:.1f}s" if source.duration is not None else "unknown"
    return "\n\n".join([
        f"Video duration: {duration}",
        "Timestamped script:\n" + format_script(source.cues),
        f"Pick at most {count} distinct concept moments, most important first. For each: "
        "start/end = the chapter's span in seconds; title = short concept name; "
        "key_idea = the claim the teacher states, in one sentence; importance = 1 (minor) to "
        "3 (core); teaching_time = the second the concept is fully stated, where the widget "
        "appears (inside start..end, just after the statement); key_terms = the terms the "
        "teacher introduces; suggested_pattern = the interaction that lets a student practice "
        "the idea.",
        'Return JSON only: {"moments": [{"start": 12.0, "end": 40.0, '
        '"title": "Compound growth", "key_idea": "...", "importance": 3, '
        '"teaching_time": 34.0, "key_terms": ["rate"], '
        '"suggested_pattern": "slider"}]}',
    ])


def _brief_prompt(source: ScriptSource, moment: ScriptMoment,
                  frames: Sequence[SampledFrame]) -> str:
    lines = [
        f"Moment: {moment.title} (importance {moment.importance})",
        f"Teaching time: {moment.teaching_time:.1f}s "
        f"(chapter {moment.start:.1f}-{moment.end:.1f}s)",
        f"Claim: {moment.key_idea}",
        "Terms the script introduces: " + (", ".join(moment.key_terms) or "none"),
        "Chapter script:\n" + (chapter_text(source, moment) or "(no transcript)"),
        "Sampled frames, in the order they were sent:",
    ]
    for index, frame in enumerate(frames, start=1):
        lines.append(
            f"{index}. {frame.file} at {frame.time:.1f}s ({frame.reason} the teaching time)")
    lines.append(
        'Return JSON only: {"claim": "...", "observations": [{"file": "...", '
        '"description": "...", "relevant": true}], "primary_frame": "<one of the sampled '
        'files>", "frame_visual": "...", "on_screen_text": "...", "numbers": ["..."], '
        '"bounds": ["..."], "terms_introduced": ["..."], "what_not_to_invent": ["..."], '
        '"best_interaction": "..."}')
    return "\n\n".join(lines)


class ScriptFirstPlanner:
    """The script-first stages: plan from text, sample real frames, brief them in one call."""

    def plan_moments(self, source: ScriptSource, backend: TextBackend,
                     count: int) -> ScriptPlan:
        if count < 1:
            raise ValueError("count must be at least 1")
        try:
            raw = backend.complete_json(
                _planner_prompt(source, count), PLANNER_SYSTEM,
                schema=ScriptPlan.model_json_schema())
        except Exception as error:  # noqa: BLE001 - every backend failure reads the same here
            raise ModelOutputError(f"planner call failed: {error}") from error
        if not isinstance(raw, str):
            raise ModelOutputError("planner returned a non-text response")
        payload = analyze.extract_json(raw)
        if payload is None:
            raise ModelOutputError("planner returned no JSON object")
        items = payload.get("moments")
        if not isinstance(items, list):
            raise ModelOutputError("planner JSON has no moments list")
        warnings: list[str] = []
        moments: list[ScriptMoment] = []
        for index, item in enumerate(items):
            try:
                moments.append(ScriptMoment.model_validate(item))
            except ValidationError as error:
                warnings.append(f"dropped moment {index}: {_error_summary(error)}")
        if not moments:
            raise ModelOutputError("planner returned no usable moments")
        return ScriptPlan(
            moments=_select(moments, source.duration, count, warnings),
            warnings=warnings)

    def sample_frames(self, source: ScriptSource, moment: ScriptMoment,
                      frames_per_moment: int = 3) -> list[SampledFrame]:
        if frames_per_moment < 1:
            raise ValueError("frames_per_moment must be at least 1")
        manifest = _manifest_frames(source.frames)
        if not manifest:
            return []
        target = moment.teaching_time
        ranked = sorted(manifest, key=lambda frame: (
            abs(frame.time - target) - (PREFER_AFTER_S if frame.time >= target else 0.0),
            frame.time, frame.file))
        chosen = ranked[:frames_per_moment]
        return [
            frame.model_copy(update={"reason": _sample_reason(frame.time, target)})
            for frame in sorted(chosen, key=lambda frame: (frame.time, frame.file))
        ]

    def build_visual_brief(self, source: ScriptSource, moment: ScriptMoment,
                           frames: Sequence[SampledFrame], backend: VisionBackend,
                           max_px: int = DEFAULT_MAX_PX) -> VisualBrief:
        if not frames:
            raise NoFramesError(f"moment {moment.title!r} has no sampled frames")
        paths = [frame.path_in(source.video_dir) for frame in frames]
        missing = [path.name for path in paths if not path.is_file()]
        if missing:
            raise NoFramesError(f"sampled frames missing on disk: {', '.join(missing)}")
        try:
            raw = backend.ask_images_json(
                paths, _brief_prompt(source, moment, frames), VISION_SYSTEM, max_px,
                schema=VisualBrief.model_json_schema())
        except Exception as error:  # noqa: BLE001 - every backend failure reads the same here
            raise ModelOutputError(f"vision call failed: {error}") from error
        if not isinstance(raw, str):
            raise ModelOutputError("vision stage returned a non-text response")
        payload = analyze.extract_json(raw)
        if payload is None:
            raise ModelOutputError("vision stage returned no JSON object")
        try:
            brief = VisualBrief.model_validate(payload)
        except ValidationError as error:
            raise ModelOutputError(f"vision brief invalid: {_error_summary(error)}") from error
        return brief.bind_primary_frame(frames)
