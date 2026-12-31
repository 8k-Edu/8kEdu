"""Versioned widget-spec contracts and analysis input readiness diagnostics."""
from __future__ import annotations

import ast
import json
import math
import os
import tempfile
from enum import StrEnum
from pathlib import Path
from typing import Any, TypeGuard, TypedDict, cast

SCHEMA_VERSION = "widget-spec-v2"


class WidgetKind(StrEnum):
    MATRIX_MUL = "matrix_mul"
    ATTENTION = "attention"
    SOFTMAX = "softmax"
    FUNCTION_PLOT = "function_plot"
    NOTEBOOK = "notebook"
    SPREADSHEET = "spreadsheet"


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


def _is_identifier(value: str) -> bool:
    return value.isidentifier()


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


def _validate_matrix_value(
    value: Any, field_name: str, index: int | None, diagnostics: list[Diagnostic],
) -> list[list[float]] | None:
    if not isinstance(value, list) or not value:
        diagnostics.append(make_diagnostic(
            "invalid_matrix", f"'{field_name}' must be a non-empty 2D number array",
            widget_index=index, field=field_name))
        return None
    rows: list[list[float]] = []
    width: int | None = None
    for row_index, row in enumerate(value):
        if not isinstance(row, list) or not row:
            diagnostics.append(make_diagnostic(
                "invalid_matrix", f"'{field_name}[{row_index}]' must be a non-empty row",
                widget_index=index, field=field_name,
                evidence={"row": row_index}))
            return None
        if width is None:
            width = len(row)
        elif len(row) != width:
            diagnostics.append(make_diagnostic(
                "invalid_matrix", f"'{field_name}' has ragged rows",
                widget_index=index, field=field_name,
                evidence={"row": row_index, "expected_width": width, "width": len(row)}))
            return None
        numbers: list[float] = []
        for column, item in enumerate(row):
            if not is_finite_number(item):
                diagnostics.append(make_diagnostic(
                    "invalid_matrix", f"'{field_name}[{row_index}][{column}]' must be a finite number",
                    widget_index=index, field=field_name,
                    evidence={"row": row_index, "column": column}))
                return None
            numbers.append(float(item))
        rows.append(numbers)
    return rows


def _validate_sliders(
    params: dict[str, Any], index: int | None, diagnostics: list[Diagnostic],
) -> None:
    if "sliders" not in params:
        return
    sliders = params.get("sliders")
    if not isinstance(sliders, list):
        diagnostics.append(make_diagnostic(
            "invalid_field", "'sliders' must be an array", widget_index=index,
            field="sliders"))
        return
    names: set[str] = set()
    for slider_index, slider in enumerate(sliders):
        if isinstance(slider, str):
            name = slider
            if not _is_identifier(name):
                diagnostics.append(make_diagnostic(
                    "invalid_field", f"slider '{name}' is not a valid identifier",
                    widget_index=index, field="sliders",
                    evidence={"slider_index": slider_index, "name": name}))
            elif name in names:
                diagnostics.append(make_diagnostic(
                    "invalid_field", f"duplicate slider name '{name}'", widget_index=index,
                    field="sliders", control=name,
                    evidence={"slider_index": slider_index}))
            else:
                names.add(name)
            continue
        if not isinstance(slider, dict):
            diagnostics.append(make_diagnostic(
                "invalid_field", "each slider must be a name or object", widget_index=index,
                field="sliders", evidence={"slider_index": slider_index}))
            continue
        name = slider.get("name")
        if not isinstance(name, str) or not _is_identifier(name):
            diagnostics.append(make_diagnostic(
                "invalid_field", "slider 'name' must be a valid identifier",
                widget_index=index, field="sliders",
                evidence={"slider_index": slider_index}))
            continue
        if name in names:
            diagnostics.append(make_diagnostic(
                "invalid_field", f"duplicate slider name '{name}'", widget_index=index,
                field="sliders", control=name,
                evidence={"slider_index": slider_index}))
        names.add(name)
        slider_map = cast(dict[str, Any], slider)
        for key in ("min", "max", "value", "step"):
            if key in slider_map and not is_finite_number(slider_map.get(key)):
                diagnostics.append(make_diagnostic(
                    "invalid_field", f"slider '{name}' has non-numeric '{key}'",
                    widget_index=index, field="sliders", control=name,
                    evidence={"slider_index": slider_index, "key": key}))
        step_value = slider_map.get("step")
        if "step" in slider_map and is_finite_number(step_value) and float(step_value) <= 0:
            diagnostics.append(make_diagnostic(
                "invalid_field", f"slider '{name}' step must be positive", widget_index=index,
                field="sliders", control=name, evidence={"key": "step"}))
        low = slider_map.get("min")
        high = slider_map.get("max")
        value = slider_map.get("value")
        if is_finite_number(low) and is_finite_number(high) and float(low) > float(high):
            diagnostics.append(make_diagnostic(
                "invalid_field", f"slider '{name}' min exceeds max", widget_index=index,
                field="sliders", control=name, evidence={"min": low, "max": high}))
        if is_finite_number(value):
            if is_finite_number(low) and float(value) < float(low):
                diagnostics.append(make_diagnostic(
                    "invalid_field", f"slider '{name}' value is below min", widget_index=index,
                    field="sliders", control=name, evidence={"value": value, "min": low}))
            if is_finite_number(high) and float(value) > float(high):
                diagnostics.append(make_diagnostic(
                    "invalid_field", f"slider '{name}' value is above max", widget_index=index,
                    field="sliders", control=name, evidence={"value": value, "max": high}))


def _validate_matrix_mul(
    params: dict[str, Any], index: int | None, diagnostics: list[Diagnostic],
) -> None:
    a = _validate_matrix_value(params.get("a"), "a", index, diagnostics)
    b = _validate_matrix_value(params.get("b"), "b", index, diagnostics)
    if a is not None and b is not None and len(a[0]) != len(b):
        diagnostics.append(make_diagnostic(
            "invalid_matrix", "matrix_mul inner dimensions do not match", widget_index=index,
            field="params", evidence={"a_columns": len(a[0]), "b_rows": len(b)}))


def _validate_attention(
    params: dict[str, Any], index: int | None, diagnostics: list[Diagnostic],
) -> None:
    q = _validate_matrix_value(params.get("q"), "q", index, diagnostics)
    k = _validate_matrix_value(params.get("k"), "k", index, diagnostics)
    if q is not None and k is not None and len(q[0]) != len(k[0]):
        diagnostics.append(make_diagnostic(
            "invalid_matrix", "attention query/key dimensions do not match", widget_index=index,
            field="params", evidence={"q_columns": len(q[0]), "k_columns": len(k[0])}))
    if "v" in params:
        v = _validate_matrix_value(params.get("v"), "v", index, diagnostics)
        if v is not None and k is not None and len(v) != len(k):
            diagnostics.append(make_diagnostic(
                "invalid_matrix", "attention value rows must match key rows", widget_index=index,
                field="v", evidence={"v_rows": len(v), "k_rows": len(k)}))


def _validate_softmax(
    params: dict[str, Any], index: int | None, diagnostics: list[Diagnostic],
) -> None:
    logits = params.get("logits")
    if not isinstance(logits, list) or len(logits) < 2:
        diagnostics.append(make_diagnostic(
            "invalid_field", "'logits' must be an array of at least 2 numbers",
            widget_index=index, field="logits"))
    else:
        for position, value in enumerate(logits):
            if not is_finite_number(value):
                diagnostics.append(make_diagnostic(
                    "invalid_field", "'logits' must contain only finite numbers",
                    widget_index=index, field="logits", evidence={"index": position}))
                break
    if "temperature" in params:
        temperature = params.get("temperature")
        if not is_finite_number(temperature) or float(temperature) <= 0:
            diagnostics.append(make_diagnostic(
                "invalid_field", "'temperature' must be a finite number greater than 0",
                widget_index=index, field="temperature"))


def _validate_function_plot(
    params: dict[str, Any], index: int | None, diagnostics: list[Diagnostic],
) -> None:
    expr = params.get("expr")
    if not isinstance(expr, str) or not expr.strip():
        diagnostics.append(make_diagnostic(
            "invalid_field", "'expr' must be a non-empty string", widget_index=index,
            field="expr"))
    _validate_sliders(params, index, diagnostics)


def _validate_notebook(
    params: dict[str, Any], index: int | None, diagnostics: list[Diagnostic],
) -> None:
    cells = params.get("cells")
    if not isinstance(cells, list) or not cells:
        diagnostics.append(make_diagnostic(
            "invalid_field", "'cells' must be a non-empty array of Python source strings",
            widget_index=index, field="cells"))
    else:
        for cell_index, cell in enumerate(cells):
            if not isinstance(cell, str) or not cell.strip():
                diagnostics.append(make_diagnostic(
                    "invalid_field", "each notebook cell must be a non-empty string",
                    widget_index=index, field="cells", evidence={"cell_index": cell_index}))
                continue
            try:
                ast.parse(cell)
            except (SyntaxError, TypeError, ValueError) as error:
                diagnostics.append(make_diagnostic(
                    "invalid_cell_syntax", f"notebook cell {cell_index} has invalid syntax",
                    widget_index=index, field="cells",
                    evidence={"cell_index": cell_index, "error": str(error)[:200]}))
    if "cell_titles" in params:
        titles = params.get("cell_titles")
        if not isinstance(titles, list):
            diagnostics.append(make_diagnostic(
                "invalid_field", "'cell_titles' must be an array of non-empty strings",
                widget_index=index, field="cell_titles"))
        else:
            for title_index, title in enumerate(titles):
                if not isinstance(title, str) or not title.strip():
                    diagnostics.append(make_diagnostic(
                        "invalid_field", "each notebook cell title must be a non-empty string",
                        widget_index=index, field="cell_titles",
                        evidence={"title_index": title_index}))
            if isinstance(cells, list) and len(titles) != len(cells):
                diagnostics.append(make_diagnostic(
                    "invalid_field", "'cell_titles' length must match 'cells' length",
                    widget_index=index, field="cell_titles",
                    evidence={"cells": len(cells), "cell_titles": len(titles)}))
    _validate_sliders(params, index, diagnostics)


def _validate_spreadsheet(
    params: dict[str, Any], index: int | None, diagnostics: list[Diagnostic],
) -> None:
    cells = params.get("cells")
    if not isinstance(cells, list) or not cells:
        diagnostics.append(make_diagnostic(
            "invalid_field", "'cells' must be a non-empty 2D array", widget_index=index,
            field="cells"))
        cells = None
    if isinstance(cells, list):
        for row_index, row in enumerate(cells):
            if not isinstance(row, list) or not row:
                diagnostics.append(make_diagnostic(
                    "invalid_field", "each spreadsheet row must be a non-empty array",
                    widget_index=index, field="cells", evidence={"row": row_index}))
                cells = None
                break
            for column, value in enumerate(row):
                if not (value is None or isinstance(value, (str, bool, int, float))):
                    diagnostics.append(make_diagnostic(
                        "invalid_field", "spreadsheet cells must be scalar values",
                        widget_index=index, field="cells",
                        evidence={"row": row_index, "column": column}))
                    cells = None
                    break
                if isinstance(value, float) and not math.isfinite(value):
                    diagnostics.append(make_diagnostic(
                        "invalid_field", "spreadsheet numbers must be finite",
                        widget_index=index, field="cells",
                        evidence={"row": row_index, "column": column}))
                    cells = None
                    break
            if cells is None:
                break
    if "features" in params:
        features = params.get("features")
        if not isinstance(features, list):
            diagnostics.append(make_diagnostic(
                "invalid_field", "'features' must be an array of feature names",
                widget_index=index, field="features"))
        else:
            for feature in features:
                if not isinstance(feature, str) or feature not in SPREADSHEET_FEATURES:
                    diagnostics.append(make_diagnostic(
                        "invalid_feature", f"unknown spreadsheet feature {feature!r}",
                        widget_index=index, field="features", evidence={"feature": feature}))
    if "highlight" in params:
        highlight = params.get("highlight")
        if not isinstance(highlight, dict):
            diagnostics.append(make_diagnostic(
                "invalid_field", "'highlight' must be an object with row and col",
                widget_index=index, field="highlight"))
        else:
            row = highlight.get("row")
            col = highlight.get("col")
            if not isinstance(row, int) or isinstance(row, bool) or row < 0:
                diagnostics.append(make_diagnostic(
                    "invalid_field", "'highlight.row' must be a non-negative integer",
                    widget_index=index, field="highlight"))
            if not isinstance(col, int) or isinstance(col, bool) or col < 0:
                diagnostics.append(make_diagnostic(
                    "invalid_field", "'highlight.col' must be a non-negative integer",
                    widget_index=index, field="highlight"))
            if (isinstance(cells, list) and isinstance(row, int) and not isinstance(row, bool)
                    and isinstance(col, int) and not isinstance(col, bool)
                    and 0 <= row < len(cells) and isinstance(cells[row], list)
                    and 0 <= col < len(cells[row])):
                pass
            elif isinstance(cells, list) and isinstance(row, int) and isinstance(col, int):
                diagnostics.append(make_diagnostic(
                    "invalid_field", "'highlight' is outside the spreadsheet grid",
                    widget_index=index, field="highlight",
                    evidence={"row": row, "col": col}))


def validate_params(
    kind: str, params: Any, *, index: int | None = None,
) -> list[Diagnostic]:
    diagnostics: list[Diagnostic] = []
    if not isinstance(params, dict):
        diagnostics.append(make_diagnostic(
            "invalid_field", "'params' must be an object", widget_index=index, field="params"))
        return diagnostics
    if not params:
        diagnostics.append(make_diagnostic(
            "invalid_field", "'params' must not be empty", widget_index=index, field="params"))
        return diagnostics
    known: dict[str, set[str]] = {
        WidgetKind.MATRIX_MUL: {"a", "b"},
        WidgetKind.ATTENTION: {"q", "k", "v"},
        WidgetKind.SOFTMAX: {"logits", "temperature"},
        WidgetKind.FUNCTION_PLOT: {"expr", "sliders", "x_min", "x_max"},
        WidgetKind.NOTEBOOK: {"cells", "sliders", "cell_titles"},
        WidgetKind.SPREADSHEET: {"cells", "features", "highlight"},
    }
    for key in params:
        if key not in known.get(kind, set()):
            diagnostics.append(make_diagnostic(
                "unknown_field", f"unknown param '{key}' for widget '{kind}'",
                severity="warning", widget_index=index, field=str(key)))
    if kind == WidgetKind.MATRIX_MUL:
        _validate_matrix_mul(params, index, diagnostics)
    elif kind == WidgetKind.ATTENTION:
        _validate_attention(params, index, diagnostics)
    elif kind == WidgetKind.SOFTMAX:
        _validate_softmax(params, index, diagnostics)
    elif kind == WidgetKind.FUNCTION_PLOT:
        _validate_function_plot(params, index, diagnostics)
    elif kind == WidgetKind.NOTEBOOK:
        _validate_notebook(params, index, diagnostics)
    elif kind == WidgetKind.SPREADSHEET:
        _validate_spreadsheet(params, index, diagnostics)
    else:
        diagnostics.append(make_diagnostic(
            "unknown_widget", f"unknown widget kind {kind!r}", widget_index=index,
            field="widget"))
    return diagnostics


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


def _load_json(path: Path) -> tuple[Any, str | None]:
    try:
        return json.loads(path.read_text()), None
    except FileNotFoundError:
        return None, "missing"
    except (OSError, ValueError) as error:
        return None, str(error)[:200]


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


def _cue_diagnostics(cues: Any, diagnostics: list[Diagnostic]) -> list[dict[str, Any]]:
    if not isinstance(cues, list):
        diagnostics.append(make_diagnostic(
            "invalid_transcript", "transcript.json must be a list of cues", field="transcript"))
        return []
    valid: list[dict[str, Any]] = []
    previous_start: float | None = None
    out_of_order = False
    for cue_index, cue in enumerate(cues):
        if not isinstance(cue, dict):
            diagnostics.append(make_diagnostic(
                "invalid_transcript_cue", "transcript cue must be an object",
                field="transcript", evidence={"cue_index": cue_index}))
            continue
        start = cue.get("start")
        end = cue.get("end")
        text = cue.get("text")
        if (not is_finite_number(start) or not is_finite_number(end)
                or not isinstance(text, str) or not text.strip()):
            diagnostics.append(make_diagnostic(
                "invalid_transcript_cue",
                "transcript cue requires finite start/end and non-empty text",
                field="transcript", evidence={"cue_index": cue_index}))
            continue
        start_value = float(start)
        end_value = float(end)
        if start_value < 0 or end_value < start_value:
            diagnostics.append(make_diagnostic(
                "invalid_transcript_cue",
                "transcript cue timestamps must satisfy 0 <= start <= end",
                field="transcript", evidence={"cue_index": cue_index}))
            continue
        if previous_start is not None and start_value < previous_start - 0.01:
            out_of_order = True
        previous_start = start_value
        valid.append({"start": start_value, "end": end_value, "text": text})
    if cues and not valid:
        diagnostics.append(make_diagnostic(
            "missing_transcript", "transcript has no valid cues", field="transcript"))
    if out_of_order and valid:
        diagnostics.append(make_diagnostic(
            "transcript_out_of_order", "transcript cue starts are not monotonic",
            severity="warning", field="transcript"))
    return valid


def _derive_duration(
    valid_cues: list[dict[str, Any]], frames: Any, chapters: Any,
) -> float | None:
    ends: list[float] = []
    for cue in valid_cues:
        ends.append(float(cue["end"]))
    if isinstance(frames, list):
        for row in frames:
            if isinstance(row, dict) and is_finite_number(row.get("time")):
                ends.append(float(row["time"]))
    if isinstance(chapters, list):
        for row in chapters:
            if not isinstance(row, dict):
                continue
            value = row.get("end")
            if not is_finite_number(value):
                value = row.get("start")
            if is_finite_number(value):
                ends.append(float(value))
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
    raw_transcript, transcript_error = _load_json(transcript_path)
    valid_cues: list[dict[str, Any]] = []
    if transcript_error == "missing":
        diagnostics.append(make_diagnostic(
            "missing_transcript", "transcript.json is missing", field="transcript"))
    elif transcript_error is not None:
        diagnostics.append(make_diagnostic(
            "corrupt_transcript", f"transcript.json is unreadable: {transcript_error}",
            field="transcript", evidence={"error": transcript_error}))
    elif isinstance(raw_transcript, list):
        valid_cues = _cue_diagnostics(raw_transcript, diagnostics)
        if not raw_transcript:
            diagnostics.append(make_diagnostic(
                "missing_transcript", "transcript.json has no cues", field="transcript"))
    else:
        _cue_diagnostics(raw_transcript, diagnostics)
        diagnostics.append(make_diagnostic(
            "invalid_transcript", "transcript.json must be a list of cues", field="transcript"))

    metadata_path = video_dir / "metadata.json"
    raw_metadata, metadata_error = _load_json(metadata_path)
    duration: float | None = None
    if metadata_error is None and isinstance(raw_metadata, dict):
        meta_duration = raw_metadata.get("duration")
        if is_finite_number(meta_duration) and float(meta_duration) > 0:
            duration = float(meta_duration)
        elif "duration" in raw_metadata:
            diagnostics.append(make_diagnostic(
                "invalid_duration_metadata", "metadata.json duration must be positive",
                severity="warning", field="metadata"))
    elif metadata_error not in (None, "missing"):
        diagnostics.append(make_diagnostic(
            "corrupt_metadata", f"metadata.json is unreadable: {metadata_error}",
            severity="warning", field="metadata"))

    raw_chapters, _chapter_error = _load_json(video_dir / "chapters.json")

    raw_frames, frames_error = _load_json(video_dir / "frames.json")
    frames: list[dict[str, Any]] = []
    if frames_error == "missing":
        diagnostics.append(make_diagnostic(
            "missing_frames", "frames.json is missing", field="frames"))
    elif frames_error is not None:
        diagnostics.append(make_diagnostic(
            "corrupt_frames", f"frames.json is unreadable: {frames_error}", field="frames"))
    elif not isinstance(raw_frames, list):
        diagnostics.append(make_diagnostic(
            "invalid_frames", "frames.json must be a list of frame entries", field="frames"))
    else:
        for frame_index, row in enumerate(raw_frames):
            if not isinstance(row, dict):
                diagnostics.append(make_diagnostic(
                    "invalid_frame_entry",
                    "frame entry requires finite time >= 0 and a file name",
                    field="frames", evidence={"frame_index": frame_index}))
                continue
            row_map = cast(dict[str, Any], row)
            row_time = row_map.get("time")
            row_file = row_map.get("file")
            if (not is_finite_number(row_time) or float(row_time) < 0
                    or not isinstance(row_file, str) or not row_file.strip()):
                diagnostics.append(make_diagnostic(
                    "invalid_frame_entry",
                    "frame entry requires finite time >= 0 and a file name",
                    field="frames", evidence={"frame_index": frame_index}))
                continue
            frames.append({"time": float(row_time), "file": row_file.strip()})
        if not raw_frames:
            diagnostics.append(make_diagnostic(
                "missing_frames", "frames.json has no frames", field="frames"))

    if duration is None:
        duration = _derive_duration(valid_cues, frames, raw_chapters)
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
    metadata_path = video_dir / "metadata.json"
    metadata: dict[str, Any] = {}
    if metadata_path.is_file():
        try:
            loaded = json.loads(metadata_path.read_text())
            if isinstance(loaded, dict):
                metadata = loaded
        except (OSError, ValueError):
            metadata = {}
    existing = metadata.get("duration")
    if duration is not None and (not is_finite_number(existing) or float(existing) <= 0):
        metadata["duration"] = round(float(duration), 3)
        metadata["duration_source"] = duration_source or DurationSource.DERIVED
    elif "duration" in metadata and "duration_source" not in metadata and duration_source:
        metadata["duration_source"] = duration_source
    if transcript_source:
        metadata["transcript_source"] = transcript_source
    if frames_source:
        metadata["frames_source"] = frames_source
    metadata["contract_version"] = SCHEMA_VERSION
    temp = metadata_path.with_name(f".{metadata_path.name}.{os.getpid()}.tmp")
    try:
        temp.write_text(json.dumps(metadata, indent=1, sort_keys=True))
        os.replace(temp, metadata_path)
    except OSError:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass
        return None
    return metadata_path
