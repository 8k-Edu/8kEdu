"""Versioned widget-spec contracts and analysis input readiness diagnostics."""
from __future__ import annotations

import math
import os
import tempfile
from enum import StrEnum
from pathlib import Path
from typing import Any, TypeGuard, TypedDict, cast

from agent.video_meta import (
    ArtifactCorrupt,
    ArtifactError,
    ArtifactInvalid,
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

SCHEMA_VERSION = "widget-spec-v2"


class WidgetKind(StrEnum):
    MATRIX_MUL = "matrix_mul"
    ATTENTION = "attention"
    SOFTMAX = "softmax"
    FUNCTION_PLOT = "function_plot"
    NOTEBOOK = "notebook"
    SPREADSHEET = "spreadsheet"
    FLASHCARD = "flashcard"
    CONJUGATION = "conjugation"


WIDGET_KINDS: tuple[WidgetKind, ...] = tuple(WidgetKind)
_WIDGET_KIND_VALUES: frozenset[str] = frozenset(kind.value for kind in WidgetKind)


class DurationSource(StrEnum):
    METADATA = "metadata"
    TRANSCRIPT = "transcript"
    FRAMES = "frames"
    CHAPTERS = "chapters"
    DERIVED = "derived"
    NONE = ""


class EvalStatus(StrEnum):
    OK = "ok"
    BELOW_MINIMUM = "below_minimum"
    JUDGE_UNAVAILABLE = "judge_unavailable"
    ERROR = "error"
    SKIPPED = "skipped"
    INPUTS_INVALID = "inputs_invalid"
SPREADSHEET_FEATURES = frozenset({
    "align_left", "align_center", "align_right", "wrap", "shrink", "orientation",
    "merge_center", "bold", "italic", "underline", "fill", "currency", "percent", "decimals",
})
ALLOWED_SPEC_FIELDS = frozenset({
    "has_concept", "widget", "title", "explanation", "params", "time", "frame",
    "schema_version", "id", "recursive_reuse", "user_made",
})
FRAME_TIME_TOLERANCE_S = 10.0


class Diagnostic(TypedDict, total=False):
    code: str
    message: str
    severity: str
    widget_index: int | None
    field: str
    control: str
    check: str
    evidence: Any


def make_diagnostic(code: str, message: str, *, severity: str = "error",
                    widget_index: int | None = None, **extra: Any) -> Diagnostic:
    item: dict[str, Any] = {
        "code": code,
        "message": message,
        "severity": severity,
        "widget_index": widget_index,
    }
    for key, value in extra.items():
        if value is not None:
            item[key] = value
    return cast(Diagnostic, item)


def error_diagnostics(diagnostics: list[Diagnostic]) -> list[Diagnostic]:
    return [item for item in diagnostics if item.get("severity", "error") == "error"]


def diagnostic_codes(diagnostics: list[Diagnostic]) -> list[str]:
    return sorted({str(item.get("code", "")) for item in diagnostics if item.get("code") is not None})


def has_errors(diagnostics: list[Diagnostic]) -> bool:
    return bool(error_diagnostics(diagnostics))


def dedupe_diagnostics(diagnostics: list[Diagnostic]) -> list[Diagnostic]:
    seen: set[tuple[Any, ...]] = set()
    out: list[Diagnostic] = []
    for item in diagnostics:
        key = (item.get("code"), item.get("widget_index"), item.get("field"),
               item.get("control"), item.get("message"))
        if key in seen:
            continue
        seen.add(key)
        out.append(item)
    return out


def is_finite_number(value: Any) -> TypeGuard[int | float]:
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(float(value)))


def _missing_or_invalid(
    spec: dict[str, Any], key: str, index: int | None, diagnostics: list[Diagnostic],
    *, required: bool = True,
) -> Any:
    if key not in spec:
        if required:
            diagnostics.append(make_diagnostic(
                "missing_field", f"spec is missing required field '{key}'",
                widget_index=index, field=key))
        return None
    return spec.get(key)


def validate_params(
    kind: str, params: Any, *, index: int | None = None,
) -> list[Diagnostic]:
    from agent import widgets
    return widgets.validate_params(kind, params, index=index)


def validate_spec(
    spec: Any, *, index: int | None = None, require_placement: bool = True,
) -> list[Diagnostic]:
    diagnostics: list[Diagnostic] = []
    if not isinstance(spec, dict):
        diagnostics.append(make_diagnostic(
            "invalid_spec", "concept spec must be a JSON object", widget_index=index))
        return diagnostics
    data = cast(dict[str, Any], spec)
    for key in data:
        if key not in ALLOWED_SPEC_FIELDS:
            diagnostics.append(make_diagnostic(
                "unknown_field", f"unknown top-level field '{key}'", severity="warning",
                widget_index=index, field=str(key)))

    has_concept = _missing_or_invalid(data, "has_concept", index, diagnostics)
    if "has_concept" in data:
        if not isinstance(has_concept, bool):
            diagnostics.append(make_diagnostic(
                "invalid_field", "'has_concept' must be boolean", widget_index=index,
                field="has_concept"))
        elif has_concept is not True:
            diagnostics.append(make_diagnostic(
                "no_concept", "stored widget specs must have has_concept=true",
                widget_index=index, field="has_concept"))

    widget = _missing_or_invalid(data, "widget", index, diagnostics)
    if "widget" in data:
        if not isinstance(widget, str) or not widget.strip():
            diagnostics.append(make_diagnostic(
                "invalid_field", "'widget' must be a non-empty string", widget_index=index,
                field="widget"))
        elif widget not in _WIDGET_KIND_VALUES:
            diagnostics.append(make_diagnostic(
                "unknown_widget", f"unknown widget kind {widget!r}", widget_index=index,
                field="widget", evidence={"widget": widget}))

    if require_placement:
        for field_name in ("title", "explanation"):
            value = _missing_or_invalid(data, field_name, index, diagnostics)
            if field_name in data and (not isinstance(value, str) or not value.strip()):
                diagnostics.append(make_diagnostic(
                    "invalid_field", f"'{field_name}' must be a non-empty string",
                    widget_index=index, field=field_name))
        time_value = _missing_or_invalid(data, "time", index, diagnostics)
        if "time" in data:
            if not is_finite_number(time_value) or float(time_value) < 0:
                diagnostics.append(make_diagnostic(
                    "invalid_timestamp", "'time' must be a finite number >= 0",
                    widget_index=index, field="time"))
        frame_value = _missing_or_invalid(data, "frame", index, diagnostics)
        if "frame" in data and (not isinstance(frame_value, str) or not frame_value.strip()):
            diagnostics.append(make_diagnostic(
                "invalid_frame", "'frame' must be a non-empty string", widget_index=index,
                field="frame"))

    params = _missing_or_invalid(data, "params", index, diagnostics)
    if "params" in data and not isinstance(params, dict):
        diagnostics.append(make_diagnostic(
            "invalid_field", "'params' must be an object", widget_index=index, field="params"))

    if "schema_version" in data:
        version = data.get("schema_version")
        if not isinstance(version, str) or not version.strip():
            diagnostics.append(make_diagnostic(
                "invalid_field", "'schema_version' must be a non-empty string",
                widget_index=index, field="schema_version"))
        elif version != SCHEMA_VERSION:
            diagnostics.append(make_diagnostic(
                "unsupported_schema_version",
                f"unsupported schema_version {version!r}; expected {SCHEMA_VERSION!r}",
                widget_index=index, field="schema_version", evidence={"schema_version": version}))
    if "id" in data:
        spec_id = data.get("id")
        if not isinstance(spec_id, str) or not spec_id.strip():
            diagnostics.append(make_diagnostic(
                "invalid_field", "'id' must be a non-empty string", widget_index=index,
                field="id"))

    if isinstance(widget, str) and widget in _WIDGET_KIND_VALUES and isinstance(params, dict):
        diagnostics.extend(validate_params(widget, params, index=index))
    return dedupe_diagnostics(diagnostics)


def _video_paths(
    video_id: str, data_dir: Path | str | None,
) -> tuple[Path, Path]:
    root = Path(data_dir) if data_dir is not None else Path("data")
    video_dir = root / video_id
    if (root.name == video_id and not video_dir.exists()
            and ((root / "transcript.json").exists() or (root / "frames.json").exists()
                 or (root / "metadata.json").exists())):
        return root.parent, root
    return root, video_dir


def _transcript_order_diagnostic(
    cues: list[Cue], diagnostics: list[Diagnostic],
) -> None:
    previous_start: float | None = None
    out_of_order = False
    for cue in cues:
        start_value = cue["start"]
        if previous_start is not None and start_value < previous_start - 0.01:
            out_of_order = True
        previous_start = start_value
    if out_of_order and cues:
        diagnostics.append(make_diagnostic(
            "transcript_out_of_order", "transcript cue starts are not monotonic",
            severity="warning", field="transcript"))


def _derive_duration(
    valid_cues: list[Cue], frames: list[Frame], chapters: list[Chapter],
) -> float | None:
    ends: list[float] = [cue["end"] for cue in valid_cues]
    ends.extend(frame["time"] for frame in frames)
    for chapter in chapters:
        ends.append(chapter["end"] if chapter["end"] is not None else chapter["start"])
    positive = [value for value in ends if value > 0]
    return max(positive) if positive else None


def _frame_available_local(video_dir: Path, name: str) -> str:
    if ".." in Path(name).parts or Path(name).name != name:
        return "unsafe"
    path = video_dir / "frames" / name
    try:
        if not path.is_file():
            return "missing"
        if path.stat().st_size <= 0:
            return "empty"
        return "ok"
    except OSError:
        return "missing"


def _frame_available_remote(video_id: str, name: str) -> bool:
    try:
        from agent import storage
        if not storage.enabled():
            return False
        data = storage.fetch_frame(video_id, name)
    except Exception:
        return False
    return isinstance(data, (bytes, bytearray)) and len(data) > 0


def check_analysis_inputs(
    video_id: str, data_dir: Path | str | None = None, *,
    allow_remote: bool = True, check_writable: bool = True,
) -> list[Diagnostic]:
    diagnostics: list[Diagnostic] = []
    if not video_id.strip() or "/" in video_id or "\\" in video_id:
        diagnostics.append(make_diagnostic(
            "invalid_video_id", f"invalid video id: {video_id!r}", field="video_id"))
        return diagnostics
    _root, video_dir = _video_paths(video_id, data_dir)
    if not video_dir.is_dir():
        diagnostics.append(make_diagnostic(
            "missing_video_dir", f"data directory for {video_id} does not exist",
            field="video_dir"))

    transcript_path = video_dir / "transcript.json"
    valid_cues: list[Cue] = []
    if not transcript_path.exists():
        diagnostics.append(make_diagnostic(
            "missing_transcript", "transcript.json is missing", field="transcript"))
    else:
        try:
            valid_cues = load_cues(video_dir)
        except ArtifactCorrupt as error:
            message = str(error)[:200]
            diagnostics.append(make_diagnostic(
                "corrupt_transcript", f"transcript.json is unreadable: {message}",
                field="transcript", evidence={"error": message}))
        except ArtifactInvalid as error:
            partial = error.partial if isinstance(error.partial, list) else []
            valid_cues = [cue for cue in partial if isinstance(cue, dict)]
            if error.is_root:
                diagnostics.append(make_diagnostic(
                    "invalid_transcript", "transcript.json must be a list of cues",
                    field="transcript"))
            else:
                for issue in error.issues:
                    diagnostics.append(make_diagnostic(
                        "invalid_transcript_cue", issue.message,
                        field="transcript", evidence={"cue_index": issue.index}))
                if not valid_cues:
                    diagnostics.append(make_diagnostic(
                        "missing_transcript", "transcript has no valid cues",
                        field="transcript"))
        else:
            if not valid_cues:
                diagnostics.append(make_diagnostic(
                    "missing_transcript", "transcript.json has no cues", field="transcript"))
        _transcript_order_diagnostic(valid_cues, diagnostics)

    duration: float | None = None
    try:
        meta = load_video_meta(video_dir)
    except ArtifactCorrupt as error:
        message = str(error)[:200]
        diagnostics.append(make_diagnostic(
            "corrupt_metadata", f"metadata.json is unreadable: {message}",
            severity="warning", field="metadata"))
    except ArtifactInvalid as error:
        if any(issue.field.split(".", 1)[0] == "duration" for issue in error.issues):
            diagnostics.append(make_diagnostic(
                "invalid_duration_metadata", "metadata.json duration must be positive",
                severity="warning", field="metadata"))
        else:
            message = str(error)[:200]
            diagnostics.append(make_diagnostic(
                "corrupt_metadata", f"metadata.json is unreadable: {message}",
                severity="warning", field="metadata"))
    else:
        if meta.duration is not None and meta.duration > 0:
            duration = meta.duration
        elif "duration" in meta.to_io():
            diagnostics.append(make_diagnostic(
                "invalid_duration_metadata", "metadata.json duration must be positive",
                severity="warning", field="metadata"))

    try:
        chapters = load_chapters(video_dir)
    except ArtifactError:
        chapters = []

    frames_path = video_dir / "frames.json"
    frames: list[Frame] = []
    if not frames_path.exists():
        diagnostics.append(make_diagnostic(
            "missing_frames", "frames.json is missing", field="frames"))
    else:
        try:
            frames = load_frames(video_dir)
        except ArtifactCorrupt as error:
            message = str(error)[:200]
            diagnostics.append(make_diagnostic(
                "corrupt_frames", f"frames.json is unreadable: {message}", field="frames"))
        except ArtifactInvalid as error:
            partial = error.partial if isinstance(error.partial, list) else []
            frames = [frame for frame in partial if isinstance(frame, dict)]
            if error.is_root:
                diagnostics.append(make_diagnostic(
                    "invalid_frames", "frames.json must be a list of frame entries",
                    field="frames"))
            else:
                for issue in error.issues:
                    diagnostics.append(make_diagnostic(
                        "invalid_frame_entry", issue.message,
                        field="frames", evidence={"frame_index": issue.index}))
        else:
            if not frames:
                diagnostics.append(make_diagnostic(
                    "missing_frames", "frames.json has no frames", field="frames"))

    if duration is None:
        duration = _derive_duration(valid_cues, frames, chapters)
    if duration is None:
        diagnostics.append(make_diagnostic(
            "missing_duration", "positive video duration is unavailable", field="duration"))

    if frames:
        missing_reported = 0
        for frame in frames:
            name = frame["file"]
            state = _frame_available_local(video_dir, name)
            if state == "ok":
                continue
            if state == "unsafe":
                diagnostics.append(make_diagnostic(
                    "invalid_frame_entry", f"unsafe frame file path {name!r}",
                    field="frames", evidence={"file": name}))
                missing_reported += 1
                continue
            if allow_remote and _frame_available_remote(video_id, name):
                continue
            diagnostics.append(make_diagnostic(
                "missing_frame_bytes", f"frame image bytes unavailable for {name}",
                field="frames", evidence={"file": name, "reason": state}))
            missing_reported += 1
        if missing_reported and len(frames) == missing_reported:
            diagnostics.append(make_diagnostic(
                "missing_frames", "no referenced frame image bytes are available",
                field="frames"))

    if check_writable and video_dir.is_dir():
        concepts_path = video_dir / "concepts.json"
        if concepts_path.exists() and not concepts_path.is_file():
            diagnostics.append(make_diagnostic(
                "concepts_path_unwritable", "concepts.json path is not a file",
                field="concepts.json"))
        elif concepts_path.exists() and not os.access(concepts_path, os.W_OK):
            diagnostics.append(make_diagnostic(
                "concepts_path_unwritable", "concepts.json is not writable",
                field="concepts.json"))
        else:
            try:
                with tempfile.NamedTemporaryFile(
                        dir=video_dir, prefix=".kedu-write-", delete=True) as probe:
                    probe.write(b"ok")
            except OSError as error:
                diagnostics.append(make_diagnostic(
                    "concepts_path_unwritable",
                    f"video data directory is not writable: {str(error)[:160]}",
                    field="concepts.json"))
    return dedupe_diagnostics(diagnostics)


def persist_analysis_metadata(
    video_id: str, data_dir: Path | str | None,
    *, duration: float | None = None, duration_source: DurationSource | str = DurationSource.NONE,
    transcript_source: str = "", frames_source: str = "",
) -> Path | None:
    _root, video_dir = _video_paths(video_id, data_dir)
    if not video_dir.is_dir():
        return None
    try:
        metadata = load_video_meta(video_dir)
    except ArtifactError:
        metadata = VideoMeta()
    existing = metadata.duration
    if duration is not None and (existing is None or not is_finite_number(existing)
                                 or existing <= 0):
        metadata.duration = round(float(duration), 3)
        metadata.duration_source = str(duration_source or DurationSource.DERIVED)
    elif (metadata.duration is not None and metadata.duration_source == ""
            and "duration_source" not in metadata.to_io() and duration_source):
        metadata.duration_source = str(duration_source)
    if transcript_source:
        metadata.transcript_source = transcript_source
    if frames_source:
        metadata.frames_source = frames_source
    metadata.extra["contract_version"] = SCHEMA_VERSION
    try:
        return write_video_meta(video_dir, metadata, sort_keys=True)
    except OSError:
        return None
