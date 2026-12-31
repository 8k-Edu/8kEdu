"""Analysis pipeline: readiness gate, deterministic repair, minimum set, EDU-METER repair loop."""
from __future__ import annotations

import argparse
import copy
import json
import logging
import os
import re
import sys
import time
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from enum import StrEnum
from pathlib import Path
from typing import Any, Callable, Sequence, cast

import analyze
from agent import catalog_meta, contracts, widget_checks
from agent.subjects.language.detect import detect_subject
from agent.video_meta import (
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
from agent.contracts import (
    Diagnostic,
    DurationSource,
    EvalStatus,
    FRAME_TIME_TOLERANCE_S,
    SCHEMA_VERSION,
    check_analysis_inputs,
    diagnostic_codes,
    make_diagnostic,
    validate_spec,
)


DEFAULT_RUBRIC_VERSION = "edu-meter-v1"

logger = logging.getLogger(__name__)


class AnalysisMode(StrEnum):
    AUTO = "auto"
    STAGED = "staged"
    ONE_SHOT = "one_shot"


ANALYSIS_MODES: tuple[AnalysisMode, ...] = tuple(AnalysisMode)
VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")


@dataclass(frozen=True)
class PipelineConfig:
    video_id: str
    data_dir: Path
    backend_name: str = "mlx"
    genre: analyze.Genre | str = analyze.Genre.AUTO
    max_px: int | None = None
    start: int = 0
    limit: int = 0
    out_name: str = "concepts.json"
    repair_rounds: int = 2
    judge_repair_rounds: int = 2
    min_widgets: int = 5
    target_score: int = 70
    skip_readiness: bool = False
    score: bool = True
    write_report: bool = True
    judge_max_widget_repairs: int = 4
    concurrency: int = 1
    prompt_system: str | None = None
    write_db: bool = True
    mode: AnalysisMode | str = AnalysisMode.AUTO


@dataclass
class VideoContext:
    video_id: str
    data_dir: Path
    video_dir: Path
    cues: list[Cue]
    frames: list[Frame]
    duration: float | None
    duration_source: DurationSource = DurationSource.NONE
    metadata: VideoMeta = field(default_factory=VideoMeta)
    chapters: list[Chapter] = field(default_factory=list)
    ready: bool = True
    readiness: dict[str, Any] = field(default_factory=dict)
    frame_bytes_available: list[str] = field(default_factory=list)


@dataclass
class Candidate:
    frame: Frame
    context: str
    spec: dict[str, Any]
    source: str = "generated"
    repaired: bool = False
    difficulty: str = ""


@dataclass
class RejectedCandidate:
    frame: Frame
    context: str
    raw_error: str
    source: str = "generated"
    difficulty: str = ""


def _env_int(name: str, default: int, *, minimum: int = 0) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return max(minimum, value)


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def config_from_env(
    video_id: str, data_dir: Path | str = "data", *,
    backend_name: str = "mlx", genre: analyze.Genre | str = analyze.Genre.AUTO,
) -> PipelineConfig:
    base = Path(data_dir)
    return PipelineConfig(
        video_id=video_id,
        data_dir=base,
        backend_name=backend_name,
        genre=genre,
        max_px=None,
        start=0,
        limit=0,
        out_name="concepts.json",
        repair_rounds=_env_int("KEDU_ANALYSIS_REPAIR_ROUNDS", 2),
        judge_repair_rounds=_env_int("KEDU_ANALYSIS_JUDGE_REPAIR_ROUNDS", 2),
        min_widgets=_env_int("KEDU_ANALYSIS_MIN_WIDGETS", 5),
        target_score=_env_int("KEDU_ANALYSIS_TARGET_SCORE", 70, minimum=0),
        skip_readiness=_env_bool("KEDU_ANALYSIS_SKIP_READINESS"),
        score=not _env_bool("KEDU_ANALYSIS_SKIP_JUDGE"),
        judge_max_widget_repairs=_env_int("KEDU_ANALYSIS_JUDGE_MAX_WIDGET_REPAIRS", 4),
        write_db=_env_bool("KEDU_ANALYSIS_WRITE_DB", True),
        mode=analysis_mode_from_env(),
    )


def analysis_mode_from_env() -> AnalysisMode:
    raw = os.environ.get("KEDU_ANALYSIS_MODE", "auto").strip().lower()
    try:
        return AnalysisMode(raw)
    except ValueError:
        return AnalysisMode.AUTO


def resolve_analysis_mode(config: PipelineConfig, *, recursive: bool = False) -> AnalysisMode:
    """auto routes staged only on the OpenCode cloud route; concept-graph runs need the sweep."""
    mode = config.mode.strip().lower()
    if mode == AnalysisMode.STAGED or mode == AnalysisMode.ONE_SHOT:
        return AnalysisMode(mode)
    if recursive:
        return AnalysisMode.ONE_SHOT
    if config.backend_name == "openrouter" and analyze.opencode_configured():
        return AnalysisMode.STAGED
    return AnalysisMode.ONE_SHOT


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _redact_short(error: BaseException | str, limit: int = 200) -> str:
    text = str(error)
    try:
        from agent.redact import redact
        text = redact(text, limit)
    except Exception:
        text = text[:limit]
    return text[:limit]


def _paths(video_id: str, base: Path) -> tuple[Path, Path]:
    video_dir = base / video_id
    if (base.name == video_id and not video_dir.exists()
            and ((base / "transcript.json").exists() or (base / "frames.json").exists()
                 or (base / "metadata.json").exists())):
        return base.parent, base
    return base, video_dir


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def _derive_duration(
    cues: list[Cue], frames: list[Frame], chapters: list[Chapter],
) -> tuple[float | None, DurationSource]:
    values: list[tuple[float, DurationSource]] = []
    for cue in cues:
        values.append((cue["end"], DurationSource.TRANSCRIPT))
    for frame in frames:
        values.append((frame["time"], DurationSource.FRAMES))
    for chapter in chapters:
        value = chapter["end"] if chapter["end"] is not None else chapter["start"]
        values.append((value, DurationSource.CHAPTERS))
    positive = [(value, source) for value, source in values if value > 0]
    if not positive:
        return None, DurationSource.NONE
    best_value, best_source = max(positive, key=lambda item: item[0])
    return best_value, best_source


def _detect_and_persist_subject(metadata: VideoMeta, video_dir: Path) -> VideoMeta:
    if metadata.subject.strip() or not video_dir.is_dir():
        return metadata
    try:
        detected = detect_subject(metadata)
    except Exception as error:
        logger.debug("subject detection failed for %s: %s", video_dir.name, error, exc_info=True)
        return metadata
    if not detected.subject:
        return metadata
    try:
        write_video_meta(video_dir, detected)
    except OSError as error:
        logger.debug("subject metadata write failed for %s: %s", video_dir.name, error)
    return detected


def load_video_context(video_id: str, data_dir: Path | str = "data") -> VideoContext:
    base = Path(data_dir)
    _root, video_dir = _paths(video_id, base)
    try:
        metadata = load_video_meta(video_dir)
    except ArtifactError:
        metadata = VideoMeta()
    metadata = _detect_and_persist_subject(metadata, video_dir)
    try:
        cues = load_cues(video_dir)
    except ArtifactInvalid as error:
        cues = error.partial if isinstance(error.partial, list) else []
    except ArtifactError:
        cues = []
    try:
        frames = load_frames(video_dir)
    except ArtifactInvalid as error:
        frames = error.partial if isinstance(error.partial, list) else []
    except ArtifactError:
        frames = []
    try:
        chapters = load_chapters(video_dir)
    except ArtifactInvalid as error:
        chapters = error.partial if isinstance(error.partial, list) else []
    except ArtifactError:
        chapters = []
    duration: float | None = None
    duration_source = DurationSource.NONE
    meta_duration = metadata.duration
    if meta_duration is not None and meta_duration > 0:
        duration = meta_duration
        duration_source = DurationSource.METADATA
    if duration is None:
        duration, duration_source = _derive_duration(cues, frames, chapters)
    available: list[str] = []
    for frame in frames:
        name = frame["file"]
        if ".." in Path(name).parts or Path(name).name != name:
            continue
        path = video_dir / "frames" / name
        try:
            if path.is_file() and path.stat().st_size > 0:
                available.append(name)
        except OSError:
            continue
    return VideoContext(
        video_id=video_id,
        data_dir=base,
        video_dir=video_dir,
        cues=cues,
        frames=frames,
        duration=duration,
        duration_source=duration_source,
        metadata=metadata,
        chapters=chapters,
        frame_bytes_available=available,
    )


def prepare_analysis_inputs(
    video_id: str, data_dir: Path | str = "data", *,
    skip_readiness: bool | None = None, allow_remote: bool = True,
) -> tuple[VideoContext | None, dict[str, Any]]:
    base = Path(data_dir)
    skip = _env_bool("KEDU_ANALYSIS_SKIP_READINESS") if skip_readiness is None else skip_readiness
    diagnostics = contracts.check_analysis_inputs(video_id, base, allow_remote=allow_remote)
    errors = contracts.error_diagnostics(diagnostics)
    warnings = [item for item in diagnostics if item.get("severity") == "warning"]
    readiness: dict[str, Any] = {
        "ok": (not errors) or skip,
        "gated": not skip,
        "skipped": skip,
        "diagnostics": diagnostics,
        "error_codes": diagnostic_codes(errors),
        "warning_codes": diagnostic_codes(warnings),
    }
    if errors and not skip:
        return None, readiness
    context = load_video_context(video_id, base)
    context.ready = not errors or skip
    if not errors:
        context.frame_bytes_available = [frame["file"] for frame in context.frames]
    readiness.update({
        "duration": context.duration,
        "duration_source": context.duration_source,
        "transcript_cues": len(context.cues),
        "frames": len(context.frames),
        "frame_bytes_available": len(context.frame_bytes_available),
    })
    context.readiness = readiness
    if context.video_dir.is_dir():
        contracts.persist_analysis_metadata(
            video_id, base, duration=context.duration,
            duration_source=context.duration_source,
            transcript_source="local" if context.cues else "",
            frames_source="local" if context.frames else "")
        try:
            context.metadata = load_video_meta(context.video_dir)
        except ArtifactError:
            pass
    return context, readiness

def _frame_path(context: VideoContext, frame_file: str) -> Path:
    name = Path(frame_file).name
    frame = context.video_dir / "frames" / name
    resolved, _source, _ms = analyze.resolve_frame(frame, context.video_id)
    return resolved


def _difficulty_note(context: VideoContext, time_value: float) -> str:
    try:
        return analyze.difficulty_note(context.cues, time_value, context.duration)
    except Exception:
        return ""


def _ask_frame(
    backend: Any, frame_path: Path, context: str, max_px: int | None, system: str,
) -> str:
    ask = getattr(backend, "ask", None)
    if not callable(ask):
        ask_text = getattr(backend, "ask_text", None)
        if callable(ask_text):
            text = ask_text(context, system=system)
            return text if isinstance(text, str) else str(text)
        raise RuntimeError("backend does not implement ask")
    try:
        value = ask(frame_path, context, max_px=max_px, system=system)
    except TypeError:
        try:
            value = ask(frame_path, context, max_px=max_px)
        except TypeError:
            value = ask(frame_path, context)
    return value if isinstance(value, str) else str(value)


def _ask_text(backend: Any, prompt: str, system: str) -> str:
    ask_text = getattr(backend, "ask_text", None)
    if callable(ask_text):
        try:
            value = ask_text(prompt, system=system)
        except TypeError:
            value = ask_text(prompt)
        return value if isinstance(value, str) else str(value)
    return _ask_frame(backend, Path("."), prompt, None, system)


def _is_no_concept(spec: Any) -> bool:
    if not isinstance(spec, dict):
        return True
    if spec.get("has_concept") is False:
        return True
    widget = spec.get("widget")
    return bool(isinstance(widget, str) and widget.strip().lower() == "none")


def _placed_spec(candidate: Candidate, context: VideoContext) -> dict[str, Any]:
    spec: dict[str, Any] = dict(candidate.spec)
    frame = candidate.frame
    frame_time = float(frame["time"])
    completion = widget_checks.teach_completion_time(spec, context.cues)
    placement = frame_time
    if completion is not None:
        desired = max(widget_checks.MIN_WIDGET_TIME_S,
                      completion + widget_checks.TEACH_SETTLE_S)
        if abs(frame_time - desired) <= FRAME_TIME_TOLERANCE_S:
            placement = desired
    spec["time"] = placement
    spec["frame"] = frame["file"]
    candidate.spec = spec
    return spec


def _verify_candidate(
    candidate: Candidate, index: int, context: VideoContext, *, run_code: bool = True,
) -> list[Diagnostic]:
    spec = _placed_spec(candidate, context)
    return widget_checks.verify_spec(
        spec, index=index, duration=context.duration, frames=context.frames,
        frame_bytes=context.frame_bytes_available,
        transcript=context.cues, run_code=run_code)


def _initial_diagnostics(
    candidate: Candidate | RejectedCandidate, index: int, context: VideoContext,
) -> list[Diagnostic]:
    if isinstance(candidate, RejectedCandidate):
        return [make_diagnostic(
            "invalid_json", candidate.raw_error or "model response was not valid JSON",
            widget_index=index)]
    return _verify_candidate(candidate, index, context)


def _compact_diagnostic(item: Diagnostic) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key in ("code", "message", "severity", "field", "control", "check", "evidence"):
        if key in item:
            out[key] = item[key]
    return out


def _compact_diagnostics(items: list[Diagnostic]) -> list[dict[str, Any]]:
    return [_compact_diagnostic(item) for item in items]


_WIDGET_RULES = (
    "Only emit a widget for a claim the teacher has completely finished explaining by this "
    "moment; never at 0s, during opening setup, or mid-explanation. Match the section "
    "difficulty and use only terms/symbols the speaker used or that the widget explains in "
    "plain language. Every interactive element must materially change what the learner sees; "
    "no decorative or dead controls. For notebooks, design the interaction yourself around "
    "the idea rather than using a stock template: prefer one cell, extra cells must add "
    "distinct interactive or visual value (never a static recap), and a multi-cell notebook "
    "needs one cell_titles entry per cell. Recreating the frame's visual interactively is "
    "valid when it adds manipulation. Never duplicate a widget or claim that already exists "
    "in this lecture."
)


def _repair_system(system: str) -> str:
    return (
        system
        + "\n\nREPAIR MODE: The previous widget spec failed deterministic checks. "
        "Return ONE complete replacement concept spec JSON for the same frame and teachable "
        "moment that fixes every listed diagnostic. Keep every interactive element genuinely "
        "bound to the formula/code/rendered output, make computations finite and non-trivial, "
        "and ground title/explanation/values in the transcript window and frame. "
        + _WIDGET_RULES + " Reply with ONLY the JSON object."
    )


def _judge_repair_system(system: str) -> str:
    return (
        system
        + "\n\nJUDGE REPAIR MODE: An end-of-pipeline EDU-METER judge found correctness, "
        "usefulness, or key-moment coverage problems. Return one complete replacement or "
        "additional concept spec JSON that directly addresses the structured feedback. Keep "
        "it grounded in the transcript window and frame, with bound interactive controls and "
        "finite numeric outputs. " + _WIDGET_RULES + " Reply with ONLY the JSON object."
    )


def _repair_context(
    candidate: Candidate | RejectedCandidate, diagnostics: list[Diagnostic],
    feedback: dict[str, Any] | None = None,
    existing: list[dict[str, Any]] | None = None,
) -> str:
    current_spec: dict[str, Any] | None = (
        candidate.spec if isinstance(candidate, Candidate) else None)
    payload: dict[str, Any] = {
        "current_spec": current_spec,
        "diagnostics": _compact_diagnostics(diagnostics),
    }
    if feedback is not None:
        payload["judge_feedback"] = feedback
    if existing is not None:
        payload["existing_widgets"] = existing
    sections = []
    if candidate.difficulty:
        sections.append(candidate.difficulty)
    sections.extend([
        f'Teacher is saying: "{candidate.context}"',
        "Current widget spec: " + json.dumps(current_spec, ensure_ascii=False, default=str),
        "Structured feedback: " + json.dumps(payload, ensure_ascii=False, default=str),
        _WIDGET_RULES,
        "Fix every error-level diagnostic. Return the complete replacement concept spec JSON only.",
    ])
    return "\n\n".join(sections)


def _repair_candidate(
    candidate: Candidate | RejectedCandidate, index: int, diagnostics: list[Diagnostic],
    context: VideoContext, backend: Any, system: str, max_px: int | None,
    max_rounds: int, existing: list[dict[str, Any]] | None = None,
) -> tuple[Candidate | RejectedCandidate, list[Diagnostic], list[dict[str, Any]]]:
    attempts: list[dict[str, Any]] = []
    current = diagnostics
    if max_rounds <= 0:
        return candidate, current, attempts
    for round_number in range(1, max_rounds + 1):
        if not contracts.has_errors(current):
            break
        frame_path = _frame_path(context, candidate.frame["file"])
        repair_context = _repair_context(candidate, current, existing=existing)
        try:
            raw = _ask_frame(
                backend, frame_path, repair_context, max_px, _repair_system(system))
        except Exception as error:
            attempts.append({
                "stage": "deterministic", "round": round_number,
                "widget_index": index, "codes": diagnostic_codes(current),
                "accepted": False, "error": _redact_short(error),
            })
            continue
        new_spec = analyze.extract_json(raw)
        if not isinstance(new_spec, dict) or _is_no_concept(new_spec):
            attempts.append({
                "stage": "deterministic", "round": round_number,
                "widget_index": index, "codes": diagnostic_codes(current) or ["invalid_json"],
                "accepted": False, "error": "repair response was not a usable concept spec",
            })
            continue
        new_candidate = Candidate(
            frame=candidate.frame, context=candidate.context, spec=new_spec,
            source=candidate.source, difficulty=candidate.difficulty)
        new_diagnostics = _verify_candidate(new_candidate, index, context)
        accepted = not contracts.has_errors(new_diagnostics)
        attempts.append({
            "stage": "deterministic", "round": round_number,
            "widget_index": index, "codes": diagnostic_codes(new_diagnostics[:8]),
            "accepted": accepted,
        })
        candidate = new_candidate
        candidate.repaired = accepted
        current = new_diagnostics
        if accepted:
            break
    return candidate, current, attempts


def _final_spec_dict(spec: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(spec)
    out["schema_version"] = SCHEMA_VERSION
    return out


def _write_json_atomic(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{os.getpid()}.{time.time_ns()}.tmp")
    try:
        temp.write_text(json.dumps(payload, indent=1, default=str))
        os.replace(temp, path)
    except OSError:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _write_concepts(path: Path, specs: list[dict[str, Any]]) -> None:
    _write_json_atomic(path, specs)


def write_analysis_report(
    video_id: str, data_dir: Path | str, report: dict[str, Any],
) -> Path | None:
    base = Path(data_dir)
    _root, video_dir = _paths(video_id, base)
    if not video_dir.is_dir():
        return None
    path = video_dir / "analysis_report.json"
    _write_json_atomic(path, report)
    return path


def load_analysis_report(
    video_id: str, data_dir: Path | str | None = None,
) -> dict[str, Any] | None:
    base = Path(data_dir) if data_dir is not None else Path("data")
    _root, video_dir = _paths(video_id, base)
    parsed = _read_json(video_dir / "analysis_report.json")
    return parsed if isinstance(parsed, dict) else None


def analysis_report_summary(report: dict[str, Any]) -> dict[str, Any]:
    judge = report.get("judge")
    judge_map: dict[str, Any] = judge if isinstance(judge, dict) else {}
    diagnostics = report.get("diagnostics")
    diag_list: list[Any] = diagnostics if isinstance(diagnostics, list) else []
    codes: list[str] = sorted({
        str(item.get("code")) for item in diag_list
        if isinstance(item, dict) and item.get("code")
    })
    counts = report.get("counts")
    counts_map: dict[str, Any] = counts if isinstance(counts, dict) else {}
    return {
        "status": report.get("status"),
        "ok": report.get("ok"),
        "contract_version": report.get("contract_version"),
        "prompt_version": report.get("prompt_version"),
        "prompt_hash": report.get("prompt_hash"),
        "diagnostic_codes": codes,
        "repair_attempts": len(report.get("repair_attempts") or []),
        "counts": counts_map,
        "minimum_widgets": report.get("minimum_widgets"),
        "judge": {
            "status": judge_map.get("status"),
            "score": judge_map.get("score"),
            "edu_meter": judge_map.get("edu_meter"),
        },
        "created_at": report.get("created_at"),
    }


def recent_analysis_reports(
    limit: int = 20, data_dir: Path | str | None = None,
) -> list[dict[str, Any]]:
    base = Path(data_dir) if data_dir is not None else Path("data")
    try:
        entries = list(base.iterdir())
    except OSError:
        return []
    reports: list[tuple[str, dict[str, Any]]] = []
    for entry in entries:
        if not entry.is_dir():
            continue
        report = load_analysis_report(entry.name, base)
        if report is None:
            continue
        summary = analysis_report_summary(report)
        summary["vid"] = entry.name
        reports.append((str(summary.get("created_at") or ""), summary))
    reports.sort(key=lambda item: (item[0], str(item[1].get("vid") or "")), reverse=True)
    if limit <= 0:
        return []
    return [item[1] for item in reports[:limit]]


def _duplicate_diagnostic(
    candidates: list[Candidate], spec: dict[str, Any],
    *, exclude: Candidate | None = None,
) -> Diagnostic | None:
    for position, existing in enumerate(candidates):
        other = existing.spec
        if existing is exclude:
            continue
        if not widget_checks.specs_are_duplicates(other, spec):
            continue
        return make_diagnostic(
            "duplicate_widget",
            f"widget restates {other.get('title') or other.get('widget')!r} "
            f"at {other.get('time')}",
            severity="warning", check="duplicates",
            evidence={
                "duplicate_of": position,
                "duplicate_title": other.get("title"),
                "duplicate_time": other.get("time"),
                "similarity": round(widget_checks.spec_similarity(other, spec), 4),
            })
    return None


def _drop_duplicates(
    candidates: list[Candidate], dropped: list[dict[str, Any]], *, stage: str,
) -> list[Candidate]:
    kept: list[Candidate] = []
    for candidate in candidates:
        spec = candidate.spec
        duplicate = _duplicate_diagnostic(kept, spec)
        if duplicate is not None:
            dropped.append({
                "stage": stage,
                "widget_index": None,
                "widget": spec.get("widget"),
                "time": spec.get("time"),
                "frame": candidate.frame["file"],
                "diagnostics": [_compact_diagnostic(duplicate)],
            })
            continue
        kept.append(candidate)
    return kept


def existing_widgets(
    candidates: list[Candidate], *, exclude: Candidate | None = None,
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for candidate in candidates:
        spec = candidate.spec
        if candidate is exclude:
            continue
        out.append({
            "widget": spec.get("widget"),
            "interaction": widget_checks.notebook_interaction_style(spec),
            "title": spec.get("title"),
            "summary": spec.get("explanation"),
            "time": spec.get("time"),
        })
    return out


def _json_safe_usage(usage: Any) -> dict[str, Any]:
    return dict(usage) if isinstance(usage, dict) else {}


def _rubric_version() -> str:
    try:
        from agent import quality
        return str(quality.RUBRIC_VERSION)
    except Exception:
        return DEFAULT_RUBRIC_VERSION


def _judge_unavailable_result(video_id: str, error: str) -> dict[str, Any]:
    return {
        "vid": video_id,
        "rubric_version": _rubric_version(),
        "status": EvalStatus.JUDGE_UNAVAILABLE,
        "score": None,
        "edu_meter": None,
        "subscores": {"correctness": 0, "interactivity": 0, "usefulness": 0, "coverage": 0},
        "important_moments": [],
        "issues": [f"judge unavailable: {error}"],
        "evidence": {"error": error},
        "warnings": [],
        "judge_calls": 0,
        "usage": {},
        "runtime_ms": 0,
        "created_at": _now(),
    }


def _persist_eval_result(
    video_id: str, base: Path, result: dict[str, Any],
) -> None:
    try:
        from agent import quality, video_page
        if not video_page.is_video_id(video_id):
            return
        existing = quality.load_eval(video_id, base)
        if (existing is None
                or existing.get("status") != result.get("status")
                or existing.get("input_hash") != result.get("input_hash")):
            quality.write_eval(video_id, result, data_dir=base)
        return
    except Exception:
        pass
    try:
        if not VIDEO_ID_RE.match(video_id):
            return
        path = base / video_id / "eval.json"
        if not path.parent.is_dir():
            return
        _write_json_atomic(path, result)
    except Exception:
        pass


def _score_video(
    video_id: str, base: Path, judge: Any | None, *, write_db: bool = True,
) -> tuple[dict[str, Any], str | None]:
    try:
        from agent import quality
        raw_result: object
        if judge is not None:
            raw_result = quality.score_video(
                video_id, data_dir=base, judge=judge, write_db=write_db,
                log_usage=write_db)
        else:
            raw_result = quality.score_video(
                video_id, data_dir=base, write_db=write_db, log_usage=write_db)
    except Exception as error:
        message = _redact_short(error)
        failed = _judge_unavailable_result(video_id, message)
        _persist_eval_result(video_id, base, failed)
        return failed, message
    result_dict = raw_result
    _persist_eval_result(video_id, base, result_dict)
    return result_dict, None


def _judge_needs_repair(result: dict[str, Any], config: PipelineConfig) -> bool:
    if result.get("status") != EvalStatus.OK:
        return False
    score = result.get("score")
    if not contracts.is_finite_number(score) or int(score) < config.target_score:
        return True
    evidence = result.get("evidence")
    if isinstance(evidence, dict) and bool(evidence.get("hard_fail")):
        return True
    subscores = result.get("subscores")
    coverage = subscores.get("coverage") if isinstance(subscores, dict) else None
    moments = result.get("important_moments")
    if isinstance(moments, list) and moments:
        if contracts.is_finite_number(coverage) and int(coverage) < 50:
            return True
        for moment in moments:
            if (isinstance(moment, dict) and not moment.get("covered")
                    and int(moment.get("weight", 1) or 1) >= 3):
                return True
    issues = result.get("issues")
    if isinstance(issues, list):
        for issue in issues:
            text = str(issue).lower()
            if "majority of sampled widgets judged incorrect" in text or "hard fail" in text:
                return True
    return False


def _judge_feedback(
    result: dict[str, Any], config: PipelineConfig,
) -> dict[str, Any]:
    issues = result.get("issues")
    evidence = result.get("evidence")
    evidence_map: dict[str, Any] = evidence if isinstance(evidence, dict) else {}
    judge_map = evidence_map.get("judge")
    judge_data: dict[str, Any] = judge_map if isinstance(judge_map, dict) else {}
    judged = judge_data.get("widgets")
    failing_widgets: list[dict[str, Any]] = []
    if isinstance(judged, list):
        for entry in judged:
            if not isinstance(entry, dict):
                continue
            correctness = entry.get("correctness")
            usefulness = entry.get("usefulness")
            c_issues = entry.get("correctness_issues")
            u_issues = entry.get("usefulness_issues")
            low_correctness = contracts.is_finite_number(correctness) and float(correctness) < 70
            low_usefulness = contracts.is_finite_number(usefulness) and float(usefulness) < 60
            has_issues = bool(c_issues) or bool(u_issues)
            if low_correctness or low_usefulness or has_issues:
                failing_widgets.append({
                    "index": entry.get("index"),
                    "widget": entry.get("widget"),
                    "title": entry.get("title"),
                    "time": entry.get("time"),
                    "correctness": correctness,
                    "usefulness": usefulness,
                    "correctness_issues": list(c_issues) if isinstance(c_issues, list) else [],
                    "usefulness_issues": list(u_issues) if isinstance(u_issues, list) else [],
                })
    moments = result.get("important_moments")
    missed_moments: list[dict[str, Any]] = []
    if isinstance(moments, list):
        for moment in moments:
            if not isinstance(moment, dict) or moment.get("covered"):
                continue
            missed_moments.append({
                "start": moment.get("start"),
                "end": moment.get("end"),
                "label": moment.get("label"),
                "reason": moment.get("reason"),
                "weight": moment.get("weight"),
            })
    return {
        "score": result.get("score"),
        "target_score": config.target_score,
        "status": result.get("status"),
        "issues": [str(item) for item in issues] if isinstance(issues, list) else [],
        "failing_widgets": failing_widgets[:config.judge_max_widget_repairs],
        "missed_moments": missed_moments[:6],
    }


def _nearest_frame(context: VideoContext, target: float) -> Frame | None:
    if not context.frames:
        return None
    return min(
        context.frames,
        key=lambda frame: abs(frame["time"] - target))


def _apply_judge_repair(
    candidates: list[Candidate], feedback: dict[str, Any],
    context: VideoContext, backend: Any, system: str, max_px: int | None,
    config: PipelineConfig, round_number: int, next_index: int,
    repair_attempts: list[dict[str, Any]],
) -> tuple[bool, int]:
    changed = False
    failing = feedback.get("failing_widgets")
    failing_list: list[dict[str, Any]] = failing if isinstance(failing, list) else []
    for item in failing_list[:config.judge_max_widget_repairs]:
        index_raw = item.get("index")
        if not isinstance(index_raw, int) or not (0 <= index_raw < len(candidates)):
            continue
        candidate = candidates[index_raw]
        frame_path = _frame_path(context, candidate.frame["file"])
        repair_context = _repair_context(
            candidate, [], feedback,
            existing=existing_widgets(candidates, exclude=candidate))
        try:
            raw = _ask_frame(
                backend, frame_path, repair_context, max_px, _judge_repair_system(system))
        except Exception as error:
            repair_attempts.append({
                "stage": "judge", "round": round_number, "widget_index": index_raw,
                "accepted": False, "error": _redact_short(error),
            })
            continue
        new_spec = analyze.extract_json(raw)
        if not isinstance(new_spec, dict) or _is_no_concept(new_spec):
            repair_attempts.append({
                "stage": "judge", "round": round_number, "widget_index": index_raw,
                "accepted": False, "error": "judge repair response was not a usable spec",
            })
            continue
        trial = Candidate(
            frame=candidate.frame, context=candidate.context, spec=new_spec,
            source="judge_repair", difficulty=candidate.difficulty)
        trial_diags = _verify_candidate(trial, index_raw, context)
        duplicate = _duplicate_diagnostic(candidates, trial.spec, exclude=candidate)
        accepted = not contracts.has_errors(trial_diags) and duplicate is None
        repair_attempts.append({
            "stage": "judge", "round": round_number, "widget_index": index_raw,
            "accepted": accepted, "codes": diagnostic_codes(trial_diags[:8]),
            "duplicate": duplicate is not None,
        })
        if accepted:
            candidate.spec = trial.spec
            candidate.repaired = True
            changed = True
    missed = feedback.get("missed_moments")
    missed_list: list[dict[str, Any]] = missed if isinstance(missed, list) else []
    for moment in missed_list:
        start = moment.get("start")
        if not contracts.is_finite_number(start):
            continue
        center = float(start)
        end = moment.get("end")
        if contracts.is_finite_number(end):
            center = (center + float(end)) / 2.0
        frame = _nearest_frame(context, center)
        if frame is None or frame["time"] < widget_checks.MIN_WIDGET_TIME_S:
            continue
        moment_context = analyze.transcript_window(context.cues, center)
        moment_payload = {
            "missed_moment": moment,
            "judge_feedback": feedback,
            "existing_widgets": existing_widgets(candidates),
            "request": "Add or replace a widget covering this missed teachable moment.",
        }
        moment_difficulty = _difficulty_note(context, center)
        repair_context = (
            (moment_difficulty + "\n\n" if moment_difficulty else "")
            + f'Teacher is saying: "{moment_context}"\n\n'
            "Structured feedback: " + json.dumps(moment_payload, ensure_ascii=False, default=str)
            + "\n\n" + _WIDGET_RULES
            + "\n\nReturn one complete concept spec JSON for this missed teachable moment."
        )
        try:
            raw = _ask_frame(
                backend, _frame_path(context, frame["file"]), repair_context,
                max_px, _judge_repair_system(system))
        except Exception as error:
            repair_attempts.append({
                "stage": "judge_moment", "round": round_number,
                "widget_index": next_index, "accepted": False,
                "error": _redact_short(error),
            })
            continue
        new_spec = analyze.extract_json(raw)
        if not isinstance(new_spec, dict) or _is_no_concept(new_spec):
            repair_attempts.append({
                "stage": "judge_moment", "round": round_number,
                "widget_index": next_index, "accepted": False,
                "error": "missed-moment repair was not a usable spec",
            })
            next_index += 1
            continue
        trial = Candidate(
            frame=frame, context=moment_context, spec=new_spec, source="judge_moment",
            difficulty=moment_difficulty)
        trial_diags = _verify_candidate(trial, next_index, context)
        duplicate = _duplicate_diagnostic(candidates, trial.spec)
        accepted = not contracts.has_errors(trial_diags) and duplicate is None
        repair_attempts.append({
            "stage": "judge_moment", "round": round_number,
            "widget_index": next_index, "accepted": accepted,
            "codes": diagnostic_codes(trial_diags[:8]),
            "duplicate": duplicate is not None,
        })
        if accepted:
            candidates.append(trial)
            changed = True
        next_index += 1
    return changed, next_index


def finalize_analysis(
    video_id: str, *,
    data_dir: Path | str,
    candidates: Sequence[Candidate | RejectedCandidate],
    backend: Any,
    config: PipelineConfig,
    context: VideoContext,
    system: str,
    out_path: Path | None = None,
    judge: Any | None = None,
    prompt_version: str | None = None,
    extra_report: dict[str, Any] | None = None,
) -> dict[str, Any]:
    base = Path(data_dir)
    _root, video_dir = _paths(video_id, base)
    if not context.frame_bytes_available and context.frames:
        context.frame_bytes_available = [frame["file"] for frame in context.frames]
    output_path = out_path if out_path is not None else video_dir / config.out_name
    started = time.perf_counter()
    report: dict[str, Any] = {
        "video_id": video_id,
        "contract_version": SCHEMA_VERSION,
        "prompt_version": prompt_version or analyze.PROMPT_VERSION,
        "prompt_hash": analyze.prompt_hash(system),
        "created_at": _now(),
        "input_readiness": context.readiness,
        "duration": context.duration,
        "subject": context.metadata.subject,
        "target_language": context.metadata.target_language,
        "lesson_type": context.metadata.lesson_type,
        "transcript_cues": len(context.cues),
        "frames": len(context.frames),
        "repair_attempts": [],
        "judge_attempts": [],
        "dropped": [],
        "diagnostics": [],
        "summary": {},
    }
    if extra_report is not None:
        report.update(extra_report)
    repair_attempts = cast(list[dict[str, Any]], report["repair_attempts"])
    dropped = cast(list[dict[str, Any]], report["dropped"])
    report_diagnostics = cast(list[dict[str, Any]], report["diagnostics"])
    initial_count = len(candidates)
    kept: list[Candidate] = []
    all_items: list[Candidate | RejectedCandidate] = list(candidates)
    initial_candidates = [item for item in all_items if isinstance(item, Candidate)]
    for index, item in enumerate(all_items):
        diagnostics = _initial_diagnostics(item, index, context)
        candidate: Candidate | RejectedCandidate = item
        if contracts.has_errors(diagnostics):
            exclude = item if isinstance(item, Candidate) else None
            candidate, diagnostics, attempts = _repair_candidate(
                candidate, index, diagnostics, context, backend, system, config.max_px,
                config.repair_rounds,
                existing=existing_widgets(initial_candidates, exclude=exclude))
            repair_attempts.extend(attempts)
        if isinstance(candidate, Candidate) and not contracts.has_errors(diagnostics):
            kept.append(candidate)
        else:
            spec_map = candidate.spec if isinstance(candidate, Candidate) else None
            dropped.append({
                "widget_index": index,
                "widget": spec_map.get("widget") if spec_map is not None else None,
                "time": candidate.frame["time"],
                "frame": candidate.frame["file"],
                "diagnostics": _compact_diagnostics(diagnostics[:12]),
            })
        report_diagnostics.extend(_compact_diagnostics(diagnostics))
    kept.sort(key=lambda item: (
        float(item.spec.get("time", 0))
        if contracts.is_finite_number(item.spec.get("time")) else 0.0))
    merged = _drop_duplicates(kept, dropped, stage="merge")
    expanded_count = 0
    next_index = initial_count
    if len(merged) < config.min_widgets and context.frames:
        needed = config.min_widgets - len(merged)
        used_frames = {item.frame["file"] for item in merged}
        used_frames.update(item.frame["file"] for item in all_items)
        unused = [frame for frame in context.frames
                  if frame["file"] not in used_frames
                  and frame["time"] >= widget_checks.MIN_WIDGET_TIME_S]
        max_attempts = min(len(unused), max(needed * 3, needed))
        if max_attempts > 0 and len(unused) > max_attempts:
            last_unused = len(unused) - 1
            if max_attempts == 1:
                unused = [unused[0]]
            else:
                unused = [unused[k * last_unused // (max_attempts - 1)]
                          for k in range(max_attempts)]
        for frame in unused:
            if len(merged) >= config.min_widgets:
                break
            frame_time = float(frame["time"])
            frame_context = analyze.transcript_window(context.cues, frame_time)
            frame_difficulty = _difficulty_note(context, frame_time)
            expansion_context = (
                (frame_difficulty + "\n\n" if frame_difficulty else "")
                + f'Teacher is saying: "{frame_context}"\n\n'
                "EXPANSION REQUEST: The lecture needs another distinct, high-value interactive "
                "widget for a claim the teacher has already finished explaining by this "
                "moment.\n\n" + _WIDGET_RULES
                + "\n\nExisting widgets: "
                + json.dumps(existing_widgets(merged), ensure_ascii=False, default=str)
                + "\n\nIdentify the key teachable moment in this frame and transcript window "
                "and emit one concept spec JSON.")
            try:
                raw = _ask_frame(
                    backend, _frame_path(context, frame["file"]), expansion_context,
                    config.max_px,
                    analyze.compose_system(config.genre) if config.genre != analyze.Genre.AUTO
                    else system)
            except Exception as error:
                repair_attempts.append({
                    "stage": "expansion", "widget_index": next_index,
                    "frame": frame["file"], "accepted": False,
                    "error": _redact_short(error),
                })
                next_index += 1
                continue
            new_spec = analyze.extract_json(raw)
            if not isinstance(new_spec, dict) or _is_no_concept(new_spec):
                repair_attempts.append({
                    "stage": "expansion", "widget_index": next_index,
                    "frame": frame["file"], "accepted": False,
                    "codes": ["no_concept"],
                })
                next_index += 1
                continue
            candidate = Candidate(
                frame=frame, context=frame_context, spec=new_spec, source="expansion",
                difficulty=frame_difficulty)
            diagnostics = _verify_candidate(candidate, next_index, context)
            if contracts.has_errors(diagnostics):
                repaired, diagnostics, attempts = _repair_candidate(
                    candidate, next_index, diagnostics, context, backend, system,
                    config.max_px, config.repair_rounds, existing=existing_widgets(merged))
                repair_attempts.extend(attempts)
                if isinstance(repaired, Candidate):
                    candidate = repaired
            duplicate = _duplicate_diagnostic(merged, candidate.spec)
            accepted = not contracts.has_errors(diagnostics) and duplicate is None
            repair_attempts.append({
                "stage": "expansion", "widget_index": next_index,
                "frame": frame["file"], "accepted": accepted,
                "codes": diagnostic_codes(diagnostics[:8]),
                "duplicate": duplicate is not None,
            })
            if accepted:
                merged.append(candidate)
                expanded_count += 1
            report_diagnostics.extend(_compact_diagnostics(diagnostics[:8]))
            next_index += 1
        merged.sort(key=lambda item: (
            float(item.spec.get("time", 0))
            if contracts.is_finite_number(item.spec.get("time")) else 0.0))

    def current_specs() -> list[dict[str, Any]]:
        return [_final_spec_dict(item.spec) for item in merged]

    specs = current_specs()
    _write_concepts(output_path, specs)
    judge_attempts: list[dict[str, Any]] = []
    final_result: dict[str, Any] | None = None
    judge_rounds = config.judge_repair_rounds if config.score else 0
    if config.score:
        round_number = 0
        while True:
            round_number += 1
            result, error = _score_video(
                video_id, base, judge, write_db=config.write_db)
            final_result = result
            attempt = {
                "round": round_number,
                "status": result.get("status"),
                "score": result.get("score"),
                "edu_meter": result.get("edu_meter"),
                "hard_fail": bool(
                    isinstance(result.get("evidence"), dict)
                    and result["evidence"].get("hard_fail")),
                "judge_calls": result.get("judge_calls", 0),
                "usage": _json_safe_usage(result.get("usage")),
                "issues": [str(item) for item in result.get("issues", [])
                           if isinstance(item, str)][:10]
                if isinstance(result.get("issues"), list) else [],
            }
            if error is not None:
                attempt["error"] = _redact_short(error)
                print(f"[analyze] EDU-METER scoring skipped: {error}")
            elif result.get("status") == EvalStatus.OK:
                print(f"[analyze] EDU-METER {video_id}: {result.get('status')} "
                      f"{result.get('edu_meter') or '-'} {result.get('score')}")
            else:
                print(f"[analyze] EDU-METER {video_id}: {result.get('status')} "
                      f"{result.get('edu_meter') or '-'} {result.get('score')}")
            judge_attempts.append(attempt)
            if result.get("status") != EvalStatus.OK:
                break
            if round_number > judge_rounds:
                break
            if not _judge_needs_repair(result, config):
                break
            feedback = _judge_feedback(result, config)
            if (not feedback["failing_widgets"] and not feedback["missed_moments"]
                    and merged):
                feedback["failing_widgets"] = [
                    {
                        "index": index,
                        "widget": item.spec.get("widget"),
                        "title": item.spec.get("title"),
                        "time": item.frame["time"],
                        "correctness_issues": list(feedback["issues"][:3]),
                        "usefulness_issues": [],
                    }
                    for index, item in enumerate(merged[:config.judge_max_widget_repairs])
                ]
            changed, next_index = _apply_judge_repair(
                merged, feedback, context, backend, system, config.max_px,
                config, round_number, next_index, repair_attempts)
            attempt["repair_changed"] = changed
            if not changed:
                break
            merged.sort(key=lambda item: (
                float(item.spec.get("time", 0))
                if contracts.is_finite_number(item.spec.get("time")) else 0.0))
            specs = current_specs()
            _write_concepts(output_path, specs)
        merged = _drop_duplicates(merged, dropped, stage="final")
        specs = current_specs()
        _write_concepts(output_path, specs)

    minimum_met = len(specs) >= config.min_widgets
    judge_status = (
        str(final_result.get("status")) if isinstance(final_result, dict)
        else (EvalStatus.SKIPPED if not config.score else EvalStatus.ERROR))
    judge_ok = (not config.score) or judge_status == EvalStatus.OK
    if not config.score:
        final_status: EvalStatus | str = (
            EvalStatus.OK if minimum_met else EvalStatus.BELOW_MINIMUM)
        ok = minimum_met
    elif not minimum_met:
        final_status = EvalStatus.BELOW_MINIMUM
        ok = False
    elif not judge_ok:
        final_status = judge_status if judge_status else EvalStatus.JUDGE_UNAVAILABLE
        ok = False
    else:
        final_status = EvalStatus.OK
        ok = True
    judge_summary: dict[str, Any] = {
        "status": judge_status,
        "score": final_result.get("score") if isinstance(final_result, dict) else None,
        "edu_meter": final_result.get("edu_meter") if isinstance(final_result, dict) else None,
        "subscores": final_result.get("subscores") if isinstance(final_result, dict) else {},
        "issues": (
            [str(item) for item in final_result.get("issues", [])][:15]
            if isinstance(final_result, dict) and isinstance(final_result.get("issues"), list)
            else []),
        "judge_calls": final_result.get("judge_calls", 0) if isinstance(final_result, dict) else 0,
        "usage": _json_safe_usage(final_result.get("usage")) if isinstance(final_result, dict) else {},
        "important_moments": (
            final_result.get("important_moments", [])
            if isinstance(final_result, dict)
            and isinstance(final_result.get("important_moments"), list) else []),
        "attempts": judge_attempts,
    }
    counts = {
        "generated": initial_count,
        "repaired": sum(1 for item in merged if item.repaired),
        "dropped": len(dropped),
        "final": len(specs),
        "expanded": expanded_count,
    }
    report.update({
        "status": final_status,
        "ok": ok,
        "final_status": final_status,
        "final_score": judge_summary["score"],
        "counts": counts,
        "minimum_widgets": {
            "required": config.min_widgets,
            "found": len(specs),
            "met": minimum_met,
        },
        "judge": judge_summary,
        "judge_attempts": judge_attempts,
        "repair_attempts": repair_attempts,
        "dropped": dropped,
        "diagnostics": report_diagnostics,
        "runtime_ms": int((time.perf_counter() - started) * 1000),
    })
    overview: dict[str, Any] = {}
    try:
        final_map = final_result if isinstance(final_result, dict) else {}
        write_catalog = bool(os.environ.get("KEDU_APP_DB_URL") or os.environ.get("SUPABASE_DB_URL")) and os.environ.get(
            "KEDU_ANALYSIS_SKIP_CATALOG", "0") != "1"
        meta = context.metadata
        result = catalog_meta.apply_catalog_metadata(
            video_id, base, cues=context.cues, specs=specs,
            moments=final_map.get("important_moments") or [],
            title=meta.title, channel=meta.channel,
            genre=str(extra_report.get("genre") or "") if isinstance(extra_report, dict) else "",
            backend=backend, write_db=write_catalog, resolve_remote=write_catalog)
        overview_raw: Any = result.get("overview")
        overview = cast(dict[str, Any], overview_raw) if isinstance(overview_raw, dict) else {}
        report["overview"] = overview
    except Exception as error:
        report["overview_error"] = _redact_short(error)
    report_path: Path | None = None
    if config.write_report:
        try:
            report_path = write_analysis_report(video_id, base, report)
        except Exception as error:
            report["summary"]["report_write_error"] = _redact_short(error)
    return {
        "ok": ok,
        "status": final_status,
        "video_id": video_id,
        "specs": specs,
        "out_path": str(output_path),
        "report_path": str(report_path) if report_path is not None else None,
        "report": report,
        "eval": final_result,
        "diagnostics": report_diagnostics,
        "repair_attempts": repair_attempts,
        "judge_attempts": judge_attempts,
        "counts": counts,
        "minimum_widgets": report["minimum_widgets"],
        "overview": overview,
    }


def _generate_candidates(
    context: VideoContext, backend: Any, system: str, config: PipelineConfig,
    frames: list[Frame] | None = None,
) -> list[Candidate | RejectedCandidate]:
    all_frames = frames if frames is not None else context.frames
    selected = all_frames[config.start:]
    if config.limit and len(selected) > config.limit:
        if config.start == 0 and config.limit > 1:
            last = len(selected) - 1
            selected = [selected[k * last // (config.limit - 1)] for k in range(config.limit)]
        else:
            selected = selected[:config.limit]
    elif config.limit and config.start > 0:
        selected = selected[:config.limit]
    candidates: list[Candidate | RejectedCandidate] = []
    for frame in selected:
        frame_time = frame["time"]
        if frame_time < widget_checks.MIN_WIDGET_TIME_S:
            continue
        frame_context = analyze.transcript_window(context.cues, frame_time)
        frame_difficulty = _difficulty_note(context, frame_time)
        prompt_context = (
            (frame_difficulty + "\n\n" if frame_difficulty else "")
            + f'Teacher is saying: "{frame_context}"\n\n'
            "Emit the concept spec JSON for this moment.")
        try:
            raw = _ask_frame(
                backend, _frame_path(context, frame["file"]), prompt_context,
                config.max_px, system)
        except Exception:
            continue
        parsed = analyze.extract_json(raw)
        if parsed is None:
            if raw.strip():
                candidates.append(RejectedCandidate(
                    frame=frame, context=frame_context,
                    raw_error="model response was not valid JSON",
                    difficulty=frame_difficulty))
            continue
        if _is_no_concept(parsed):
            continue
        candidates.append(Candidate(
            frame=frame, context=frame_context, spec=dict(parsed), source="generated",
            difficulty=frame_difficulty))
    return candidates


def invalid_inputs_result(
    video_id: str, base: Path, readiness: dict[str, Any], config: PipelineConfig, *,
    system: str | None = None,
) -> dict[str, Any]:
    report: dict[str, Any] = {
        "video_id": video_id,
        "contract_version": SCHEMA_VERSION,
        "prompt_version": analyze.PROMPT_VERSION,
        "prompt_hash": analyze.prompt_hash(system or analyze.SYSTEM),
        "created_at": _now(),
        "status": EvalStatus.INPUTS_INVALID,
        "ok": False,
        "input_readiness": readiness,
        "diagnostics": readiness.get("diagnostics", []),
        "repair_attempts": [],
        "judge_attempts": [],
        "dropped": [],
        "counts": {"generated": 0, "repaired": 0, "dropped": 0, "final": 0, "expanded": 0},
        "minimum_widgets": {
            "required": config.min_widgets, "found": 0, "met": config.min_widgets <= 0,
        },
        "judge": {"status": "not_run", "score": None, "edu_meter": None,
                  "subscores": {}, "issues": [], "usage": {}},
    }
    report_path: Path | None = None
    if config.write_report:
        try:
            report_path = write_analysis_report(video_id, base, report)
        except Exception:
            report_path = None
    return {
        "ok": False,
        "status": EvalStatus.INPUTS_INVALID,
        "video_id": video_id,
        "specs": [],
        "out_path": str(base / video_id / config.out_name),
        "report_path": str(report_path) if report_path is not None else None,
        "report": report,
        "eval": None,
        "diagnostics": readiness.get("diagnostics", []),
        "repair_attempts": [],
        "judge_attempts": [],
        "counts": report["counts"],
        "minimum_widgets": report["minimum_widgets"],
    }


def run_analysis_pipeline(
    video_id: str,
    data_dir: Path | str = "data",
    backend: Any | None = None,
    *,
    backend_name: str = "mlx",
    judge: Any | None = None,
    config: PipelineConfig | None = None,
    genre: analyze.Genre | str | None = None,
    system: str | None = None,
    prompt_system: str | None = None,
) -> dict[str, Any]:
    base = Path(data_dir)
    if config is None:
        config = config_from_env(
            video_id, base, backend_name=backend_name,
            genre=genre if genre is not None else analyze.Genre.AUTO)
    elif genre is not None and config.genre != genre:
        config = replace(config, genre=genre)
    if resolve_analysis_mode(config) == AnalysisMode.STAGED:
        from agent import staged_pipeline
        return staged_pipeline.run_staged_pipeline(
            video_id, data_dir=base, pipeline_config=config,
            judge=judge, genre=genre)
    ready_context, readiness = prepare_analysis_inputs(
        video_id, base, skip_readiness=config.skip_readiness)
    if ready_context is None:
        return invalid_inputs_result(video_id, base, readiness, config, system=system)
    context = ready_context
    chosen_genre = config.genre
    if chosen_genre == analyze.Genre.AUTO:
        chosen_genre = analyze.detect_genre(context.cues)
    base_system = system or prompt_system or analyze.compose_system(chosen_genre)
    if backend is None:
        backend = analyze.make_backend(config.backend_name)
    candidates = _generate_candidates(context, backend, base_system, config)
    return finalize_analysis(
        video_id, data_dir=base, candidates=candidates, backend=backend, config=config,
        context=context, system=base_system, judge=judge,
        extra_report={"genre": chosen_genre})


analyze_video = run_analysis_pipeline


def read_manifest_ids(path: Path | str) -> list[str]:
    manifest = Path(path)
    text = manifest.read_text()
    try:
        parsed: Any = json.loads(text)
    except ValueError:
        ids: list[str] = []
        for line in text.splitlines():
            stripped = line.strip()
            if stripped and not stripped.startswith("#") and stripped not in ids:
                ids.append(stripped)
        return ids
    out: list[str] = []

    def add(value: Any) -> None:
        if isinstance(value, str) and value.strip() and value.strip() not in out:
            out.append(value.strip())
        elif isinstance(value, dict):
            for key in ("video_id", "vid", "id"):
                candidate = value.get(key)
                if isinstance(candidate, str):
                    add(candidate)
                    return

    if isinstance(parsed, list):
        for item in parsed:
            add(item)
    elif isinstance(parsed, dict):
        container: Any = None
        for key in ("videos", "ids", "video_ids"):
            if isinstance(parsed.get(key), list):
                container = parsed.get(key)
                break
        if isinstance(container, list):
            for item in container:
                add(item)
        else:
            for key in parsed:
                add(key)
    return out


def run_batch(
    video_ids: list[str] | str | Path | None = None, *,
    manifest: str | Path | None = None,
    data_dir: Path | str = "data",
    backend_name: str = "mlx",
    backend: Any | None = None,
    backend_factory: Callable[[str], Any] | None = None,
    judge: Any | None = None,
    genre: analyze.Genre | str = analyze.Genre.AUTO,
    config_overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    base = Path(data_dir)
    ids: list[str]
    if manifest is not None:
        ids = read_manifest_ids(manifest)
    elif isinstance(video_ids, (str, Path)):
        ids = read_manifest_ids(video_ids)
    elif video_ids is None:
        ids = []
    else:
        ids = list(video_ids)
    results: list[dict[str, Any]] = []
    shared_backend = backend
    sweep_backend: Any | None = None
    for video_id in ids:
        config = config_from_env(video_id, base, backend_name=backend_name, genre=genre)
        if config_overrides is not None:
            config = replace(config, **config_overrides)
        video_backend = shared_backend
        if video_backend is None and backend_factory is not None:
            video_backend = backend_factory(video_id)
        if video_backend is None and resolve_analysis_mode(config) == AnalysisMode.ONE_SHOT:
            # staged routing never touches this backend, so building it up front trips the cost guard
            if sweep_backend is None:
                sweep_backend = analyze.make_backend(config.backend_name)
            video_backend = sweep_backend
        try:
            result = run_analysis_pipeline(
                video_id, data_dir=base, backend=video_backend,
                backend_name=backend_name, judge=judge, config=config)
        except Exception as error:
            result = {
                "ok": False,
                "status": EvalStatus.ERROR,
                "video_id": video_id,
                "specs": [],
                "error": _redact_short(error, 300),
            }
        results.append(result)
    statuses: dict[str, int] = {}
    for result in results:
        status = str(result.get("status") or EvalStatus.ERROR)
        statuses[status] = statuses.get(status, 0) + 1
    ok_count = sum(1 for result in results if result.get("ok"))
    return {
        "ok": bool(results) and ok_count == len(results),
        "results": results,
        "summary": {
            "total": len(results),
            "ok": ok_count,
            "failed": len(results) - ok_count,
            "statuses": dict(sorted(statuses.items())),
        },
    }


run_batch_analysis = run_batch
run_manifest = run_batch


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m agent.analysis_pipeline",
        description="Run the M3 analysis pipeline with deterministic repair and EDU-METER judge")
    parser.add_argument("--video", action="extend", nargs="+", default=[],
                        help="video id (repeatable)")
    parser.add_argument("--manifest", default="",
                        help="JSON or newline manifest of video ids")
    parser.add_argument("--data", default="data")
    parser.add_argument("--backend", default="vllm",
                        choices=["mlx", "lmstudio", "vllm", "gemini", "openai", "openrouter"])
    parser.add_argument("--genre", default=analyze.Genre.AUTO.value)
    parser.add_argument("--max-px", type=int, default=0)
    parser.add_argument("--start", type=int, default=0)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--out-name", default="concepts.json")
    parser.add_argument("--repair-rounds", type=int, default=None)
    parser.add_argument("--judge-repair-rounds", type=int, default=None)
    parser.add_argument("--min-widgets", type=int, default=None)
    parser.add_argument("--target-score", type=int, default=None)
    parser.add_argument("--no-judge", action="store_true")
    parser.add_argument("--skip-readiness", action="store_true")
    parser.add_argument("--mode", choices=[mode.value for mode in AnalysisMode], default=None)
    args = parser.parse_args(argv)
    video_ids = [item for item in args.video if item.strip()]
    if args.manifest:
        for item in read_manifest_ids(args.manifest):
            if item not in video_ids:
                video_ids.append(item)
    if not video_ids:
        parser.error("give --video <id> or --manifest <path>")
    overrides: dict[str, Any] = {
        "max_px": args.max_px or None,
        "start": args.start,
        "limit": args.limit,
        "out_name": args.out_name,
        "score": not args.no_judge,
        "skip_readiness": bool(args.skip_readiness),
    }
    if args.repair_rounds is not None:
        overrides["repair_rounds"] = max(0, args.repair_rounds)
    if args.judge_repair_rounds is not None:
        overrides["judge_repair_rounds"] = max(0, args.judge_repair_rounds)
    if args.min_widgets is not None:
        overrides["min_widgets"] = max(0, args.min_widgets)
    if args.target_score is not None:
        overrides["target_score"] = max(0, args.target_score)
    if args.mode is not None:
        overrides["mode"] = args.mode
    if len(video_ids) == 1:
        config = config_from_env(
            video_ids[0], args.data, backend_name=args.backend, genre=args.genre)
        config = replace(config, **overrides)
        result = run_analysis_pipeline(
            video_ids[0], data_dir=args.data, backend_name=args.backend, config=config)
        print(json.dumps(result, indent=2, default=str))
        return 0 if result.get("ok") else 1
    batch = run_batch(
        video_ids, data_dir=args.data, backend_name=args.backend, genre=args.genre,
        config_overrides=overrides)
    print(json.dumps(batch, indent=2, default=str))
    return 0 if batch.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
