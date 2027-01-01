"""EDU-METER: durable per-video quality scoring for 8kEdu lectures."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol, cast

import psycopg2.extras
from openai import OpenAI

import analyze
import transcripts
from agent import db, paired, storage, video_page, widget_checks
from agent.contracts import EvalStatus, WidgetKind
from agent.redact import redact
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
    normalize_chapters,
    normalize_cues,
    normalize_frames,
)

RUBRIC_VERSION = "edu-meter-v5"
JUDGE_PROMPT_VERSION = "edu-meter-judge-v5"
KEY_MOMENT_PROMPT_VERSION = "edu-meter-keymoments-v1"
WEIGHTS = {"correctness": 40, "interactivity": 20, "usefulness": 25, "coverage": 15}
COVERAGE_TOLERANCE_S = 45.0
DEFAULT_SAMPLE_LIMIT = 12
DEFAULT_JUDGE_MODEL = "deepseek-v4.1-flash"
DEFAULT_FALLBACK_MODELS = ("glm-5.3-flash",)
DEFAULT_JUDGE_BASE_URL = "https://opencode.ai/inference/go/openai/v1"
DEFAULT_JUDGE_TIMEOUT_S = 90.0
JUDGE_SESSION = "8kedu-edu-meter"
_FRAME_FETCH_LOCK = threading.Lock()
MAX_MOMENT_FRAMES = 16
TRANSCRIPT_WINDOW_RADIUS_S = 45.0
TRANSCRIPT_WINDOW_CHARS = 1500
MOMENT_TRANSCRIPT_CHARS = 20000
DURATION_SLACK_S = 5.0

METER_BANDS: tuple[tuple[int, str], ...] = (
    (80, "8K"),
    (70, "7K"),
    (60, "6K"),
    (50, "5K"),
    (40, "4K"),
    (30, "3K"),
    (20, "2K"),
    (0, "1K"),
)
METER_ORDER = ("8K", "7K", "6K", "5K", "4K", "3K", "2K", "1K")

PREMATURE_PENALTY = {"correctness": 8, "usefulness": 5}
PREMATURE_CAP = {"correctness": 24, "usefulness": 15}
DUPLICATE_PENALTY = {"correctness": 8, "usefulness": 8}
DUPLICATE_CAP = {"correctness": 16, "usefulness": 16}
DEAD_CONTROL_PENALTY = {"correctness": 10}
DEAD_CONTROL_CAP = {"correctness": 20}
UNTITLED_CELLS_PENALTY = {"usefulness": 4}
UNTITLED_CELLS_CAP = {"usefulness": 12}
DEAD_CONTROL_CODES = ("unbound_control", "non_functional", "stub_or_placeholder")
INERT_CELL_CODES = ("noninteractive_cell", "cell_without_output")
INERT_CELL_PENALTY = {"correctness": 3, "usefulness": 5}
INERT_CELL_CAP = {"correctness": 9, "usefulness": 15}
AUDIENCE_PENALTY = {"correctness": 5, "usefulness": 4}
AUDIENCE_CAP = {"correctness": 15, "usefulness": 12}
CONTROL_MONOTONY_PENALTY = {"correctness": 2, "usefulness": 3}
CONTROL_MONOTONY_CAP = {"correctness": 6, "usefulness": 9}
PRESENTATION_CODES = ("meta_explanation", "misattributed_explanation", "missing_dark_mode")
PRESENTATION_PENALTY = {"correctness": 4, "usefulness": 3}
PRESENTATION_CAP = {"correctness": 12, "usefulness": 9}

INTERACTIVITY_SCORES: dict[str, int] = {
    WidgetKind.NOTEBOOK: 75,
    WidgetKind.ATTENTION: 100,
    WidgetKind.SOFTMAX: 100,
    WidgetKind.MATRIX_MUL: 75,
    WidgetKind.FUNCTION_PLOT: 25,
    WidgetKind.SPREADSHEET: 50,
    WidgetKind.FLASHCARD: 50,
    WidgetKind.CONJUGATION: 25,
    "summary": 0,
    "answer": 0,
    "text": 0,
    "static": 0,
}
INTERACTIVITY_TABLE = INTERACTIVITY_SCORES

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
EVALS_DIR = DATA_DIR / "evals"
RUNS_DIR = EVALS_DIR / "runs"
CACHE_DIR = EVALS_DIR / "cache"
DEV_SET_PATH = EVALS_DIR / "dev-set.json"

WIDGET_JUDGE_SYSTEM = (
    "You are an exacting reviewer of an interactive educational widget built from a lecture "
    "moment. Score correctness (0-100): is the widget mathematically and technically correct, "
    "faithful to the lecture frame and transcript, and will it run as specified? Penalize a "
    "widget placed before or while the transcript is still explaining its supporting claim: a "
    "widget is never valid at 0s or during the opening setup, it has to arrive after the learner "
    "has heard the idea. Penalize difficulty mismatch and unintroduced terminology: the widget "
    "must match the difficulty of the transcript section (an intro section gets a simple, "
    "concrete widget, not an advanced formalism) and must not use jargon, symbols, or slider "
    "names the video did not introduce and the widget does not define in plain language (for "
    "example an unexplained sigma_x control, 'Gaussian packet', or 'quantum floor'). Controls "
    "must be understandable relative to the lecture's own concepts. Score usefulness (0-100): "
    "would a learner understand the concept better by manipulating it than by reading the slide? "
    "Penalize widgets that duplicate or restate an earlier widget without adding a new idea, "
    "sliders and other controls that do not materially change the printed, plotted, or rendered "
    "output, and untitled or unclear multi-cell notebooks, where every cell needs a clear title "
    "saying what it adds. Prefer one focused notebook cell; penalize static recap or print-only "
    "second cells whose output never changes with a control. Reward faithful interactive "
    "recreations of the diagram or visual in the video frame when interaction adds insight. "
    "Reward creative, natural interaction that makes the idea explorable (custom visual "
    "manipulation, animation, direct manipulation, interactive HTML/JS, etc.). Penalize control "
    "monotony: repeated generic slider-only notebooks or repeated drag-bar layouts when the "
    "lecture could support richer or more varied interaction, and unnecessary controls added "
    "just to look interactive. Penalize explanations that advertise or justify the widget "
    "instead of explaining the concept ('this interactive lets the learner...', 'no static "
    "slide can show'), explanations that misattribute an argument/claim to the teacher when the "
    "video is reporting others' work, HTML/widgets that ignore dark_mode and leave unreadable "
    "text in either theme, controls whose output contradicts a numeric bound or claim stated in "
    "the video, and controls that make only cosmetic or always-true changes. Be "
    "strict: filler, trivial, or broken widgets score low. Reply with JSON only: "
    '{"correctness": <0-100>, "usefulness": <0-100>, '
    '"correctness_issues": [<short strings>], "usefulness_issues": [<short strings>]}.'
)

KEY_MOMENT_JUDGE_SYSTEM = (
    "You identify the genuinely important, teachable moments in a lecture that deserve an "
    "interactive widget. Ignore filler: intros, small talk, sponsors, repetition, admin, and "
    "non-visual chatter. Weight importance 1 (minor), 2 (useful), or 3 (core concept). Reply "
    'with JSON only: {"important_moments": [{"start": <seconds>, "end": <seconds>, '
    '"label": <short label>, "reason": <short reason>, "weight": 1|2|3}]}.'
)


@dataclass
class Artifacts:
    video_id: str
    specs: list[dict[str, Any]] = field(default_factory=list)
    frames: list[Frame] = field(default_factory=list)
    frame_bytes: dict[str, bytes] = field(default_factory=dict)
    transcript: list[Cue] = field(default_factory=list)
    chapters: list[Chapter] = field(default_factory=list)
    duration: float | None = None
    title: str = ""
    warnings: list[str] = field(default_factory=list)
    concepts_source: str = ""
    frames_source: str = ""
    transcript_source: str = ""
    chapters_source: str = ""

    @property
    def vid(self) -> str:
        return self.video_id


@dataclass(frozen=True)
class WidgetVerdict:
    correctness: int
    usefulness: int
    correctness_issues: list[str] = field(default_factory=list)
    usefulness_issues: list[str] = field(default_factory=list)
    model: str = ""
    cached: bool = False
    usage: dict[str, Any] = field(default_factory=dict)
    calls: int = 1


@dataclass(frozen=True)
class Moment:
    start: float
    end: float
    label: str = ""
    reason: str = ""
    weight: int = 1


@dataclass(frozen=True)
class MomentsVerdict:
    moments: list[Moment] = field(default_factory=list)
    model: str = ""
    cached: bool = False
    usage: dict[str, Any] = field(default_factory=dict)
    calls: int = 1


@dataclass(frozen=True)
class FrameSample:
    time: float
    image: bytes
    label: str = ""


@dataclass(frozen=True)
class WidgetPrompt:
    spec: dict[str, Any]
    transcript: str = ""
    frame: bytes | None = None
    notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class MomentsPrompt:
    transcript: str = ""
    chapters: list[Chapter] = field(default_factory=list)
    frames: list[FrameSample] = field(default_factory=list)
    duration: float | None = None
    notes: tuple[str, ...] = ()


class Judge(Protocol):
    def widget_verdict(self, prompt: WidgetPrompt, *, force: bool = False) -> WidgetVerdict: ...

    def moments_verdict(self, prompt: MomentsPrompt, *, force: bool = False) -> MomentsVerdict: ...


class JudgeUnavailable(RuntimeError):
    pass


def _as_float(value: Any) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
        return float(value)
    return None


def _number(value: Any) -> bool:
    return _as_float(value) is not None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _clamp_score(value: Any) -> int:
    number = _as_float(value)
    if number is None:
        return 0
    return int(round(max(0.0, min(100.0, number))))


def _short_error(error: BaseException) -> str:
    return redact(error, 240)


def meter_for(score: int | float, hard_fail: bool = False) -> str:
    if hard_fail:
        return "1K"
    value = float(score)
    for floor, meter in METER_BANDS:
        if value >= floor:
            return meter
    return "1K"


edu_meter_for = meter_for
meter_for_score = meter_for


def _has_formula(value: Any) -> bool:
    if isinstance(value, str):
        return value.startswith("=")
    if isinstance(value, (list, tuple)):
        return any(_has_formula(item) for item in value)
    if isinstance(value, Mapping):
        return any(_has_formula(item) for item in value.values())
    return False


def interactivity_score(spec: Mapping[str, Any]) -> int:
    widget = spec.get("widget")
    if not isinstance(widget, str):
        return 0
    score = INTERACTIVITY_SCORES.get(widget, 0)
    params = spec.get("params")
    params_map: Mapping[str, Any] = params if isinstance(params, Mapping) else {}
    if widget == WidgetKind.NOTEBOOK:
        style = widget_checks.notebook_interaction_style(spec)
        if style == "html":
            return 100
        if style == "html-sliders":
            return 80
        sliders = params_map.get("sliders")
        count = len(sliders) if isinstance(sliders, list) else 0
        if style == "sliders":
            return 75 if count >= 2 else 65
        return 30
    if widget == WidgetKind.FUNCTION_PLOT:
        sliders = params_map.get("sliders")
        return 75 if isinstance(sliders, list) and len(sliders) > 0 else 25
    if widget == WidgetKind.SPREADSHEET:
        features = params_map.get("features")
        has_features = bool(features) if isinstance(features, (list, tuple)) else bool(features)
        return 75 if _has_formula(params_map.get("cells")) or has_features else 50
    return score


def _widget_sort_key(spec: Mapping[str, Any], index: int) -> tuple[float, int]:
    time_value = _as_float(spec.get("time"))
    return (time_value if time_value is not None else math.inf, index)


def sample_widget_indices(specs: Sequence[Mapping[str, Any]],
                          valid_indices: Sequence[int], limit: int) -> list[int]:
    ordered = sorted(valid_indices, key=lambda i: _widget_sort_key(specs[i], i))
    count = len(ordered)
    if limit <= 0 or count == 0:
        return []
    if count <= limit:
        return list(ordered)
    if limit == 1:
        return [ordered[0]]
    positions = [k * (count - 1) // (limit - 1) for k in range(limit)]
    return [ordered[position] for position in positions]


def sample_frames(frames: Sequence[Mapping[str, Any]],
                  frame_bytes: Mapping[str, bytes], limit: int = MAX_MOMENT_FRAMES) -> list[FrameSample]:
    available: list[tuple[float, str, bytes]] = []
    for row in frames:
        name = row.get("file")
        time_value = _as_float(row.get("time"))
        if isinstance(name, str) and time_value is not None and name in frame_bytes:
            available.append((time_value, name, frame_bytes[name]))
    if not available and frame_bytes:
        for name in sorted(frame_bytes):
            available.append((0.0, name, frame_bytes[name]))
    available.sort(key=lambda item: (item[0], item[1]))
    count = len(available)
    if limit <= 0 or count == 0:
        return []
    if count <= limit:
        chosen = available
    elif limit == 1:
        chosen = [available[0]]
    else:
        chosen = [available[k * (count - 1) // (limit - 1)] for k in range(limit)]
    return [FrameSample(time=item[0], image=item[2], label=item[1]) for item in chosen]


def compute_coverage(valid_widgets: Sequence[tuple[int, float | None]],
                     moments: Sequence[Moment], tolerance_s: float) -> dict[str, Any]:
    total_weight = sum(max(1, min(3, int(moment.weight))) for moment in moments)
    covered_flags: list[bool] = []
    matches: list[dict[str, Any]] = []
    matched_widgets: set[int] = set()
    covered_weight = 0
    for j, moment in enumerate(moments):
        weight = max(1, min(3, int(moment.weight)))
        covered = False
        for index, widget_time in valid_widgets:
            if widget_time is None:
                continue
            if moment.start - tolerance_s <= widget_time <= moment.end + tolerance_s:
                covered = True
                matched_widgets.add(index)
                matches.append({
                    "moment": j,
                    "widget_index": index,
                    "widget_time": widget_time,
                    "label": moment.label,
                    "start": moment.start,
                    "end": moment.end,
                })
        covered_flags.append(covered)
        if covered:
            covered_weight += weight
    valid_count = len(valid_widgets)
    recall = covered_weight / total_weight if total_weight > 0 else 0.0
    precision = len(matched_widgets) / valid_count if valid_count > 0 else 0.0
    f1 = (2 * recall * precision / (recall + precision)) if (recall + precision) > 0 else 0.0
    return {
        "tolerance_s": tolerance_s,
        "valid_widgets": valid_count,
        "matched_widgets": len(matched_widgets),
        "total_weight": total_weight,
        "covered_weight": covered_weight,
        "recall": round(recall, 6),
        "precision": round(precision, 6),
        "f1": round(f1, 6),
        "coverage": round(100.0 * f1, 6),
        "covered": covered_flags,
        "matches": matches,
    }


def match_tolerance_s() -> float:
    raw = os.environ.get("EDU_METER_MATCH_TOLERANCE_S", "").strip()
    if not raw:
        return COVERAGE_TOLERANCE_S
    try:
        value = float(raw)
    except ValueError:
        return COVERAGE_TOLERANCE_S
    return value if value >= 0 else COVERAGE_TOLERANCE_S


def transcript_window(cues: Sequence[Mapping[str, Any]], t: float | None,
                      radius: float = TRANSCRIPT_WINDOW_RADIUS_S,
                      limit: int = TRANSCRIPT_WINDOW_CHARS) -> str:
    parts: list[str] = []
    for cue in cues:
        text = cue.get("text")
        start = _as_float(cue.get("start"))
        if not isinstance(text, str) or not text.strip() or start is None:
            continue
        if t is not None and not (t - radius <= start <= t + radius):
            continue
        parts.append(text.strip())
    return " ".join(parts)[:limit]


def format_transcript(cues: Sequence[Mapping[str, Any]],
                      limit: int = MOMENT_TRANSCRIPT_CHARS) -> str:
    lines: list[str] = []
    for cue in cues:
        text = cue.get("text")
        start = _as_float(cue.get("start"))
        if not isinstance(text, str) or not text.strip():
            continue
        stamp = f"[{start:.1f}s] " if start is not None else ""
        lines.append(f"{stamp}{text.strip()}")
    return "\n".join(lines)[:limit]


def red_flags(specs: Sequence[Mapping[str, Any]], duration: float | None) -> list[str]:
    flags: list[str] = []
    if duration is None:
        flags.append("video duration unknown, so widget times can't be checked")
    for spec in specs:
        name = spec.get("title") or spec.get("widget") or "untitled"
        t = _as_float(spec.get("time"))
        if t is None or t < 0:
            flags.append(f"widget {name!r} has no valid time")
        elif duration is not None and t > duration + DURATION_SLACK_S:
            flags.append(f"widget {name!r} at {t:.0f}s is past the video's end ({duration:.0f}s)")
        if not str(spec.get("explanation") or "").strip():
            flags.append(f"widget {name!r} has an empty explanation")
        if not str(spec.get("title") or "").strip():
            flags.append(f"a {spec.get('widget', '?')} widget has no title")
    return flags


def _widget_label(entry: Mapping[str, Any]) -> str:
    title = str(entry.get("title") or entry.get("widget") or "widget")
    time_value = _as_float(entry.get("time"))
    return f"{title!r} at {time_value:.0f}s" if time_value is not None else f"{title!r}"


def check_premature_widgets(specs: Sequence[Mapping[str, Any]], indices: Sequence[int],
                            transcript: Sequence[Mapping[str, Any]] | None) -> list[dict[str, Any]]:
    if transcript is None or len(transcript) == 0:
        return []
    entries: list[dict[str, Any]] = []
    for index in indices:
        try:
            diagnostics = widget_checks.check_teach_timing(
                specs[index], index, transcript=transcript)
        except Exception:
            continue
        for item in diagnostics:
            if item.get("code") != "widget_before_taught":
                continue
            raw = item.get("evidence")
            evidence: Mapping[str, Any] = raw if isinstance(raw, Mapping) else {}
            entries.append({
                "index": index,
                "widget": specs[index].get("widget"),
                "title": specs[index].get("title"),
                "time": _as_float(specs[index].get("time")),
                "message": str(item.get("message") or ""),
                "reason": evidence.get("reason"),
                "transcript_snippet": evidence.get("transcript_snippet"),
            })
            break
    return entries


def check_duplicate_widgets(specs: Sequence[Mapping[str, Any]],
                            indices: Sequence[int]) -> list[dict[str, Any]]:
    valid = set(indices)
    entries: list[dict[str, Any]] = []
    for item in widget_checks.find_duplicate_specs(specs):
        index = item.get("widget_index")
        if not isinstance(index, int) or index not in valid:
            continue
        raw = item.get("evidence")
        evidence: Mapping[str, Any] = raw if isinstance(raw, Mapping) else {}
        entries.append({
            "index": index,
            "widget": specs[index].get("widget"),
            "title": specs[index].get("title"),
            "time": _as_float(specs[index].get("time")),
            "duplicate_of": evidence.get("duplicate_of"),
            "similarity": evidence.get("similarity"),
        })
    return entries


def _collect_control_entries(
    specs: Sequence[Mapping[str, Any]], indices: Sequence[int],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    dead: list[dict[str, Any]] = []
    inert: list[dict[str, Any]] = []
    presentation: list[dict[str, Any]] = []
    for index in indices:
        try:
            diagnostics = widget_checks.check_slider_bindings(
                specs[index], index=index, run_code=True)
        except Exception:
            continue
        for item in diagnostics:
            code = item.get("code")
            if code not in DEAD_CONTROL_CODES and code not in INERT_CELL_CODES \
                    and code not in PRESENTATION_CODES:
                continue
            raw_evidence = item.get("evidence")
            evidence: Mapping[str, Any] = raw_evidence if isinstance(raw_evidence, Mapping) else {}
            entry = {
                "index": index,
                "widget": specs[index].get("widget"),
                "title": specs[index].get("title"),
                "time": _as_float(specs[index].get("time")),
                "code": code,
                "control": item.get("control"),
                "message": str(item.get("message") or ""),
            }
            if code in PRESENTATION_CODES:
                entry["phrase"] = evidence.get("phrase")
                presentation.append(entry)
            elif code in INERT_CELL_CODES:
                entry["cell_index"] = evidence.get("cell_index")
                inert.append(entry)
            else:
                dead.append(entry)
    return dead, inert, presentation


def check_dead_controls(specs: Sequence[Mapping[str, Any]],
                        indices: Sequence[int]) -> list[dict[str, Any]]:
    return _collect_control_entries(specs, indices)[0]


def check_audience_terms(specs: Sequence[Mapping[str, Any]], indices: Sequence[int],
                         transcript: Sequence[Mapping[str, Any]] | None) -> list[dict[str, Any]]:
    if transcript is None or len(transcript) == 0:
        return []
    entries: list[dict[str, Any]] = []
    for index in indices:
        try:
            diagnostics = widget_checks.check_unintroduced_terms(
                specs[index], index=index, transcript=transcript)
        except Exception:
            continue
        for item in diagnostics:
            code = item.get("code")
            if code not in ("unintroduced_term", "unexplained_control"):
                continue
            raw_evidence = item.get("evidence")
            evidence: Mapping[str, Any] = raw_evidence if isinstance(raw_evidence, Mapping) else {}
            entries.append({
                "index": index,
                "widget": specs[index].get("widget"),
                "title": specs[index].get("title"),
                "time": _as_float(specs[index].get("time")),
                "code": code,
                "field": item.get("field"),
                "control": item.get("control"),
                "term": evidence.get("term"),
                "missing": evidence.get("missing"),
                "message": str(item.get("message") or ""),
            })
    return entries


def _valid_cell_titles(params: Mapping[str, Any], cell_count: int) -> bool:
    titles = params.get("cell_titles")
    return (
        isinstance(titles, list)
        and len(titles) == cell_count
        and all(isinstance(title, str) and title.strip() for title in titles)
    )


def check_untitled_cells(specs: Sequence[Mapping[str, Any]],
                         indices: Sequence[int]) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for index in indices:
        spec = specs[index]
        if spec.get("widget") != WidgetKind.NOTEBOOK:
            continue
        params = spec.get("params")
        if not isinstance(params, Mapping):
            continue
        cells = params.get("cells")
        if not isinstance(cells, list) or len(cells) < 2:
            continue
        if _valid_cell_titles(params, len(cells)):
            continue
        titles = params.get("cell_titles")
        entries.append({
            "index": index,
            "widget": WidgetKind.NOTEBOOK,
            "title": spec.get("title"),
            "time": _as_float(spec.get("time")),
            "cells": len(cells),
            "cell_titles": len(titles) if isinstance(titles, list) else None,
        })
    return entries


def check_control_monotony(specs: Sequence[Mapping[str, Any]],
                           indices: Sequence[int]) -> list[dict[str, Any]]:
    slider_notebooks: list[int] = []
    for index in indices:
        spec = specs[index]
        if spec.get("widget") != WidgetKind.NOTEBOOK:
            continue
        if widget_checks.notebook_interaction_style(spec) in ("sliders", "html-sliders"):
            slider_notebooks.append(index)
    if len(slider_notebooks) < 2:
        return []
    return [
        {
            "index": index,
            "widget": WidgetKind.NOTEBOOK,
            "title": specs[index].get("title"),
            "time": _as_float(specs[index].get("time")),
            "style": widget_checks.notebook_interaction_style(specs[index]),
            "slider_notebooks": len(slider_notebooks),
        }
        for index in slider_notebooks[1:]
    ]


@dataclass(frozen=True)
class QualityChecks:
    premature: list[dict[str, Any]] = field(default_factory=list)
    duplicates: list[dict[str, Any]] = field(default_factory=list)
    dead_controls: list[dict[str, Any]] = field(default_factory=list)
    untitled_cells: list[dict[str, Any]] = field(default_factory=list)
    inert_cells: list[dict[str, Any]] = field(default_factory=list)
    audience_terms: list[dict[str, Any]] = field(default_factory=list)
    control_monotony: list[dict[str, Any]] = field(default_factory=list)
    presentation_issues: list[dict[str, Any]] = field(default_factory=list)

    def penalties(self) -> dict[str, int]:
        rules = (
            (self.premature, PREMATURE_PENALTY, PREMATURE_CAP),
            (self.duplicates, DUPLICATE_PENALTY, DUPLICATE_CAP),
            (self.dead_controls, DEAD_CONTROL_PENALTY, DEAD_CONTROL_CAP),
            (self.untitled_cells, UNTITLED_CELLS_PENALTY, UNTITLED_CELLS_CAP),
            (self.inert_cells, INERT_CELL_PENALTY, INERT_CELL_CAP),
            (self.audience_terms, AUDIENCE_PENALTY, AUDIENCE_CAP),
            (self.control_monotony, CONTROL_MONOTONY_PENALTY, CONTROL_MONOTONY_CAP),
            (self.presentation_issues, PRESENTATION_PENALTY, PRESENTATION_CAP),
        )
        totals: dict[str, int] = {}
        for entries, per_item, caps in rules:
            if not entries:
                continue
            for dimension, amount in per_item.items():
                totals[dimension] = totals.get(dimension, 0) + min(caps[dimension],
                                                                  amount * len(entries))
        return totals

    def issues(self) -> list[str]:
        found: list[str] = []
        for entry in self.premature:
            found.append(
                f"premature widget: {_widget_label(entry)} is placed before its claim is taught")
        for entry in self.duplicates:
            found.append(
                f"duplicate widget: {_widget_label(entry)} restates widget "
                f"{entry.get('duplicate_of')}")
        for entry in self.dead_controls:
            found.append(
                f"dead control: {entry.get('control')!r} does not change "
                f"{_widget_label(entry)} output")
        for entry in self.untitled_cells:
            found.append(
                f"untitled cells: {_widget_label(entry)} has {entry.get('cells')} cells "
                "without titles")
        for entry in self.inert_cells:
            found.append(
                f"inert notebook cell: {_widget_label(entry)} cell "
                f"{entry.get('cell_index')} does not add interactive output")
        for entry in self.audience_terms:
            target = entry.get("control") or entry.get("term") or ""
            found.append(
                f"unintroduced term/control: {target!r} in {_widget_label(entry)} is not "
                "grounded in the lecture or defined in plain language")
        for entry in self.control_monotony:
            found.append(
                f"control monotony: {_widget_label(entry)} repeats the same generic "
                "slider-only interaction pattern")
        for entry in self.presentation_issues:
            found.append(
                f"presentation issue ({entry.get('code')}): {_widget_label(entry)} — "
                f"{entry.get('message')}")
        return found

    def evidence(self) -> dict[str, Any]:
        return {
            "premature": list(self.premature),
            "duplicates": list(self.duplicates),
            "dead_controls": list(self.dead_controls),
            "untitled_cells": list(self.untitled_cells),
            "inert_cells": list(self.inert_cells),
            "audience_terms": list(self.audience_terms),
            "control_monotony": list(self.control_monotony),
            "presentation_issues": list(self.presentation_issues),
            "penalties": self.penalties(),
        }


def run_quality_checks(specs: Sequence[Mapping[str, Any]], valid_indices: Sequence[int], *,
                       transcript: Sequence[Mapping[str, Any]] | None = None) -> QualityChecks:
    dead_controls, inert_cells, presentation_issues = _collect_control_entries(
        specs, valid_indices)
    return QualityChecks(
        premature=check_premature_widgets(specs, valid_indices, transcript),
        duplicates=check_duplicate_widgets(specs, valid_indices),
        dead_controls=dead_controls,
        untitled_cells=check_untitled_cells(specs, valid_indices),
        inert_cells=inert_cells,
        audience_terms=check_audience_terms(specs, valid_indices, transcript),
        control_monotony=check_control_monotony(specs, valid_indices),
        presentation_issues=presentation_issues,
    )


def parse_judge_json(text: str) -> dict[str, Any] | None:
    raw = (text or "").strip()
    if not raw:
        return None
    if raw.startswith("```"):
        lines = raw.splitlines()
        if lines and lines[0].strip().startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        raw = "\n".join(lines).strip()
    try:
        data: Any = json.loads(raw)
    except ValueError:
        data = analyze.extract_json(raw)
    return data if isinstance(data, dict) else None


def _clean_issue_list(value: Any) -> list[str]:
    items: list[str] = []
    if isinstance(value, list):
        for item in value:
            text = str(item).strip()[:300]
            if text:
                items.append(text)
    elif isinstance(value, str) and value.strip():
        items.append(value.strip()[:300])
    return items[:8]


def _normalize_widget_data(data: Mapping[str, Any]) -> dict[str, Any] | None:
    correctness = _as_float(data.get("correctness"))
    usefulness = _as_float(data.get("usefulness"))
    if correctness is None or usefulness is None:
        return None
    return {
        "correctness": _clamp_score(correctness),
        "usefulness": _clamp_score(usefulness),
        "correctness_issues": _clean_issue_list(data.get("correctness_issues")),
        "usefulness_issues": _clean_issue_list(data.get("usefulness_issues")),
    }


def _normalize_moments_data(data: Mapping[str, Any],
                            duration: float | None) -> dict[str, Any] | None:
    raw = data.get("important_moments")
    if not isinstance(raw, list):
        return None
    moments: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, Mapping):
            return None
        start = _as_float(item.get("start"))
        end = _as_float(item.get("end"))
        if start is None or end is None:
            return None
        start_value = max(0.0, start)
        end_value = max(start_value, end)
        limit = _as_float(duration)
        if limit is not None and limit > 0:
            start_value = min(start_value, limit)
            end_value = min(max(end_value, start_value), limit)
        weight_raw = _as_float(item.get("weight", 1))
        weight = int(round(weight_raw)) if weight_raw is not None else 1
        weight = max(1, min(3, weight))
        moments.append({
            "start": round(start_value, 3),
            "end": round(end_value, 3),
            "label": str(item.get("label") or "").strip()[:200],
            "reason": str(item.get("reason") or "").strip()[:400],
            "weight": weight,
        })
    return {"important_moments": moments}


def _response_content(response: Any) -> str:
    choices = getattr(response, "choices", None)
    if not isinstance(choices, (list, tuple)) or not choices:
        return ""
    message = getattr(choices[0], "message", None)
    content = getattr(message, "content", None)
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for part in content:
            if isinstance(part, Mapping) and isinstance(part.get("text"), str):
                parts.append(part["text"])
        return "".join(parts)
    return ""


def _response_usage_dict(response: Any) -> dict[str, Any]:
    raw = analyze._response_usage(response)
    usage: dict[str, Any] = {}
    for key, value in raw.items():
        number = _as_float(value)
        if number is not None:
            target = "cost_usd" if key == "cost" else key
            usage[target] = number
    return usage


def _empty_usage() -> dict[str, Any]:
    return {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0, "cost_usd": 0.0}


def _merge_usage(total: dict[str, Any], usage: Mapping[str, Any]) -> None:
    for key, value in usage.items():
        target = "cost_usd" if key == "cost" else str(key)
        number = _as_float(value)
        if number is None:
            continue
        if target == "cost_usd":
            total[target] = float(total.get(target, 0.0)) + number
        elif isinstance(value, int) and not isinstance(value, bool):
            total[target] = int(total.get(target, 0)) + value
        else:
            total[target] = float(total.get(target, 0.0)) + number


def judge_models() -> list[str]:
    primary = os.environ.get("EDU_METER_JUDGE_MODEL", "").strip() or DEFAULT_JUDGE_MODEL
    raw = os.environ.get("EDU_METER_FALLBACK_MODELS", "").strip()
    fallbacks = ([part.strip() for part in raw.split(",") if part.strip()]
                 if raw else list(DEFAULT_FALLBACK_MODELS))
    chain: list[str] = []
    for model in [primary, *fallbacks]:
        if model and model not in chain:
            chain.append(model)
    return chain


def opencode_judge_key() -> str:
    return (os.environ.get("OPENCODE_API_KEY_SHARED", "").strip()
            or os.environ.get("OPENCODE_API_KEY", "").strip())


def default_cache_dir() -> Path:
    return CACHE_DIR / RUBRIC_VERSION


def _cache_key(prompt_version: str, model: str, payload: Mapping[str, Any]) -> str:
    blob = json.dumps(
        {"prompt_version": prompt_version, "model": model, "payload": payload},
        sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(blob.encode()).hexdigest()


def _image_content(image: bytes) -> dict[str, Any]:
    """An undecodable frame is sent unchanged rather than failing the whole verdict."""
    try:
        return analyze.image_block(image)
    except Exception:
        return analyze.image_block(image, None)


class OpenCodeJudge:
    def __init__(self, *, model: str | None = None,
                 fallbacks: Sequence[str] | None = None,
                 cache_dir: Path | None = None,
                 client: Any | None = None,
                 api_key: str | None = None,
                 base_url: str | None = None,
                 timeout: float | None = None) -> None:
        primary = model or (os.environ.get("EDU_METER_JUDGE_MODEL", "").strip() or DEFAULT_JUDGE_MODEL)
        if fallbacks is None:
            raw = os.environ.get("EDU_METER_FALLBACK_MODELS", "").strip()
            parsed = ([part.strip() for part in raw.split(",") if part.strip()]
                      if raw else list(DEFAULT_FALLBACK_MODELS))
        else:
            parsed = [str(part).strip() for part in fallbacks if str(part).strip()]
        chain: list[str] = []
        for name in [primary, *parsed]:
            if name and name not in chain:
                chain.append(name)
        self.models = chain or [DEFAULT_JUDGE_MODEL]
        self.model_name = self.models[0]
        self.cache_dir = Path(cache_dir) if cache_dir is not None else default_cache_dir()
        self.api_key = api_key if api_key is not None else opencode_judge_key()
        self.base_url = (base_url
                         or os.environ.get("EDU_METER_JUDGE_BASE_URL", "").strip()
                         or DEFAULT_JUDGE_BASE_URL)
        if timeout is None:
            try:
                self.timeout = float(os.environ.get("EDU_METER_JUDGE_TIMEOUT_S", str(DEFAULT_JUDGE_TIMEOUT_S)))
            except ValueError:
                self.timeout = DEFAULT_JUDGE_TIMEOUT_S
        else:
            self.timeout = float(timeout)
        try:
            self.max_tokens = int(os.environ.get("EDU_METER_JUDGE_MAX_TOKENS", "4000"))
        except ValueError:
            self.max_tokens = 4000
        self._client_obj = client

    def _client(self) -> Any:
        if self._client_obj is None:
            if not self.api_key:
                raise JudgeUnavailable("OpenCode Go judge needs OPENCODE_API_KEY_SHARED or OPENCODE_API_KEY")
            try:
                self._client_obj = OpenAI(
                    base_url=self.base_url,
                    api_key=self.api_key,
                    timeout=self.timeout,
                    max_retries=0,
                    default_headers={"x-opencode-session": JUDGE_SESSION},
                )
            except Exception as error:
                raise JudgeUnavailable(f"could not create OpenCode Go judge client: {_short_error(error)}") from error
        return self._client_obj

    def _cache_read(self, key: str) -> tuple[dict[str, Any], str] | None:
        path = self.cache_dir / f"{key}.json"
        try:
            envelope = json.loads(path.read_text())
        except (OSError, ValueError):
            return None
        if not isinstance(envelope, dict):
            return None
        response = envelope.get("response")
        if not isinstance(response, dict):
            return None
        model_used = envelope.get("model_used")
        return response, model_used if isinstance(model_used, str) and model_used else ""

    def _cache_write(self, key: str, prompt_version: str, model: str,
                     actual_model: str, response: Mapping[str, Any]) -> None:
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            path = self.cache_dir / f"{key}.json"
            temp = path.with_name(f"{path.name}.{os.getpid()}.{time.time_ns()}.tmp")
            envelope = {
                "prompt_version": prompt_version,
                "model": model,
                "model_used": actual_model,
                "response": dict(response),
                "created_at": _now(),
            }
            temp.write_text(json.dumps(envelope, sort_keys=True, default=str))
            os.replace(temp, path)
        except OSError:
            pass

    def _complete_json(self, messages: list[dict[str, Any]], prompt_version: str,
                       payload: Mapping[str, Any],
                       validator: Callable[[Mapping[str, Any]], dict[str, Any] | None],
                       *, force: bool) -> tuple[dict[str, Any], str, bool, dict[str, Any], int]:
        attempts: list[str] = []
        calls = 0
        for model in self.models:
            key = _cache_key(prompt_version, model, payload)
            if not force:
                cached = self._cache_read(key)
                if cached is not None:
                    cached_response, cached_model = cached
                    normalized = validator(cached_response)
                    if normalized is not None:
                        return normalized, cached_model or model, True, {}, 0
            client = self._client()
            calls += 1
            try:
                judge_model = model
                response = analyze.run_with_timeout(
                    lambda judge_model=judge_model: client.chat.completions.create(
                        model=judge_model,
                        messages=messages,
                        response_format={"type": "json_object"},
                        temperature=0,
                        max_tokens=self.max_tokens,
                    ),
                    max(5.0, self.timeout), f"judge {model}")
            except Exception as error:
                attempts.append(f"{model}: {_short_error(error)}")
                continue
            raw = _response_content(response)
            if not raw.strip():
                attempts.append(f"{model}: empty response")
                continue
            data = parse_judge_json(raw)
            if data is None:
                attempts.append(f"{model}: invalid JSON")
                continue
            normalized = validator(data)
            if normalized is None:
                attempts.append(f"{model}: invalid verdict shape")
                continue
            served = getattr(response, "model", None)
            actual_model = served if isinstance(served, str) and served else model
            usage = _response_usage_dict(response)
            self._cache_write(key, prompt_version, model, actual_model, normalized)
            return normalized, actual_model, False, usage, calls
        detail = "; ".join(attempts[-4:]) if attempts else "no response"
        raise JudgeUnavailable(f"OpenCode Go judge failed for {prompt_version}: {detail}")

    @staticmethod
    def _widget_messages(prompt: WidgetPrompt) -> list[dict[str, Any]]:
        blocks = [f"Widget spec:\n{json.dumps(prompt.spec, sort_keys=True, ensure_ascii=False, default=str)}"]
        if prompt.transcript:
            blocks.append(f"Transcript around this moment:\n{prompt.transcript}")
        if prompt.notes:
            blocks.append("Notes:\n" + "\n".join(f"- {note}" for note in prompt.notes))
        blocks.append("Return the JSON verdict.")
        text = "\n\n".join(blocks)
        content: Any = text
        if prompt.frame is not None and len(prompt.frame) > 0:
            content = [_image_content(prompt.frame), {"type": "text", "text": text}]
        return [
            {"role": "system", "content": WIDGET_JUDGE_SYSTEM},
            {"role": "user", "content": content},
        ]

    @staticmethod
    def _moments_messages(prompt: MomentsPrompt) -> list[dict[str, Any]]:
        header = ["Identify the important teachable moments in this lecture."]
        header.append(f"Duration: {prompt.duration if prompt.duration is not None else 'unknown'}s")
        if prompt.chapters:
            header.append("Chapters:\n" + json.dumps(prompt.chapters, ensure_ascii=False, default=str))
        if prompt.transcript:
            header.append(f"Transcript:\n{prompt.transcript}")
        if prompt.notes:
            header.append("Notes:\n" + "\n".join(f"- {note}" for note in prompt.notes))
        header.append("Return the JSON object of important moments.")
        content: list[dict[str, Any]] = [{"type": "text", "text": "\n\n".join(header)}]
        for frame in prompt.frames:
            content.append({"type": "text", "text": f"Keyframe at {frame.time:.1f}s ({frame.label})"})
            content.append(_image_content(frame.image))
        return [
            {"role": "system", "content": KEY_MOMENT_JUDGE_SYSTEM},
            {"role": "user", "content": content},
        ]

    def widget_verdict(self, prompt: WidgetPrompt, *, force: bool = False) -> WidgetVerdict:
        payload = {
            "spec": prompt.spec,
            "transcript": prompt.transcript,
            "frame_sha256": (hashlib.sha256(prompt.frame).hexdigest()
                             if prompt.frame is not None and len(prompt.frame) > 0 else None),
            "notes": list(prompt.notes),
        }
        data, model, cached, usage, calls = self._complete_json(
            self._widget_messages(prompt), JUDGE_PROMPT_VERSION, payload,
            _normalize_widget_data, force=force)
        return WidgetVerdict(
            correctness=int(data["correctness"]),
            usefulness=int(data["usefulness"]),
            correctness_issues=list(data.get("correctness_issues", [])),
            usefulness_issues=list(data.get("usefulness_issues", [])),
            model=model,
            cached=cached,
            usage=usage,
            calls=calls,
        )

    def moments_verdict(self, prompt: MomentsPrompt, *, force: bool = False) -> MomentsVerdict:
        payload = {
            "transcript": prompt.transcript,
            "chapters": prompt.chapters,
            "duration": prompt.duration,
            "frames": [
                {"time": frame.time, "label": frame.label,
                 "sha256": hashlib.sha256(frame.image).hexdigest()}
                for frame in prompt.frames
            ],
            "notes": list(prompt.notes),
        }

        def validator(data: Mapping[str, Any]) -> dict[str, Any] | None:
            return _normalize_moments_data(data, prompt.duration)

        data, model, cached, usage, calls = self._complete_json(
            self._moments_messages(prompt), KEY_MOMENT_PROMPT_VERSION, payload,
            validator, force=force)
        moments = [
            Moment(
                start=_as_float(item.get("start")) or 0.0,
                end=_as_float(item.get("end")) or 0.0,
                label=str(item.get("label", "")),
                reason=str(item.get("reason", "")),
                weight=int(item.get("weight", 1)),
            )
            for item in data.get("important_moments", [])
            if isinstance(item, Mapping)
        ]
        return MomentsVerdict(moments=moments, model=model, cached=cached, usage=usage, calls=calls)


def default_judge(cache_dir: Path | None = None) -> Judge:
    return OpenCodeJudge(cache_dir=cache_dir if cache_dir is not None else default_cache_dir())


def _db_rows(query: str, params: tuple[Any, ...]) -> list[Any]:
    with db.conn() as connection:
        with connection.cursor() as cursor:
            cursor.execute(query, params)
            return list(cursor.fetchall())


def _read_json_path(path: Path, warnings: list[str]) -> Any:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError) as error:
        warnings.append(f"{path.name} unreadable: {_short_error(error)}")
        return None


def load_artifacts(video_id: str, *, data_dir: Path | None = None,
                   fetch_transcripts: bool = False, allow_db: bool = True,
                   allow_remote: bool = True) -> Artifacts:
    if not video_page.is_video_id(video_id):
        raise ValueError(f"invalid video id: {video_id!r}")
    base = Path(data_dir) if data_dir is not None else DATA_DIR
    video_dir = base / video_id
    warnings: list[str] = []
    artifacts = Artifacts(video_id=video_id, warnings=warnings)

    concepts_path = video_dir / "concepts.json"
    loaded_concepts: Any = None
    if concepts_path.exists():
        loaded_concepts = _read_json_path(concepts_path, warnings)
        if isinstance(loaded_concepts, list):
            artifacts.specs = [item if isinstance(item, dict) else {} for item in loaded_concepts]
            artifacts.concepts_source = "local"
        elif loaded_concepts is not None:
            warnings.append("concepts.json is not a list")
    if not artifacts.concepts_source and allow_db:
        try:
            rows = _db_rows(
                "select spec, t_s from concepts where video_id=%s order by t_s, id", (video_id,))
            specs: list[dict[str, Any]] = []
            for row in rows:
                spec_raw = row.get("spec") if isinstance(row, Mapping) else None
                t_s = row.get("t_s") if isinstance(row, Mapping) else None
                row_frame = row.get("frame") if isinstance(row, Mapping) else None
                if not isinstance(row, Mapping) and isinstance(row, (list, tuple)):
                    spec_raw = row[0] if len(row) > 0 else None
                    t_s = row[1] if len(row) > 1 else None
                if isinstance(spec_raw, str):
                    try:
                        spec_raw = json.loads(spec_raw)
                    except ValueError:
                        continue
                if not isinstance(spec_raw, dict):
                    continue
                spec = dict(spec_raw)
                time_value = _as_float(spec.get("time"))
                row_time = _as_float(t_s)
                if time_value is None and row_time is not None:
                    spec["time"] = row_time
                if not isinstance(spec.get("frame"), str) and isinstance(row_frame, str):
                    spec["frame"] = row_frame
                specs.append(spec)
            artifacts.specs = specs
            artifacts.concepts_source = "db"
        except Exception as error:
            warnings.append(f"concepts unavailable: {_short_error(error)}")
    if not artifacts.concepts_source:
        warnings.append("concepts unavailable")
    elif not artifacts.specs:
        warnings.append("no widget specs in concepts")

    frames_path = video_dir / "frames.json"
    frames: list[Frame] = []
    if frames_path.exists():
        try:
            frames = sorted(load_frames(video_dir), key=lambda item: (item["time"], item["file"]))
            artifacts.frames_source = "local"
        except ArtifactCorrupt as error:
            warnings.append(f"{frames_path.name} unreadable: {_short_error(error)}")
        except ArtifactInvalid as error:
            if error.is_root:
                warnings.append("frames.json is not a list")
            else:
                partial = error.partial if isinstance(error.partial, list) else []
                frames = sorted(
                    (cast(Frame, row) for row in partial if isinstance(row, dict)),
                    key=lambda item: (item["time"], item["file"]))
                artifacts.frames_source = "local"
    if not artifacts.frames_source and allow_db:
        try:
            rows = _db_rows(
                "select t_s, storage_path from frames where video_id=%s order by t_s", (video_id,))
            raw_rows: list[Any] = []
            for row in rows:
                if isinstance(row, Mapping):
                    raw_rows.append({"time": row.get("t_s"), "file": row.get("storage_path")})
                elif isinstance(row, (list, tuple)) and len(row) >= 2:
                    raw_rows.append({"time": row[0], "file": row[1]})
            try:
                frames = normalize_frames(raw_rows, basename=True, sort=True)
            except ArtifactInvalid as error:
                partial = error.partial if isinstance(error.partial, list) else []
                frames = [cast(Frame, item) for item in partial if isinstance(item, dict)]
                frames.sort(key=lambda item: (item["time"], item["file"]))
            artifacts.frames_source = "db"
        except Exception as error:
            warnings.append(f"frames manifest unavailable: {_short_error(error)}")
    if not artifacts.frames_source:
        warnings.append("frames manifest unavailable")
    artifacts.frames = frames
    if artifacts.frames:
        for spec in artifacts.specs:
            if not isinstance(spec.get("frame"), str) or not spec.get("frame"):
                spec_time = _as_float(spec.get("time"))
                if spec_time is not None:
                    nearest = min(
                        artifacts.frames,
                        key=lambda row: abs(row["time"] - spec_time))
                    spec["frame"] = nearest["file"]
    for row in artifacts.frames:
        name = row["file"]
        local = video_dir / "frames" / name
        data: bytes | None = None
        if local.is_file():
            try:
                data = local.read_bytes()
            except OSError:
                data = None
        if data is None and allow_remote:
            try:
                with _FRAME_FETCH_LOCK:
                    data = storage.fetch_frame(video_id, name)
            except Exception:
                data = None
        if data is not None and len(data) > 0:
            artifacts.frame_bytes[name] = data
    if artifacts.frames and len(artifacts.frame_bytes) < len(artifacts.frames):
        missing = len(artifacts.frames) - len(artifacts.frame_bytes)
        warnings.append(f"{missing} frame image(s) unavailable; judge runs text-only where missing")
    if not artifacts.frame_bytes:
        warnings.append("no frame images available; judge runs text-only")

    transcript_path = video_dir / "transcript.json"
    cues: list[Cue] = []
    if transcript_path.exists():
        try:
            cues = load_cues(video_dir)
            artifacts.transcript_source = "local"
        except ArtifactCorrupt as error:
            warnings.append(f"{transcript_path.name} unreadable: {_short_error(error)}")
        except ArtifactInvalid as error:
            if error.is_root:
                warnings.append("transcript.json is not a list")
            else:
                partial = error.partial if isinstance(error.partial, list) else []
                cues = [cast(Cue, cue) for cue in partial if isinstance(cue, dict)]
                artifacts.transcript_source = "local"
    if not artifacts.transcript_source and allow_db:
        try:
            rows = _db_rows("select cues from transcripts where video_id=%s", (video_id,))
            raw_cues: Any = None
            if rows:
                row = rows[0]
                raw_cues = row.get("cues") if isinstance(row, Mapping) else None
                if not isinstance(row, Mapping) and isinstance(row, (list, tuple)) and row:
                    raw_cues = row[0]
            if isinstance(raw_cues, str):
                try:
                    raw_cues = json.loads(raw_cues)
                except ValueError:
                    raw_cues = None
            if isinstance(raw_cues, list):
                try:
                    cues = normalize_cues(raw_cues)
                except ArtifactInvalid as error:
                    partial = error.partial if isinstance(error.partial, list) else []
                    cues = [cast(Cue, cue) for cue in partial if isinstance(cue, dict)]
                artifacts.transcript_source = "db"
        except Exception as error:
            warnings.append(f"transcript unavailable: {_short_error(error)}")
    if not artifacts.transcript_source and fetch_transcripts:
        try:
            fetched = transcripts.fetch(video_id)
            fetched_cues = fetched.get("cues") if isinstance(fetched, Mapping) else None
            if isinstance(fetched_cues, list):
                try:
                    cues = normalize_cues(fetched_cues)
                except ArtifactInvalid as error:
                    partial = error.partial if isinstance(error.partial, list) else []
                    cues = [cast(Cue, cue) for cue in partial if isinstance(cue, dict)]
                artifacts.transcript_source = "fetch"
            fetched_title = fetched.get("title") if isinstance(fetched, Mapping) else None
            if isinstance(fetched_title, str) and fetched_title:
                artifacts.title = fetched_title
        except Exception as error:
            warnings.append(f"transcript fetch failed: {_short_error(error)}")
    artifacts.transcript = cues
    if not artifacts.transcript:
        if not any("transcript unavailable" in warning for warning in warnings):
            warnings.append("transcript unavailable; judging without transcript")

    chapters_path = video_dir / "chapters.json"
    chapters: list[Chapter] = []
    if chapters_path.exists():
        try:
            chapters = load_chapters(video_dir)
            artifacts.chapters_source = "local"
        except ArtifactCorrupt as error:
            warnings.append(f"{chapters_path.name} unreadable: {_short_error(error)}")
        except ArtifactInvalid as error:
            if error.is_root:
                warnings.append("chapters.json is not a list")
            else:
                partial = error.partial if isinstance(error.partial, list) else []
                chapters = [cast(Chapter, item) for item in partial if isinstance(item, dict)]
                artifacts.chapters_source = "local"

    metadata_path = video_dir / "metadata.json"
    metadata = VideoMeta()
    if metadata_path.exists():
        try:
            metadata = load_video_meta(video_dir)
        except ArtifactError as error:
            warnings.append(f"{metadata_path.name} unreadable: {_short_error(error)}")
    metadata_io = metadata.to_io()
    if "title" in metadata_io:
        artifacts.title = metadata.title

    video_row_data: dict[str, Any] | None = None
    video_row_attempted = False

    def load_video_row() -> dict[str, Any] | None:
        nonlocal video_row_data, video_row_attempted
        if video_row_attempted:
            return video_row_data
        video_row_attempted = True
        if not allow_db:
            return None
        try:
            rows = _db_rows(
                "select duration_s, title, chapters from videos where video_id=%s", (video_id,))
            if rows:
                row = rows[0]
                if isinstance(row, Mapping):
                    video_row_data = {
                        "duration_s": row.get("duration_s"),
                        "title": row.get("title"),
                        "chapters": row.get("chapters"),
                    }
                elif isinstance(row, (list, tuple)) and len(row) >= 3:
                    video_row_data = {"duration_s": row[0], "title": row[1], "chapters": row[2]}
        except Exception as error:
            warnings.append(f"video metadata unavailable: {_short_error(error)}")
        return video_row_data

    if not artifacts.chapters_source:
        row = load_video_row() if allow_db else None
        raw_chapters = row.get("chapters") if row is not None else None
        if isinstance(raw_chapters, str):
            try:
                raw_chapters = json.loads(raw_chapters)
            except ValueError:
                raw_chapters = None
        if isinstance(raw_chapters, list):
            try:
                chapters = normalize_chapters(raw_chapters)
            except ArtifactInvalid as error:
                partial = error.partial if isinstance(error.partial, list) else []
                chapters = [cast(Chapter, item) for item in partial if isinstance(item, dict)]
            artifacts.chapters_source = "db"
    artifacts.chapters = chapters

    duration: float | None = None
    meta_duration = metadata.duration
    if meta_duration is not None and meta_duration > 0:
        duration = meta_duration
    if duration is None:
        ends: list[float] = []
        for frame in artifacts.frames:
            ends.append(frame["time"])
        for cue in artifacts.transcript:
            ends.append(cue["end"])
        for chapter in artifacts.chapters:
            ends.append(chapter["end"] if chapter["end"] is not None else chapter["start"])
        if ends:
            duration = max(ends)
    if duration is None or duration <= 0:
        row = load_video_row() if allow_db else None
        if row is not None:
            value = _as_float(row.get("duration_s"))
            if value is not None and value > 0:
                duration = value
            row_title = row.get("title")
            if not artifacts.title and isinstance(row_title, str):
                artifacts.title = row_title
    artifacts.duration = duration
    if not artifacts.title and video_row_data is not None:
        row_title = video_row_data.get("title")
        if isinstance(row_title, str) and row_title:
            artifacts.title = row_title
    if duration is None:
        warnings.append("video duration unknown")
    return artifacts


def _judge_model_names(judge: Judge | None) -> list[str]:
    if judge is not None:
        models = getattr(judge, "models", None)
        if isinstance(models, (list, tuple)) and models:
            return [str(model) for model in models]
        model_name = getattr(judge, "model_name", None) or getattr(judge, "model", None)
        if isinstance(model_name, str) and model_name:
            return [model_name]
    return judge_models()


def compute_input_hash(video_id: str, artifacts: Artifacts,
                       judge_model_names: Sequence[str]) -> str:
    payload: dict[str, Any] = {
        "vid": video_id,
        "rubric_version": RUBRIC_VERSION,
        "weights": WEIGHTS,
        "tolerance_s": COVERAGE_TOLERANCE_S,
        "prompt_versions": {
            "widget": JUDGE_PROMPT_VERSION,
            "key_moments": KEY_MOMENT_PROMPT_VERSION,
        },
        "judge_models": list(judge_model_names),
        "specs": artifacts.specs,
        "frames": artifacts.frames,
        "frame_digests": {
            name: hashlib.sha256(data).hexdigest()
            for name, data in sorted(artifacts.frame_bytes.items())
        },
        "transcript": artifacts.transcript,
        "chapters": artifacts.chapters,
        "duration": artifacts.duration,
        "title": artifacts.title,
    }
    blob = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(blob.encode()).hexdigest()


def _base_result(video_id: str, created_at: str, input_hash: str) -> dict[str, Any]:
    return {
        "vid": video_id,
        "rubric_version": RUBRIC_VERSION,
        "status": EvalStatus.OK,
        "score": None,
        "edu_meter": None,
        "subscores": {"correctness": 0, "interactivity": 0, "usefulness": 0, "coverage": 0},
        "weights": dict(WEIGHTS),
        "important_moments": [],
        "issues": [],
        "evidence": {},
        "judge_model": "",
        "input_hash": input_hash,
        "runtime_ms": 0,
        "judge_calls": 0,
        "usage": _empty_usage(),
        "warnings": [],
        "created_at": created_at,
    }


def error_result(video_id: str, error: str, *, warnings: Sequence[str] = (),
                 runtime_ms: int = 0) -> dict[str, Any]:
    created_at = _now()
    input_hash = hashlib.sha256(
        json.dumps({"vid": video_id, "rubric_version": RUBRIC_VERSION, "error": error},
                   sort_keys=True).encode()
    ).hexdigest()
    result = _base_result(video_id, created_at, input_hash)
    result["status"] = EvalStatus.ERROR
    result["issues"] = [f"error: {error}"]
    result["evidence"] = {"error": error}
    result["warnings"] = list(warnings)
    result["runtime_ms"] = int(runtime_ms)
    return result


def _add_model(models: list[str], model: str) -> None:
    if model and model not in models:
        models.append(model)


def _weighted_total(subscores: Mapping[str, Any]) -> int:
    total = sum(_clamp_score(subscores.get(key, 0)) * weight for key, weight in WEIGHTS.items())
    return _clamp_score(total / 100.0)


def _build_issues(hard_fail_reasons: Sequence[str], flags: Sequence[str],
                  structural: Mapping[str, Any], judged: Sequence[Mapping[str, Any]],
                  extra: Sequence[str] = ()) -> list[str]:
    issues: list[str] = []

    def add(text: str) -> None:
        if text and text not in issues:
            issues.append(text)

    for reason in hard_fail_reasons:
        add(str(reason))
    for flag in list(flags)[:5]:
        add(str(flag))
    for entry in judged:
        for issue in entry.get("correctness_issues", []):
            add(f"correctness: {issue}")
        for issue in entry.get("usefulness_issues", []):
            add(f"usefulness: {issue}")
    problems = structural.get("problems")
    problem_counts: dict[str, int] = {}
    if isinstance(problems, list):
        for problem in problems:
            if isinstance(problem, Mapping):
                check = str(problem.get("check") or "structural")
                problem_counts[check] = problem_counts.get(check, 0) + 1
    for check, count in sorted(problem_counts.items()):
        add(f"structural: {count} problem(s) in {check}")
    for item in extra:
        add(str(item))
    return issues[:15]


def _judge_unavailable(result: dict[str, Any], error: str, evidence: dict[str, Any],
                       usage: Mapping[str, Any], judge_calls: int,
                       models_used: Sequence[str], started: float) -> dict[str, Any]:
    result["status"] = EvalStatus.JUDGE_UNAVAILABLE
    result["score"] = None
    result["edu_meter"] = None
    result["subscores"] = {"correctness": 0, "interactivity": 0, "usefulness": 0, "coverage": 0}
    result["issues"] = [f"judge unavailable: {error}"]
    result["important_moments"] = []
    result["judge_calls"] = judge_calls
    result["judge_model"] = ",".join(models_used)
    result["usage"] = dict(usage)
    result["runtime_ms"] = int((time.perf_counter() - started) * 1000)
    evidence["error"] = error
    evidence["judge"]["models"] = list(models_used)
    evidence["judge"]["calls"] = judge_calls
    result["evidence"] = evidence
    return result


def evaluate_video(video_id: str, artifacts: Artifacts | None = None, *,
                   judge: Judge | None = None, cache_dir: Path | None = None,
                   force: bool = False, sample_limit: int | None = None,
                   tolerance_s: float | None = None, data_dir: Path | None = None,
                   fetch_transcripts: bool = False, allow_db: bool = True,
                   allow_remote: bool = True) -> dict[str, Any]:
    started = time.perf_counter()
    created_at = _now()
    if not video_page.is_video_id(video_id):
        return error_result(video_id, f"invalid video id: {video_id!r}")
    if artifacts is None:
        artifacts = load_artifacts(video_id, data_dir=data_dir,
                                   fetch_transcripts=fetch_transcripts,
                                   allow_db=allow_db, allow_remote=allow_remote)
    warnings = list(artifacts.warnings)
    specs: list[dict[str, Any]] = [dict(spec) for spec in artifacts.specs]
    judge_obj: Judge = judge if judge is not None else default_judge(cache_dir)
    models_used: list[str] = []
    input_hash = compute_input_hash(video_id, artifacts, _judge_model_names(judge_obj))
    result = _base_result(video_id, created_at, input_hash)
    result["warnings"] = warnings
    usage = _empty_usage()
    judge_calls = 0

    structural = paired.score_concepts(
        specs, duration=artifacts.duration,
        frames=artifacts.frames if artifacts.frames_source else None)
    rates = {metric: _as_float(structural.get(metric)) or 0.0 for metric in paired.RATE_METRICS}
    structural_score = (sum(rates.values()) / len(rates) * 100.0) if rates else 0.0
    flags = red_flags(specs, artifacts.duration)
    valid_indices = [index for index, spec in enumerate(specs) if analyze.valid(spec)]
    evidence: dict[str, Any] = {
        "rubric_version": RUBRIC_VERSION,
        "prompt_versions": {
            "judge": JUDGE_PROMPT_VERSION,
            "key_moments": KEY_MOMENT_PROMPT_VERSION,
        },
        "weights": dict(WEIGHTS),
        "warnings": warnings,
        "artifacts": {
            "concepts_source": artifacts.concepts_source,
            "frames_source": artifacts.frames_source,
            "transcript_source": artifacts.transcript_source,
            "chapters_source": artifacts.chapters_source,
            "specs": len(specs),
            "frames": len(artifacts.frames),
            "frame_bytes": len(artifacts.frame_bytes),
            "transcript_cues": len(artifacts.transcript),
            "chapters": len(artifacts.chapters),
            "duration": artifacts.duration,
            "title": artifacts.title,
        },
        "structural": {
            "score": round(structural_score, 3),
            "rates": rates,
            "problems": list(structural.get("problems", []))[:60],
            "red_flags": flags,
        },
        "interactivity": {"average": 0, "widgets": []},
        "judge": {"widgets": [], "moments": {}, "models": [], "calls": 0},
        "coverage": {},
        "hard_fail": False,
        "hard_fail_reasons": [],
    }
    result["evidence"] = evidence
    result["usage"] = usage

    if not specs:
        error = "missing concepts: no widget specs available"
        result["status"] = EvalStatus.ERROR
        result["score"] = None
        result["edu_meter"] = None
        result["issues"] = [error]
        evidence["error"] = error
        if not any("concepts" in warning.lower() for warning in warnings):
            warnings.append("missing concepts")
        result["runtime_ms"] = int((time.perf_counter() - started) * 1000)
        return result

    interactivity_values = [interactivity_score(specs[index]) for index in valid_indices]
    interactivity_avg = (int(round(sum(interactivity_values) / len(interactivity_values)))
                         if interactivity_values else 0)
    evidence["interactivity"] = {
        "average": interactivity_avg,
        "widgets": [
            {"index": index, "widget": specs[index].get("widget"),
             "score": interactivity_score(specs[index])}
            for index in valid_indices
        ],
    }
    quality_checks = run_quality_checks(
        specs, valid_indices, transcript=artifacts.transcript)
    penalties = quality_checks.penalties()
    evidence["quality_checks"] = quality_checks.evidence()
    quality_issues = quality_checks.issues()
    tolerance = tolerance_s if tolerance_s is not None else match_tolerance_s()

    if not valid_indices:
        reasons = ["no valid widgets"]
        evidence["hard_fail"] = True
        evidence["hard_fail_reasons"] = reasons
        evidence["coverage"] = compute_coverage([], [], tolerance)
        correctness = _clamp_score(round(0.25 * structural_score)
                                   - penalties.get("correctness", 0))
        subscores = {"correctness": correctness, "interactivity": 0,
                     "usefulness": 0, "coverage": 0}
        result["subscores"] = subscores
        result["score"] = _weighted_total(subscores)
        result["edu_meter"] = "1K"
        result["issues"] = _build_issues(reasons, flags, structural, [], quality_issues)
        result["runtime_ms"] = int((time.perf_counter() - started) * 1000)
        return result

    if sample_limit is None:
        try:
            limit = int(os.environ.get("EDU_METER_SAMPLE_LIMIT", str(DEFAULT_SAMPLE_LIMIT)))
        except ValueError:
            limit = DEFAULT_SAMPLE_LIMIT
    else:
        limit = int(sample_limit)
    limit = max(1, limit)
    sampled = sample_widget_indices(specs, valid_indices, limit)

    judged_entries: list[dict[str, Any]] = []
    for index in sampled:
        spec = specs[index]
        frame_name = spec.get("frame") if isinstance(spec.get("frame"), str) else ""
        frame_data = artifacts.frame_bytes.get(frame_name) if frame_name != "" else None
        time_value = _as_float(spec.get("time"))
        window = transcript_window(artifacts.transcript, time_value)
        notes: list[str] = []
        if frame_data is None:
            notes.append("no frame image available for this widget")
        if not window:
            notes.append("no transcript window available around this moment")
        try:
            difficulty_note = analyze.difficulty_note(
                artifacts.transcript, time_value if time_value is not None else 0.0,
                artifacts.duration)
            if difficulty_note:
                notes.append(difficulty_note)
        except Exception:
            pass
        try:
            verdict = _call_widget_judge(
                judge_obj,
                WidgetPrompt(spec=spec, transcript=window, frame=frame_data, notes=tuple(notes)),
                force)
        except JudgeUnavailable as error:
            evidence["judge"]["widgets"] = judged_entries
            return _judge_unavailable(
                result, str(error), evidence, usage, judge_calls, models_used, started)
        correctness = _clamp_score(verdict.correctness)
        usefulness = _clamp_score(verdict.usefulness)
        correctness_issues = [str(issue).strip()[:300]
                              for issue in verdict.correctness_issues if str(issue).strip()][:8]
        usefulness_issues = [str(issue).strip()[:300]
                             for issue in verdict.usefulness_issues if str(issue).strip()][:8]
        judged_entries.append({
            "index": index,
            "widget": spec.get("widget"),
            "title": spec.get("title"),
            "time": spec.get("time"),
            "correctness": correctness,
            "usefulness": usefulness,
            "correctness_issues": correctness_issues,
            "usefulness_issues": usefulness_issues,
            "model": verdict.model,
            "cached": bool(verdict.cached),
            "calls": max(0, int(verdict.calls)),
            "frame_used": frame_data is not None,
            "transcript_used": bool(window),
        })
        judge_calls += max(0, int(verdict.calls))
        _add_model(models_used, verdict.model)
        _merge_usage(usage, verdict.usage)
    evidence["judge"]["widgets"] = judged_entries

    sampled_frames = sample_frames(artifacts.frames, artifacts.frame_bytes)
    frames_used = len(sampled_frames)
    moment_notes: list[str] = []
    if not artifacts.transcript:
        moment_notes.append("no transcript available")
    if not sampled_frames:
        moment_notes.append("no frame images available; transcript-only judgment")
    if not artifacts.chapters:
        moment_notes.append("no chapters available")
    try:
        moments_verdict = _call_moments_judge(
            judge_obj,
            MomentsPrompt(transcript=format_transcript(artifacts.transcript),
                          chapters=list(artifacts.chapters),
                          frames=sampled_frames,
                          duration=artifacts.duration,
                          notes=tuple(moment_notes)),
            force)
    except JudgeUnavailable as error:
        return _judge_unavailable(
            result, str(error), evidence, usage, judge_calls, models_used, started)
    judge_calls += max(0, int(moments_verdict.calls))
    _add_model(models_used, moments_verdict.model)
    _merge_usage(usage, moments_verdict.usage)
    if frames_used == 0:
        text = "key-moment judge ran without frame images (text-only)"
        if text not in warnings:
            warnings.append(text)
    raw_moments = [
        {"start": moment.start, "end": moment.end, "label": moment.label,
         "reason": moment.reason, "weight": moment.weight}
        for moment in moments_verdict.moments
    ]
    normalized_moments = _normalize_moments_data(
        {"important_moments": raw_moments}, artifacts.duration)
    normalized_list = (normalized_moments.get("important_moments", [])
                       if normalized_moments is not None else [])
    moments = [
        Moment(start=_as_float(item.get("start")) or 0.0, end=_as_float(item.get("end")) or 0.0,
               label=str(item.get("label", "")), reason=str(item.get("reason", "")),
               weight=int(item.get("weight", 1)))
        for item in normalized_list if isinstance(item, Mapping)
    ]
    evidence["judge"]["moments"] = {
        "model": moments_verdict.model,
        "cached": bool(moments_verdict.cached),
        "calls": max(0, int(moments_verdict.calls)),
        "frames_used": frames_used,
        "notes": moment_notes,
        "usage": dict(moments_verdict.usage),
        "moments_count": len(moments),
    }
    valid_times: list[tuple[int, float | None]] = []
    for index in valid_indices:
        valid_times.append((index, _as_float(specs[index].get("time"))))
    coverage_detail = compute_coverage(valid_times, moments, tolerance)
    evidence["coverage"] = coverage_detail
    important_moments = [
        {
            "start": moment.start,
            "end": moment.end,
            "label": moment.label,
            "reason": moment.reason,
            "weight": moment.weight,
            "covered": bool(coverage_detail["covered"][j])
            if j < len(coverage_detail["covered"]) else False,
        }
        for j, moment in enumerate(moments)
    ]
    result["important_moments"] = important_moments
    coverage_int = _clamp_score(coverage_detail["coverage"])

    reasons: list[str] = []
    low_count = sum(1 for entry in judged_entries if int(entry["correctness"]) < 50)
    if judged_entries and low_count * 2 > len(judged_entries):
        reasons.append(
            f"majority of sampled widgets judged incorrect ({low_count}/{len(judged_entries)} below 50)")
    mean_c = (sum(int(entry["correctness"]) for entry in judged_entries)
              / len(judged_entries)) if judged_entries else 0.0
    mean_u = (sum(int(entry["usefulness"]) for entry in judged_entries)
              / len(judged_entries)) if judged_entries else 0.0
    correctness = _clamp_score(round(0.25 * structural_score + 0.75 * mean_c)
                               - penalties.get("correctness", 0))
    usefulness = _clamp_score(round(mean_u) - penalties.get("usefulness", 0))
    subscores = {
        "correctness": correctness,
        "interactivity": _clamp_score(interactivity_avg),
        "usefulness": usefulness,
        "coverage": coverage_int,
    }
    total = _weighted_total(subscores)
    hard_fail = bool(reasons)
    meter = meter_for(total, hard_fail=hard_fail)
    result["status"] = EvalStatus.OK
    result["score"] = total
    result["edu_meter"] = meter
    result["subscores"] = subscores
    result["judge_model"] = ",".join(models_used)
    result["judge_calls"] = judge_calls
    evidence["judge"]["models"] = list(models_used)
    evidence["judge"]["calls"] = judge_calls
    evidence["hard_fail"] = hard_fail
    evidence["hard_fail_reasons"] = reasons
    result["issues"] = _build_issues(reasons, flags, structural, judged_entries, quality_issues)
    result["runtime_ms"] = int((time.perf_counter() - started) * 1000)
    return result


def _call_widget_judge(judge: Judge, prompt: WidgetPrompt, force: bool) -> WidgetVerdict:
    method = getattr(judge, "widget_verdict", None)
    if callable(method):
        return cast(WidgetVerdict, method(prompt, force=force))
    alternate = getattr(judge, "judge_widget", None)
    if callable(alternate):
        return cast(WidgetVerdict, alternate(prompt, force=force))
    raise JudgeUnavailable("judge does not implement widget judging")


def _call_moments_judge(judge: Judge, prompt: MomentsPrompt, force: bool) -> MomentsVerdict:
    method = getattr(judge, "moments_verdict", None)
    if callable(method):
        return cast(MomentsVerdict, method(prompt, force=force))
    alternate = getattr(judge, "judge_moments", None)
    if callable(alternate):
        return cast(MomentsVerdict, alternate(prompt, force=force))
    raise JudgeUnavailable("judge does not implement key-moment judging")


def save_eval_db(result: Mapping[str, Any], conn: Any | None = None) -> bool:
    if conn is None:
        db.load_env()
        env_url = os.environ.get("KEDU_APP_DB_URL") or os.environ.get("SUPABASE_DB_URL")
        if env_url is None or env_url == "":
            return False
        conn = db.conn()
    jsonb = psycopg2.extras.Json
    sql = (
        "insert into public.video_evals "
        "(vid, rubric_version, status, score, edu_meter, subscores, evidence, input_hash, "
        "judge_model, runtime_ms, created_at) "
        "values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) "
        "on conflict (vid, rubric_version) do update set "
        "status=excluded.status, score=excluded.score, edu_meter=excluded.edu_meter, "
        "subscores=excluded.subscores, evidence=excluded.evidence, "
        "input_hash=excluded.input_hash, judge_model=excluded.judge_model, "
        "runtime_ms=excluded.runtime_ms, created_at=excluded.created_at"
    )
    params = (
        result.get("vid"),
        result.get("rubric_version", RUBRIC_VERSION),
        result.get("status"),
        result.get("score"),
        result.get("edu_meter"),
        jsonb(result.get("subscores") or {}),
        jsonb(result.get("evidence") or {}),
        str(result.get("input_hash") or ""),
        str(result.get("judge_model") or ""),
        int(result.get("runtime_ms") or 0),
        str(result.get("created_at") or _now()),
    )
    with conn as connection:
        with connection.cursor() as cursor:
            cursor.execute(sql, params)
        connection.commit()
    return True


def eval_file_path(video_id: str, data_dir: Path | None = None) -> Path:
    base = Path(data_dir) if data_dir is not None else DATA_DIR
    return base / video_id / "eval.json"


def write_eval(video_id: str, result: Mapping[str, Any], *,
               data_dir: Path | None = None) -> Path:
    if not video_page.is_video_id(video_id):
        raise ValueError(f"invalid video id: {video_id!r}")
    path = eval_file_path(video_id, data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{os.getpid()}.{time.time_ns()}.tmp")
    try:
        temp.write_text(json.dumps(dict(result), indent=2, sort_keys=True, default=str))
        os.replace(temp, path)
    except OSError:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return path


def write_eval_file(result: Mapping[str, Any], *, video_id: str | None = None,
                    data_dir: Path | None = None) -> Path:
    return write_eval(video_id or str(result.get("vid") or ""), result, data_dir=data_dir)


def load_eval(video_id: str, data_dir: Path | None = None) -> dict[str, Any] | None:
    if not video_page.is_video_id(video_id):
        return None
    try:
        parsed = json.loads(eval_file_path(video_id, data_dir).read_text())
    except (OSError, ValueError):
        return None
    return parsed if isinstance(parsed, dict) else None


def is_fresh_eval(video_id: str, data_dir: Path | None = None,
                  rubric_version: str = RUBRIC_VERSION) -> bool:
    found = load_eval(video_id, data_dir)
    if found is None:
        return False
    if str(found.get("status") or "") != EvalStatus.OK.value:
        return False
    if str(found.get("rubric_version") or "") != rubric_version:
        return False
    score = _as_float(found.get("score"))
    if score is None:
        return False
    return 0.0 <= score <= 100.0


class _DisabledJudge:
    models = ["disabled"]

    def widget_verdict(self, prompt: WidgetPrompt, *, force: bool = False) -> WidgetVerdict:
        raise JudgeUnavailable("judge disabled")

    def moments_verdict(self, prompt: MomentsPrompt, *, force: bool = False) -> MomentsVerdict:
        raise JudgeUnavailable("judge disabled")


def _usage_cost(usage: Mapping[str, Any]) -> float:
    total = 0.0
    for key in ("cost_usd", "cost"):
        value = _as_float(usage.get(key))
        if value is not None:
            total += value
    return total


def _log_eval_usage(result: Mapping[str, Any], video_id: str) -> None:
    try:
        usage_raw = result.get("usage")
        usage: Mapping[str, Any] = usage_raw if isinstance(usage_raw, Mapping) else {}
        warnings_raw = result.get("warnings")
        judge_model = result.get("judge_model")
        status = result.get("status")
        error_text: Any = None
        if status != EvalStatus.OK:
            evidence = result.get("evidence")
            if isinstance(evidence, Mapping):
                error_text = evidence.get("error")
            if error_text is None:
                issues = result.get("issues")
                if isinstance(issues, list) and issues:
                    error_text = str(issues[0])[:300]
        payload: dict[str, Any] = {
            "kind": "eval_run",
            "handle": None,
            "video_id": video_id,
            "status": status,
            "duration_ms": int(result.get("runtime_ms") or 0),
            "provider": "opencode" if judge_model else None,
            "model": str(judge_model) if judge_model else None,
            "cost_usd": _usage_cost(usage),
            "error": str(error_text)[:300] if error_text else None,
            "metadata": {
                "rubric_version": result.get("rubric_version", RUBRIC_VERSION),
                "score": result.get("score"),
                "edu_meter": result.get("edu_meter"),
                "judge_calls": result.get("judge_calls", 0),
                "usage": dict(usage),
                "warnings": list(warnings_raw) if isinstance(warnings_raw, list) else [],
            },
        }
        db.log_usage_event(payload)
    except Exception:
        pass


def _append_warning(result: dict[str, Any], text: str) -> None:
    warnings = result.setdefault("warnings", [])
    if isinstance(warnings, list):
        warnings.append(text)


def score_video(video_id: str, *, data_dir: Path | None = None, write_db: bool = True,
                cache_dir: Path | None = None, use_judge: bool = True,
                judge: Judge | None = None, force: bool = False,
                sample_limit: int | None = None, tolerance_s: float | None = None,
                fetch_transcripts: bool = False, allow_db: bool = True,
                allow_remote: bool = True, log_usage: bool = True,
                conn: Any | None = None) -> dict[str, Any]:
    started = time.perf_counter()
    base = Path(data_dir) if data_dir is not None else DATA_DIR
    result: dict[str, Any]
    try:
        if not video_page.is_video_id(video_id):
            result = error_result(video_id, f"invalid video id: {video_id!r}")
        else:
            judge_obj: Judge
            if judge is not None:
                judge_obj = judge
            elif use_judge:
                judge_obj = default_judge(cache_dir if cache_dir is not None else default_cache_dir())
            else:
                judge_obj = _DisabledJudge()
            artifacts = load_artifacts(video_id, data_dir=base,
                                       fetch_transcripts=fetch_transcripts,
                                       allow_db=allow_db, allow_remote=allow_remote)
            result = evaluate_video(
                video_id, artifacts, judge=judge_obj, cache_dir=cache_dir, force=force,
                sample_limit=sample_limit, tolerance_s=tolerance_s, data_dir=base,
                fetch_transcripts=fetch_transcripts, allow_db=allow_db,
                allow_remote=allow_remote)
    except Exception as error:
        result = error_result(video_id, redact(error, 300),
                              runtime_ms=int((time.perf_counter() - started) * 1000))
    if video_page.is_video_id(video_id):
        try:
            write_eval(video_id, result, data_dir=base)
        except Exception as error:
            _append_warning(result, f"could not write eval file: {_short_error(error)}")
        if write_db:
            try:
                if conn is not None:
                    save_eval_db(result, conn=conn)
                else:
                    save_eval_db(result)
            except Exception as error:
                _append_warning(result, f"db save failed: {_short_error(error)}")
        if log_usage:
            _log_eval_usage(result, video_id)
    return result


def _analysis_summary(video_id: str, data_dir: Path | None) -> dict[str, Any] | None:
    if data_dir is None:
        return None
    path = data_dir / video_id / "analysis_report.json"
    try:
        parsed = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(parsed, dict):
        return None
    from agent import analysis_pipeline
    try:
        return analysis_pipeline.analysis_report_summary(parsed)
    except Exception:
        return None


def _eval_summary(found: Mapping[str, Any], fallback_vid: str,
                  data_dir: Path | None = None) -> dict[str, Any]:
    status = found.get("status")
    ok = status == EvalStatus.OK
    subscores = found.get("subscores")
    moments = found.get("important_moments")
    video_id = str(found.get("vid") or fallback_vid)
    return {
        "vid": video_id,
        "rubric_version": found.get("rubric_version"),
        "status": status,
        "score": found.get("score") if ok else None,
        "edu_meter": found.get("edu_meter") if ok else None,
        "subscores": dict(subscores) if ok and isinstance(subscores, Mapping) else {},
        "judge_model": found.get("judge_model"),
        "created_at": found.get("created_at"),
        "runtime_ms": found.get("runtime_ms"),
        "important_moments_count": len(moments) if isinstance(moments, list) else 0,
        "analysis": _analysis_summary(video_id, data_dir),
    }


def recent_local_evals(limit: int = 20, data_dir: Path | None = None) -> list[dict[str, Any]]:
    base = Path(data_dir) if data_dir is not None else DATA_DIR
    try:
        entries = list(base.iterdir())
    except OSError:
        return []
    rows: list[dict[str, Any]] = []
    for entry in entries:
        if not entry.is_dir() or not video_page.is_video_id(entry.name):
            continue
        found = load_eval(entry.name, base)
        if found is not None:
            rows.append(_eval_summary(found, entry.name, base))

    def sort_key(row: Mapping[str, Any]) -> tuple[float, str]:
        created = row.get("created_at")
        stamp = 0.0
        if isinstance(created, str) and created:
            try:
                stamp = datetime.fromisoformat(created.replace("Z", "+00:00")).timestamp()
            except ValueError:
                stamp = 0.0
        return (stamp, str(row.get("vid") or ""))

    rows.sort(key=sort_key, reverse=True)
    if limit <= 0:
        return []
    return rows[:limit]


def _extract_video_ids(value: Any) -> list[str]:
    out: list[str] = []

    def add(item: Any) -> None:
        if isinstance(item, str):
            text = item.strip()
            if text and text not in out:
                out.append(text)
        elif isinstance(item, Mapping):
            for key in ("video_id", "vid", "id"):
                candidate = item.get(key)
                if isinstance(candidate, str):
                    add(candidate)
                    return

    if isinstance(value, list):
        for entry in value:
            add(entry)
    elif isinstance(value, Mapping):
        container = value.get("videos")
        if not isinstance(container, list):
            container = value.get("ids")
        if not isinstance(container, list):
            container = value.get("video_ids")
        if isinstance(container, list):
            for entry in container:
                add(entry)
        else:
            for key in value:
                if isinstance(key, str):
                    add(key)
    return out


def _read_manifest_ids(path: Path) -> list[str]:
    text = path.read_text()
    try:
        parsed: Any = json.loads(text)
    except ValueError:
        ids: list[str] = []
        for line in text.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            ids.append(stripped)
        return ids
    return _extract_video_ids(parsed)


def _query_all_analyzed() -> list[str]:
    rows = _db_rows("select distinct video_id from concepts order by video_id", ())
    ids: list[str] = []
    for row in rows:
        value: Any = None
        if isinstance(row, Mapping):
            value = row.get("video_id")
        elif isinstance(row, (list, tuple)) and row:
            value = row[0]
        if isinstance(value, str) and value not in ids:
            ids.append(value)
    return ids


def _existing_ok_result(path: Path, rubric_version: str) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    if (isinstance(data, dict) and data.get("status") == EvalStatus.OK
            and data.get("rubric_version") == rubric_version):
        return data
    return None


def _score_one(video_id: str, rubric_version: str, resume: bool, force: bool,
               fetch_transcripts: bool, write_db: bool,
               sample_limit: int | None, cache_dir: Path | None) -> dict[str, Any]:
    result_path = RUNS_DIR / rubric_version / f"{video_id}.json"
    if resume and not force:
        existing = _existing_ok_result(result_path, rubric_version)
        if existing is not None:
            return existing
    started = time.perf_counter()
    try:
        if not video_page.is_video_id(video_id):
            result = error_result(video_id, f"invalid video id: {video_id!r}")
        else:
            artifacts = load_artifacts(video_id, fetch_transcripts=fetch_transcripts)
            result = evaluate_video(video_id, artifacts, cache_dir=cache_dir,
                                    force=force, sample_limit=sample_limit)
    except Exception as error:
        result = error_result(video_id, redact(error, 300),
                              runtime_ms=int((time.perf_counter() - started) * 1000))
    if video_page.is_video_id(video_id):
        try:
            result_path.parent.mkdir(parents=True, exist_ok=True)
            result_path.write_text(json.dumps(result, indent=2, sort_keys=True, default=str))
        except OSError as error:
            warnings = result.setdefault("warnings", [])
            if isinstance(warnings, list):
                warnings.append(f"could not write run file: {_short_error(error)}")
    if write_db:
        if video_page.is_video_id(video_id):
            try:
                write_eval(video_id, result)
            except OSError as error:
                _append_warning(result, f"could not write eval file: {_short_error(error)}")
        try:
            save_eval_db(result)
        except Exception as error:
            warnings = result.setdefault("warnings", [])
            if isinstance(warnings, list):
                warnings.append(f"db save failed: {_short_error(error)}")
    if video_page.is_video_id(video_id):
        _log_eval_usage(result, video_id)
    return result


def run_batch(video_ids: Sequence[str], *, rubric_version: str = RUBRIC_VERSION,
              concurrency: int = 1, resume: bool = False, force: bool = False,
              fetch_transcripts: bool = False, write_db: bool = False,
              sample_limit: int | None = None,
              cache_dir: Path | None = None) -> list[dict[str, Any]]:
    def score(video_id: str) -> dict[str, Any]:
        return _score_one(video_id, rubric_version, resume, force,
                          fetch_transcripts, write_db, sample_limit, cache_dir)

    if concurrency <= 1:
        return [score(video_id) for video_id in video_ids]
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        return list(pool.map(score, video_ids))


def aggregate_results(results: Sequence[Mapping[str, Any]], elapsed_s: float,
                      rubric_version: str = RUBRIC_VERSION) -> dict[str, Any]:
    histogram = {meter: 0 for meter in METER_ORDER}
    status_counts: dict[str, int] = {}
    total_calls = 0
    usage = _empty_usage()
    warning_count = 0
    for result in results:
        status = str(result.get("status") or EvalStatus.ERROR.value)
        status_counts[status] = status_counts.get(status, 0) + 1
        meter = result.get("edu_meter")
        if isinstance(meter, str) and meter in histogram:
            histogram[meter] += 1
        calls = _as_float(result.get("judge_calls"))
        if calls is not None:
            total_calls += int(calls)
        result_usage = result.get("usage")
        if isinstance(result_usage, Mapping):
            _merge_usage(usage, result_usage)
        warnings = result.get("warnings")
        if isinstance(warnings, list):
            warning_count += len(warnings)
    ok_scores = [
        int(result["score"]) for result in results
        if result.get("status") == EvalStatus.OK and _number(result.get("score"))
    ]
    summary = {
        "count": len(results),
        "ok": status_counts.get(EvalStatus.OK.value, 0),
        "status_counts": status_counts,
        "avg_score": round(sum(ok_scores) / len(ok_scores), 1) if ok_scores else None,
        "judge_calls": total_calls,
        "usage": usage,
        "warnings": warning_count,
        "elapsed_s": round(elapsed_s, 2),
    }
    return {
        "rubric_version": rubric_version,
        "generated_at": _now(),
        "summary": summary,
        "histogram": histogram,
        "results": [dict(result) for result in results],
    }


def render_report(aggregate: Mapping[str, Any]) -> str:
    rubric = aggregate.get("rubric_version")
    summary = aggregate.get("summary")
    summary_map: Mapping[str, Any] = summary if isinstance(summary, Mapping) else {}
    lines = [
        f"# EDU-METER report — {rubric}",
        "",
        f"Generated {aggregate.get('generated_at')} · {summary_map.get('count', 0)} videos · "
        f"ok {summary_map.get('ok', 0)} · avg score {summary_map.get('avg_score')} · "
        f"calls {summary_map.get('judge_calls', 0)} · {summary_map.get('elapsed_s', 0)}s",
        "",
        "## Histogram",
        "",
        "| Meter | Videos |",
        "|---|---|",
    ]
    histogram = aggregate.get("histogram")
    histogram_map: Mapping[str, Any] = histogram if isinstance(histogram, Mapping) else {}
    for meter in METER_ORDER:
        lines.append(f"| {meter} | {histogram_map.get(meter, 0)} |")
    raw_results = aggregate.get("results")
    results: list[Mapping[str, Any]] = [item for item in raw_results if isinstance(item, Mapping)] if isinstance(raw_results, list) else []
    top = sorted(
        [item for item in results if item.get("status") == EvalStatus.OK],
        key=lambda item: int(item.get("score") or 0), reverse=True)[:10]
    lines += ["", "## Top videos", "", "| Video | Meter | Score |", "|---|---|---|"]
    for item in top:
        lines.append(f"| {item.get('vid')} | {item.get('edu_meter')} | {item.get('score')} |")
    issue_counts: dict[str, int] = {}
    for item in results:
        issues = item.get("issues")
        if isinstance(issues, list):
            for issue in issues:
                text = str(issue)
                issue_counts[text] = issue_counts.get(text, 0) + 1
    lines += ["", "## Common issues", ""]
    if issue_counts:
        for text, count in sorted(issue_counts.items(), key=lambda pair: (-pair[1], pair[0]))[:10]:
            lines.append(f"- {count}× {text}")
    else:
        lines.append("- none")
    lines += [
        "",
        "## All videos",
        "",
        "| Video | Status | Meter | Score | C | I | U | Cov | Calls | s | Warnings |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for item in results:
        subscores_raw = item.get("subscores")
        subscores: Mapping[str, Any] = subscores_raw if isinstance(subscores_raw, Mapping) else {}
        score = item.get("score")
        meter = item.get("edu_meter") or "-"
        seconds = round(int(item.get("runtime_ms") or 0) / 1000, 1) if _number(item.get("runtime_ms")) else 0.0
        warnings_raw = item.get("warnings")
        warning_len = len(warnings_raw) if isinstance(warnings_raw, list) else 0
        lines.append(
            f"| {item.get('vid')} | {item.get('status')} | {meter} | "
            f"{score if score is not None else '-'} | {subscores.get('correctness', '-')} | "
            f"{subscores.get('interactivity', '-')} | {subscores.get('usefulness', '-')} | "
            f"{subscores.get('coverage', '-')} | {item.get('judge_calls', 0)} | {seconds} | "
            f"{warning_len} |")
    return "\n".join(lines) + "\n"


def _print_summary(aggregate: Mapping[str, Any]) -> None:
    results_raw = aggregate.get("results")
    results: list[Mapping[str, Any]] = [item for item in results_raw if isinstance(item, Mapping)] if isinstance(results_raw, list) else []
    print(f"{'vid':<12} {'meter':<5} {'score':<5} {'C/I/U/Cov':<11} {'calls':<5} {'sec':>5}")
    for item in results:
        subscores_raw = item.get("subscores")
        subscores: Mapping[str, Any] = subscores_raw if isinstance(subscores_raw, Mapping) else {}
        score = item.get("score")
        meter = str(item.get("edu_meter") or "-")
        comp = f"{subscores.get('correctness', 0)}/{subscores.get('interactivity', 0)}/{subscores.get('usefulness', 0)}/{subscores.get('coverage', 0)}"
        secs = int(item.get("runtime_ms") or 0) / 1000 if _number(item.get("runtime_ms")) else 0.0
        print(f"{str(item.get('vid')):<12} {meter:<5} {str(score if score is not None else '-'):<5} "
              f"{comp:<11} {str(item.get('judge_calls', 0)):<5} {secs:>5.1f}")
        warnings = item.get("warnings")
        if isinstance(warnings, list):
            for warning in warnings:
                print(f"  warning {item.get('vid')}: {warning}")
    histogram = aggregate.get("histogram")
    histogram_map: Mapping[str, Any] = histogram if isinstance(histogram, Mapping) else {}
    print("histogram: " + " ".join(f"{meter}={histogram_map.get(meter, 0)}" for meter in METER_ORDER))
    summary = aggregate.get("summary")
    summary_map: Mapping[str, Any] = summary if isinstance(summary, Mapping) else {}
    usage = summary_map.get("usage")
    usage_map: Mapping[str, Any] = usage if isinstance(usage, Mapping) else {}
    print(f"total: {summary_map.get('count', 0)} videos, {summary_map.get('elapsed_s', 0)}s, "
          f"calls={summary_map.get('judge_calls', 0)}, tokens={usage_map.get('total_tokens', 0)} "
          f"(prompt={usage_map.get('prompt_tokens', 0)}, completion={usage_map.get('completion_tokens', 0)}), "
          f"cost_usd={usage_map.get('cost_usd', 0.0)}")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m agent.quality",
                                     description="EDU-METER quality scorer")
    sub = parser.add_subparsers(dest="command", required=True)
    score_parser = sub.add_parser("score", help="score one video and print JSON")
    score_parser.add_argument("--video", required=True)
    score_parser.add_argument("--rubric", default=RUBRIC_VERSION)
    score_parser.add_argument("--force", action="store_true")
    score_parser.add_argument("--fetch-transcripts", action="store_true")
    score_parser.add_argument("--sample-limit", type=int, default=None)
    run_parser = sub.add_parser("run", help="score a batch of videos")
    source = run_parser.add_mutually_exclusive_group()
    source.add_argument("--manifest", type=Path)
    source.add_argument("--dev-set", action="store_true")
    source.add_argument("--all-analyzed", action="store_true")
    run_parser.add_argument("--rubric", default=RUBRIC_VERSION)
    run_parser.add_argument("--concurrency", type=int, default=1)
    run_parser.add_argument("--resume", action="store_true")
    run_parser.add_argument("--force", action="store_true")
    run_parser.add_argument("--out", type=Path, default=Path("data/evals/backlog-v1.json"))
    run_parser.add_argument("--report", type=Path, default=Path("data/evals/backlog-v1.md"))
    run_parser.add_argument("--fetch-transcripts", action="store_true")
    run_parser.add_argument("--write-db", action="store_true")
    run_parser.add_argument("--sample-limit", type=int, default=None)
    args = parser.parse_args(list(argv) if argv is not None else None)
    db.load_env()
    if args.rubric != RUBRIC_VERSION:
        print(f"unsupported rubric: {args.rubric}", file=sys.stderr)
        return 2

    if args.command == "score":
        result = score_video(args.video, data_dir=DATA_DIR, write_db=False,
                             cache_dir=default_cache_dir(), force=args.force,
                             sample_limit=args.sample_limit,
                             fetch_transcripts=args.fetch_transcripts)
        print(json.dumps(result, indent=2, sort_keys=True, default=str))
        return 0 if result.get("status") == EvalStatus.OK else 1

    started = time.perf_counter()
    if args.manifest is not None:
        video_ids = _read_manifest_ids(args.manifest)
    elif args.dev_set:
        video_ids = _read_manifest_ids(DEV_SET_PATH)
    else:
        video_ids = _query_all_analyzed()
    results = run_batch(
        video_ids,
        rubric_version=args.rubric,
        concurrency=args.concurrency,
        resume=args.resume,
        force=args.force,
        fetch_transcripts=args.fetch_transcripts,
        write_db=args.write_db,
        sample_limit=args.sample_limit,
        cache_dir=default_cache_dir(),
    )
    elapsed = time.perf_counter() - started
    aggregate = aggregate_results(results, elapsed, args.rubric)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(aggregate, indent=2, sort_keys=True, default=str))
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(render_report(aggregate))
    _print_summary(aggregate)
    print(f"wrote {args.out} and {args.report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
