"""Deterministic verification of widget specs: contracts, stubs, controls, numerics, grounding."""
from __future__ import annotations

import ast
import json
import math
import os
import re
import subprocess
import sys
from collections.abc import Mapping, Sequence
from typing import Any, cast

from agent.contracts import (
    Diagnostic,
    FRAME_TIME_TOLERANCE_S,
    dedupe_diagnostics,
    is_finite_number,
    make_diagnostic,
    validate_spec,
)

NOTEBOOK_TIMEOUT_ENV = "KEDU_NOTEBOOK_TIMEOUT_S"
DEFAULT_NOTEBOOK_TIMEOUT_S = 8.0
TRANSCRIPT_RADIUS_S = 45.0

_MATH_FUNCTIONS = {
    "abs": "fabs", "acos": "acos", "asin": "asin", "atan": "atan", "atan2": "atan2",
    "ceil": "ceil", "cos": "cos", "exp": "exp", "floor": "floor", "log": "log",
    "max": "max", "min": "min", "pow": "pow", "round": "round", "sin": "sin",
    "sqrt": "sqrt", "tan": "tan", "tanh": "tanh", "trunc": "trunc",
}
_MATH_CONSTANTS = {"PI": "math.pi", "E": "math.e", "LN2": "math.log(2)",
                   "LN10": "math.log(10)", "SQRT2": "math.sqrt(2)"}
_JS_LITERALS = {"true", "false", "null", "Infinity", "NaN"}
_NUMBER_RE = re.compile(r"(?<![\w.])(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d+))?(?![\w])")
_IDENT_RE = re.compile(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*")
_TODO_RE = re.compile(r"(?im)#.*\b(?:todo|fixme|placeholder|xxx)\b|\bnot implemented\b")
_OUTPUT_ATTRS = {
    "show", "plot", "imshow", "scatter", "bar", "barh", "hist", "plot_surface",
    "savefig", "display", "pcolormesh", "contour", "contourf", "matshow",
}
_PLOT_ATTRS = {
    "figure", "subplots", "subplot", "plot", "imshow", "scatter", "bar", "barh",
    "hist", "plot_surface", "show", "pcolormesh", "contour", "contourf", "matshow",
}
_NONFINITE_RE = re.compile(r"(?<![\w.])(?:nan|inf|-inf)(?![\w.])", re.IGNORECASE)

NOTEBOOK_RUNNER = "\n".join([
    "import contextlib, hashlib, io, json, math, sys",
    "payload = json.load(sys.stdin)",
    "cells = payload['cells']",
    "sliders = payload['sliders']",
    "slider_names = {s['name'] for s in sliders}",
    "def summarize(value):",
    "    if isinstance(value, bool):",
    "        return value",
    "    if isinstance(value, (int, float)):",
    "        if isinstance(value, float) and not math.isfinite(value):",
    "            return 'nonfinite'",
    "        return value",
    "    if isinstance(value, str):",
    "        return value[:200]",
    "    if callable(value) or type(value).__name__ == 'module':",
    "        return None",
    "    tolist = getattr(value, 'tolist', None)",
    "    if callable(tolist):",
    "        try:",
    "            blob = json.dumps(tolist(), default=str)",
    "        except Exception:",
    "            return None",
    "        return {'shape_repr': len(blob), 'digest': hashlib.sha256(blob.encode()).hexdigest()[:16]}",
    "    return None",
    "def run(overrides):",
    "    namespace = {'__name__': '__main__', 'dark_mode': True}",
    "    for slider in sliders:",
    "        namespace[slider['name']] = overrides.get(slider['name'], slider['value'])",
    "    plt = None",
    "    try:",
    "        import matplotlib",
    "        matplotlib.use('Agg')",
    "        import matplotlib.pyplot as plt_module",
    "        plt = plt_module",
    "        plt.show = lambda *args, **kwargs: None",
    "    except Exception:",
    "        plt = None",
    "    captured = io.StringIO()",
    "    error = None",
    "    with contextlib.redirect_stdout(captured):",
    "        try:",
    "            for index, cell in enumerate(cells):",
    "                exec(compile(cell, f'<cell {index}>', 'exec'), namespace)",
    "        except BaseException as exc:",
    "            error = f'{type(exc).__name__}: {str(exc)[:300]}'",
    "    figures = []",
    "    if plt is not None:",
    "        try:",
    "            for number in plt.get_fignums():",
    "                figure = plt.figure(number)",
    "                buffer = io.BytesIO()",
    "                figure.savefig(buffer, format='png', bbox_inches='tight')",
    "                figures.append(hashlib.sha256(buffer.getvalue()).hexdigest()[:16])",
    "            plt.close('all')",
    "        except Exception as exc:",
    "            if error is None:",
    "                error = f'figure: {type(exc).__name__}: {str(exc)[:200]}'",
    "    values = {}",
    "    for key, value in namespace.items():",
    "        if key.startswith('__') or key in slider_names or key == 'dark_mode':",
    "            continue",
    "        summary = summarize(value)",
    "        if summary is not None:",
    "            values[key] = summary",
    "    return {'stdout': captured.getvalue()[-4000:], 'figures': figures,",
    "            'error': error, 'values': values}",
    "scenarios = {'__baseline__': {}}",
    "for slider in sliders:",
    "    low, high, value = slider['min'], slider['max'], slider['value']",
    "    alternate = high if value != high else low",
    "    if alternate == value and low != high:",
    "        alternate = low",
    "    if alternate != value:",
    "        scenarios[slider['name']] = {slider['name']: alternate}",
    "results = {name: run(overrides) for name, overrides in scenarios.items()}",
    "print('__KEDU_RESULT__' + json.dumps(results))",
])


def _diag(code: str, message: str, index: int | None, *, severity: str = "error",
          **extra: Any) -> Diagnostic:
    return make_diagnostic(code, message, severity=severity, widget_index=index, **extra)


def _text_window(transcript: Sequence[Mapping[str, Any]] | None, t: float | None,
                 radius: float = TRANSCRIPT_RADIUS_S) -> str | None:
    if transcript is None:
        return None
    if len(transcript) == 0:
        return ""
    if t is None:
        return ""
    parts: list[str] = []
    for cue in transcript:
        start = cue.get("start")
        end = cue.get("end", start)
        if not is_finite_number(start):
            continue
        if not is_finite_number(end):
            end = start
        start_value = float(start)
        end_value = float(end)
        if end_value >= t - radius and start_value <= t + radius:
            text = cue.get("text")
            if isinstance(text, str) and text.strip():
                parts.append(text.strip())
    return " ".join(parts)[:1500]


def _normalize_number(raw: str, decimal: str | None) -> str:
    try:
        value = float(raw.replace(",", "") + (("." + decimal) if decimal is not None and decimal != "" else ""))
    except ValueError:
        return raw
    return f"{value:.10g}"


def _number_tokens(text: str) -> set[str]:
    tokens: set[str] = set()
    for match in _NUMBER_RE.finditer(text):
        tokens.add(_normalize_number(match.group(1), match.group(2)))
    return tokens


def check_claim_grounding(
    spec: Mapping[str, Any], *, transcript: Sequence[Mapping[str, Any]] | None = None,
    index: int | None = None, radius: float = TRANSCRIPT_RADIUS_S,
    frame_text: str = "",
) -> list[Diagnostic]:
    diagnostics: list[Diagnostic] = []
    time_value = spec.get("time")
    t = float(time_value) if is_finite_number(time_value) else None
    window = _text_window(transcript, t, radius)
    if window is None or not window.strip():
        empty_transcript = transcript is None or len(transcript) == 0
        diagnostics.append(_diag(
            "claims_need_evidence",
            "transcript window is missing; widget claims cannot be grounded",
            index, severity="error" if empty_transcript else "warning",
            check="claim_grounding", evidence={"time": t}))
        return diagnostics
    evidence_text = window + " " + frame_text
    supported = _number_tokens(evidence_text)
    for field_name in ("title", "explanation"):
        value = spec.get(field_name)
        if not isinstance(value, str):
            continue
        for match in _NUMBER_RE.finditer(value):
            token = _normalize_number(match.group(1), match.group(2))
            if token not in supported:
                diagnostics.append(_diag(
                    "claim_ungrounded",
                    f"{field_name} mentions {match.group(0)!r} absent from the transcript window",
                    index, severity="warning", check="claim_grounding", field=field_name,
                    evidence={"value": match.group(0), "transcript_snippet": window[:240]}))
    return diagnostics


def _frame_time_map(
    frames: Sequence[Mapping[str, Any]] | Mapping[str, Any] | None,
) -> dict[str, float] | None:
    if frames is None:
        return None
    out: dict[str, float] = {}
    if isinstance(frames, Mapping):
        for name, value in frames.items():
            if isinstance(name, str) and is_finite_number(value):
                out[name] = float(value)
        return out
    for row in frames:
        name = row.get("file")
        value = row.get("time")
        if isinstance(name, str) and is_finite_number(value):
            out[name] = float(value)
    return out


def check_placement(
    spec: Mapping[str, Any], index: int | None = None, *,
    duration: float | None = None,
    frames: Sequence[Mapping[str, Any]] | Mapping[str, Any] | None = None,
    frame_bytes: Mapping[str, Any] | Sequence[str] | None = None,
    transcript: Sequence[Mapping[str, Any]] | None = None,
) -> list[Diagnostic]:
    diagnostics: list[Diagnostic] = []
    time_value = spec.get("time")
    t = float(time_value) if is_finite_number(time_value) else None
    if t is not None:
        if t < 0:
            diagnostics.append(_diag(
                "timestamp_out_of_range", "widget timestamp is negative", index,
                check="placement", field="time", evidence={"time": t}))
        if duration is not None and is_finite_number(duration) and t > float(duration) + 0.5:
            diagnostics.append(_diag(
                "timestamp_out_of_range", "widget timestamp exceeds video duration", index,
                check="placement", field="time",
                evidence={"time": t, "duration": float(duration)}))
    frame = spec.get("frame")
    frame_map = _frame_time_map(frames)
    if isinstance(frame, str) and frame:
        if frame_map is not None:
            if frame not in frame_map:
                diagnostics.append(_diag(
                    "unknown_frame", f"frame {frame!r} is not in the frames manifest", index,
                    check="placement", field="frame", evidence={"frame": frame}))
            elif t is not None and abs(frame_map[frame] - t) > FRAME_TIME_TOLERANCE_S:
                diagnostics.append(_diag(
                    "timestamp_frame_mismatch",
                    "widget timestamp does not match its frame timestamp", index,
                    check="placement", field="frame",
                    evidence={"time": t, "frame_time": frame_map[frame], "frame": frame}))
        if frame_bytes is not None:
            if isinstance(frame_bytes, Mapping):
                available = frame in frame_bytes and bool(frame_bytes.get(frame))
            else:
                available = frame in set(frame_bytes)
            if not available:
                diagnostics.append(_diag(
                    "missing_frame_bytes", f"frame image bytes unavailable for {frame!r}",
                    index, check="placement", field="frame", evidence={"frame": frame}))
    if transcript is not None and t is not None:
        window = _text_window(transcript, t)
        if window is None or not window.strip():
            diagnostics.append(_diag(
                "claims_need_evidence",
                "transcript window is missing around the widget timestamp", index,
                severity="error" if len(list(transcript)) == 0 else "warning",
                check="placement", field="time", evidence={"time": t}))
    return diagnostics


def _softmax(logits: Sequence[float], temperature: float = 1.0) -> list[float]:
    scaled = [float(value) / temperature for value in logits]
    peak = max(scaled)
    exps = [math.exp(value - peak) for value in scaled]
    total = sum(exps)
    return [value / total for value in exps] if total > 0 else [math.nan] * len(exps)


def _normalize_sliders(params: Mapping[str, Any]) -> list[dict[str, Any]]:
    raw = params.get("sliders")
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    for item in raw:
        if isinstance(item, str):
            out.append({"name": item, "min": -5.0, "max": 5.0, "value": 1.0})
            continue
        if not isinstance(item, Mapping):
            continue
        name = item.get("name")
        if not isinstance(name, str):
            continue
        low = item.get("min", -5.0)
        high = item.get("max", 5.0)
        value = item.get("value", low if is_finite_number(low) else 1.0)
        out.append({
            "name": name,
            "min": float(low) if is_finite_number(low) else -5.0,
            "max": float(high) if is_finite_number(high) else 5.0,
            "value": float(value) if is_finite_number(value) else 1.0,
        })
    return out


def _strip_lhs(expr: str) -> str:
    return re.sub(
        r"^\s*(?:[A-Za-z_]\w*\s*\(\s*x\s*\)|[A-Za-z_]\w*)\s*=\s*", "", expr.strip())


def _translate_expression(expr: str) -> str:
    text = _strip_lhs(expr)
    text = re.sub(r"\bMath\.([A-Za-z_]\w*)\b", lambda match: _math_replacement(match.group(1)), text)
    text = text.replace("^", "**")
    return text


def _math_replacement(name: str) -> str:
    if name in _MATH_CONSTANTS:
        return _MATH_CONSTANTS[name]
    target = _MATH_FUNCTIONS.get(name)
    if target is None:
        return f"__unsupported_math__.{name}"
    if target in ("fabs", "max", "min", "round"):
        return "abs" if target == "fabs" else target
    return f"math.{target}"


def _expression_identifiers(expr: str) -> tuple[set[str], list[str]]:
    text = _strip_lhs(expr)
    text = re.sub(r"\d+(?:\.\d*)?(?:[eE][-+]?\d+)?", "0", text)
    plain: set[str] = set()
    invalid: list[str] = []
    for token in _IDENT_RE.findall(text):
        if "." in token:
            head, _, tail = token.partition(".")
            if head == "Math" and (tail in _MATH_FUNCTIONS or tail in _MATH_CONSTANTS):
                continue
            invalid.append(token)
        elif token in _JS_LITERALS or token == "Math":
            continue
        else:
            plain.add(token)
    return plain, invalid


def _evaluate_expression(expr: str, sliders: Mapping[str, float], x: float) -> float:
    translated = _translate_expression(expr)
    code = compile(translated, "<function_plot>", "eval")
    env: dict[str, Any] = {
        "__builtins__": {}, "x": x, "math": math,
        "max": max, "min": min, "abs": abs, "round": round,
    }
    for name, value in sliders.items():
        env[name] = value
    try:
        result: Any = eval(code, env, env)
    except (ArithmeticError, OverflowError):
        return float("nan")
    except ValueError:
        return float("nan")
    if isinstance(result, bool) or not isinstance(result, (int, float)):
        raise ValueError("expression did not evaluate to a number")
    return float(result)


def _sample_expression(
    expr: str, sliders: Mapping[str, float], x_min: float, x_max: float,
) -> tuple[list[float], str | None]:
    values: list[float] = []
    count = 21
    span = x_max - x_min
    if span == 0:
        xs = [x_min]
    else:
        xs = [x_min + span * position / (count - 1) for position in range(count)]
    try:
        for x_value in xs:
            values.append(_evaluate_expression(expr, sliders, x_value))
    except Exception as error:
        return values, f"{type(error).__name__}: {str(error)[:200]}"
    return values, None


def _verify_softmax(params: Mapping[str, Any], index: int) -> list[Diagnostic]:
    diagnostics: list[Diagnostic] = []
    logits = params.get("logits")
    if not isinstance(logits, list) or len(logits) < 2:
        return diagnostics
    if not all(is_finite_number(value) for value in logits):
        return diagnostics
    temperature = params.get("temperature", 1.0)
    if not is_finite_number(temperature) or float(temperature) <= 0:
        return diagnostics
    values = [float(value) for value in logits]
    probs = _softmax(values, float(temperature))
    if not all(math.isfinite(value) for value in probs):
        diagnostics.append(_diag(
            "numeric_invariant", "softmax produced non-finite probabilities", index,
            check="softmax"))
    elif abs(sum(probs) - 1.0) > 1e-6 or any(value < -1e-9 or value > 1 + 1e-9 for value in probs):
        diagnostics.append(_diag(
            "numeric_invariant", "softmax probabilities do not sum to 1", index,
            check="softmax", evidence={"sum": sum(probs)}))
    if max(values) - min(values) <= 1e-12:
        diagnostics.append(_diag(
            "degenerate_values", "all logits are equal; softmax output is uniform", index,
            severity="warning", check="softmax"))
    return diagnostics


def _verify_attention(params: Mapping[str, Any], index: int) -> list[Diagnostic]:
    diagnostics: list[Diagnostic] = []
    q = params.get("q")
    k = params.get("k")
    if not (isinstance(q, list) and isinstance(k, list) and q and k):
        return diagnostics
    try:
        q_rows = [[float(v) for v in row] for row in q]
        k_rows = [[float(v) for v in row] for row in k]
        if not q_rows or not k_rows or len(q_rows[0]) != len(k_rows[0]):
            return diagnostics
        weights: list[list[float]] = []
        for query in q_rows:
            scores = [sum(a * b for a, b in zip(query, key)) for key in k_rows]
            row_weights = _softmax(scores)
            if not all(math.isfinite(value) for value in row_weights):
                diagnostics.append(_diag(
                    "numeric_invariant", "attention weights are non-finite", index,
                    check="attention"))
                return diagnostics
            if abs(sum(row_weights) - 1.0) > 1e-6:
                diagnostics.append(_diag(
                    "numeric_invariant", "attention weights do not sum to 1", index,
                    check="attention"))
                return diagnostics
            weights.append(row_weights)
        v = params.get("v")
        if isinstance(v, list) and v:
            v_rows = [[float(vv) for vv in row] for row in v]
            if len(v_rows) != len(k_rows):
                return diagnostics
            width = len(v_rows[0]) if v_rows else 0
            for row_weights in weights:
                for column in range(width):
                    value = sum(row_weights[r] * v_rows[r][column] for r in range(len(v_rows)))
                    if not math.isfinite(value):
                        diagnostics.append(_diag(
                            "numeric_invariant", "attention output is non-finite", index,
                            check="attention"))
                        return diagnostics
    except (TypeError, ValueError, IndexError):
        return diagnostics
    return diagnostics


def _verify_matrix_mul(params: Mapping[str, Any], index: int) -> list[Diagnostic]:
    diagnostics: list[Diagnostic] = []
    a = params.get("a")
    b = params.get("b")
    if not (isinstance(a, list) and isinstance(b, list) and a and b):
        return diagnostics
    try:
        a_rows = [[float(v) for v in row] for row in a]
        b_rows = [[float(v) for v in row] for row in b]
        if not a_rows or not b_rows or len(a_rows[0]) != len(b_rows):
            return diagnostics
        width = len(b_rows[0])
        for row in a_rows:
            for column in range(width):
                value = sum(row[r] * b_rows[r][column] for r in range(len(b_rows)))
                if not math.isfinite(value):
                    diagnostics.append(_diag(
                        "numeric_invariant", "matrix product is non-finite", index,
                        check="matrix_mul"))
                    return diagnostics
    except (TypeError, ValueError, IndexError):
        return diagnostics
    return diagnostics


def _verify_function_plot(
    params: Mapping[str, Any], index: int, *, run_code: bool = True,
) -> list[Diagnostic]:
    diagnostics: list[Diagnostic] = []
    expr = params.get("expr")
    if not isinstance(expr, str) or not expr.strip():
        return diagnostics
    sliders = _normalize_sliders(params)
    slider_names = {slider["name"] for slider in sliders}
    identifiers, invalid_identifiers = _expression_identifiers(expr)
    if invalid_identifiers:
        diagnostics.append(_diag(
            "invalid_expr", "expression uses unsupported identifiers", index,
            check="function_plot", field="expr",
            evidence={"identifiers": sorted(set(invalid_identifiers))}))
        return diagnostics
    unknown = sorted(identifiers - {"x"} - slider_names)
    if unknown:
        diagnostics.append(_diag(
            "invalid_expr", "expression references undeclared names", index,
            check="function_plot", field="expr", evidence={"identifiers": unknown}))
        return diagnostics
    if "x" not in identifiers:
        diagnostics.append(_diag(
            "missing_x", "function_plot expression does not depend on x", index,
            check="function_plot", field="expr"))
    x_min = params.get("x_min", -5.0)
    x_max = params.get("x_max", 5.0)
    low = float(x_min) if is_finite_number(x_min) else -5.0
    high = float(x_max) if is_finite_number(x_max) else 5.0
    if low >= high:
        diagnostics.append(_diag(
            "invalid_field", "function_plot x range is empty", index,
            check="function_plot", field="x_min", evidence={"x_min": low, "x_max": high}))
        low, high = -5.0, 5.0
    baseline_sliders = {slider["name"]: float(slider["value"]) for slider in sliders}
    baseline, error = _sample_expression(expr, baseline_sliders, low, high)
    if error is not None:
        diagnostics.append(_diag(
            "invalid_expr", f"function_plot expression failed to evaluate: {error}", index,
            check="function_plot", field="expr", evidence={"error": error}))
        return diagnostics
    finite = [value for value in baseline if math.isfinite(value)]
    if not finite:
        diagnostics.append(_diag(
            "non_finite_expression", "function_plot expression produces no finite values",
            index, check="function_plot", field="expr"))
        return diagnostics
    if len(finite) < len(baseline):
        diagnostics.append(_diag(
            "non_finite_values", "function_plot expression produces NaN or infinite values",
            index, severity="warning", check="function_plot", field="expr"))
    if max(finite) - min(finite) <= 1e-12:
        diagnostics.append(_diag(
            "constant_expression", "function_plot expression is constant over the x range",
            index, check="function_plot", field="expr"))
    if not run_code:
        for slider in sliders:
            if slider["name"] not in identifiers:
                diagnostics.append(_diag(
                    "unbound_control", "slider is not referenced by the plotted expression",
                    index, check="function_plot", control=slider["name"],
                    evidence={"control": slider["name"]}))
        return diagnostics
    for slider in sliders:
        name = slider["name"]
        if name not in identifiers:
            diagnostics.append(_diag(
                "unbound_control", "slider is not referenced by the plotted expression",
                index, check="function_plot", control=name, evidence={"control": name}))
            continue
        low_value = float(slider["min"])
        high_value = float(slider["max"])
        value = float(slider["value"])
        if low_value == high_value:
            diagnostics.append(_diag(
                "unbound_control", "slider range is degenerate and cannot vary the plot",
                index, check="function_plot", control=name,
                evidence={"control": name, "min": low_value, "max": high_value}))
            continue
        alternate = high_value if value != high_value else low_value
        alt_sliders = dict(baseline_sliders)
        alt_sliders[name] = alternate
        alt_values, alt_error = _sample_expression(expr, alt_sliders, low, high)
        if alt_error is not None:
            diagnostics.append(_diag(
                "non_functional", f"changing slider '{name}' breaks the expression: {alt_error}",
                index, check="function_plot", control=name,
                evidence={"control": name, "alternate": alternate, "error": alt_error}))
            continue
        changed = False
        for left, right in zip(baseline, alt_values):
            left_finite = math.isfinite(left)
            right_finite = math.isfinite(right)
            if left_finite != right_finite:
                changed = True
                break
            if left_finite and right_finite:
                scale = max(1.0, abs(left), abs(right))
                if abs(left - right) > 1e-9 * scale:
                    changed = True
                    break
        if not changed:
            diagnostics.append(_diag(
                "unbound_control",
                f"slider '{name}' does not change the plotted output",
                index, check="function_plot", control=name,
                evidence={"control": name, "alternate": alternate}))
    return diagnostics


def _constant_node(node: ast.AST) -> bool:
    if isinstance(node, ast.Constant):
        return True
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return all(_constant_node(element) for element in node.elts)
    if isinstance(node, ast.Dict):
        return all(_constant_node(key) and _constant_node(value)
                   for key, value in zip(node.keys, node.values) if key is not None)
    if isinstance(node, ast.UnaryOp):
        return _constant_node(node.operand)
    if isinstance(node, ast.BinOp):
        return _constant_node(node.left) and _constant_node(node.right)
    return False


def _function_arguments(node: ast.FunctionDef | ast.AsyncFunctionDef) -> list[str]:
    args = node.args
    names = [arg.arg for arg in (*args.posonlyargs, *args.args, *args.kwonlyargs)]
    return [name for name in names if name not in ("self", "cls")]


def _body_without_docstring(body: list[ast.stmt]) -> list[ast.stmt]:
    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) \
            and isinstance(body[0].value.value, str):
        return body[1:]
    return body


def _is_stub_body(body: list[ast.stmt]) -> bool:
    statements = _body_without_docstring(body)
    if not statements:
        return True
    for statement in statements:
        if isinstance(statement, ast.Pass):
            continue
        if isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Constant) \
                and statement.value.value is Ellipsis:
            continue
        if isinstance(statement, ast.Raise) and statement.exc is not None:
            exc = statement.exc
            if isinstance(exc, ast.Name) and exc.id == "NotImplementedError":
                continue
            if isinstance(exc, ast.Call) and isinstance(exc.func, ast.Name) \
                    and exc.func.id == "NotImplementedError":
                continue
            if isinstance(exc, ast.Constant) and exc.value is Ellipsis:
                continue
        return False
    return True


def _verify_notebook_static(
    params: Mapping[str, Any], index: int,
) -> tuple[list[Diagnostic], list[ast.Module], bool]:
    diagnostics: list[Diagnostic] = []
    cells = params.get("cells")
    if not isinstance(cells, list) or not cells or not all(
            isinstance(cell, str) and cell.strip() for cell in cells):
        return diagnostics, [], False
    trees: list[ast.Module] = []
    source_text = "\n".join(cells)
    syntax_ok = True
    for cell in cells:
        try:
            trees.append(ast.parse(cell))
        except (SyntaxError, TypeError, ValueError):
            syntax_ok = False
    if _TODO_RE.search(source_text):
        diagnostics.append(_diag(
            "stub_or_placeholder", "notebook contains TODO/placeholder/not-implemented text",
            index, check="notebook", evidence={"marker": "todo"}))
    loads: set[str] = set()
    has_output_call = False
    has_meaningful_statement = False
    for tree in trees:
        for node in ast.walk(tree):
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
                loads.add(node.id)
            if isinstance(node, ast.Call):
                if isinstance(node.func, ast.Name) and node.func.id in ("print", "display"):
                    has_output_call = True
                if isinstance(node.func, ast.Attribute) and (
                        node.func.attr in _OUTPUT_ATTRS or node.func.attr in _PLOT_ATTRS):
                    has_output_call = True
            if isinstance(node, (ast.Attribute,)):
                continue
        for statement in tree.body:
            if isinstance(statement, (ast.Pass,)):
                continue
            if isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Constant) \
                    and (statement.value.value is None or isinstance(statement.value.value, str)):
                continue
            has_meaningful_statement = True
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            body = _body_without_docstring(node.body)
            if _is_stub_body(node.body):
                diagnostics.append(_diag(
                    "stub_or_placeholder",
                    f"function '{node.name}' has an empty/pass/placeholder body",
                    index, check="notebook", evidence={"function": node.name}))
                continue
            if len(body) == 1 and isinstance(body[0], ast.Return) \
                    and body[0].value is not None and _constant_node(body[0].value):
                diagnostics.append(_diag(
                    "stub_or_placeholder",
                    f"function '{node.name}' returns only a constant",
                    index, check="notebook", evidence={"function": node.name}))
            argument_names = _function_arguments(node)
            loaded_inside: set[str] = set()
            for child in ast.walk(node):
                if isinstance(child, ast.Name) and isinstance(child.ctx, ast.Load):
                    loaded_inside.add(child.id)
            for argument in argument_names:
                if argument not in loaded_inside:
                    diagnostics.append(_diag(
                        "stub_or_placeholder",
                        f"function '{node.name}' does not use parameter '{argument}'",
                        index, check="notebook", evidence={
                            "function": node.name, "parameter": argument}))
    if not has_output_call:
        diagnostics.append(_diag(
            "non_functional", "notebook cells have no print/plot/display output", index,
            check="notebook"))
    elif not has_meaningful_statement and not trees:
        diagnostics.append(_diag(
            "non_functional", "notebook cells contain no executable statements", index,
            check="notebook"))
    sliders = _normalize_sliders(params)
    slider_names = {slider["name"] for slider in sliders}
    for slider in sliders:
        name = slider["name"]
        if name not in loads:
            diagnostics.append(_diag(
                "unbound_control",
                f"slider '{name}' is not referenced by notebook code",
                index, check="notebook", control=name, evidence={"control": name}))
        for tree in trees:
            for node in ast.walk(tree):
                if isinstance(node, ast.Assign):
                    targets = [target for target in node.targets
                               if isinstance(target, ast.Name) and target.id == name]
                    if targets:
                        rhs_loads = any(
                            isinstance(child, ast.Name) and isinstance(child.ctx, ast.Load)
                            and child.id == name for child in ast.walk(node.value))
                        if not rhs_loads:
                            diagnostics.append(_diag(
                                "unbound_control",
                                f"slider '{name}' is overwritten by a hardcoded value",
                                index, check="notebook", control=name,
                                evidence={"control": name, "reason": "overwritten"}))
    return diagnostics, trees, syntax_ok


def _notebook_timeout_s() -> float:
    raw = os.environ.get(NOTEBOOK_TIMEOUT_ENV, "")
    if raw:
        try:
            value = float(raw)
            if value > 0:
                return min(value, 60.0)
        except ValueError:
            pass
    return DEFAULT_NOTEBOOK_TIMEOUT_S


def _run_notebook(
    cells: list[str], sliders: list[dict[str, Any]],
) -> tuple[dict[str, Any] | None, str | None]:
    payload = {"cells": cells, "sliders": sliders}
    try:
        completed = subprocess.run(
            [sys.executable, "-I", "-c", NOTEBOOK_RUNNER],
            input=json.dumps(payload), capture_output=True, text=True,
            timeout=_notebook_timeout_s(),
            env={**os.environ, "MPLBACKEND": "Agg", "PYTHONDONTWRITEBYTECODE": "1"},
        )
    except subprocess.TimeoutExpired:
        return None, f"notebook execution timed out after {_notebook_timeout_s():g}s"
    except OSError as error:
        return None, f"notebook execution failed to start: {str(error)[:200]}"
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip()[-400:]
        return None, f"notebook runner exited {completed.returncode}: {detail}"
    marker = "__KEDU_RESULT__"
    line = ""
    for item in reversed(completed.stdout.splitlines()):
        if item.startswith(marker):
            line = item[len(marker):]
            break
    if not line:
        return None, "notebook runner returned no result"
    try:
        parsed: Any = json.loads(line)
    except ValueError as error:
        return None, f"notebook runner result was invalid JSON: {error}"
    if not isinstance(parsed, dict):
        return None, "notebook runner result was not an object"
    return cast(dict[str, Any], parsed), None


def _has_diag(diagnostics: Sequence[Diagnostic], code: str, control: str | None = None) -> bool:
    for item in diagnostics:
        if item.get("code") != code:
            continue
        if control is None or item.get("control") == control:
            return True
    return False


def _verify_notebook(
    params: Mapping[str, Any], index: int, *, run_code: bool = True,
) -> list[Diagnostic]:
    diagnostics, trees, syntax_ok = _verify_notebook_static(params, index)
    if not run_code or not syntax_ok or not trees:
        return diagnostics
    cells = params.get("cells")
    if not isinstance(cells, list) or not all(isinstance(cell, str) for cell in cells):
        return diagnostics
    typed_cells: list[str] = [cell for cell in cells if isinstance(cell, str)]
    sliders = _normalize_sliders(params)
    results, error = _run_notebook(typed_cells, sliders)
    if error is not None or results is None:
        diagnostics.append(_diag(
            "non_functional", f"notebook failed to execute: {error or 'no result'}",
            index, check="notebook", evidence={"error": error}))
        return diagnostics
    baseline = results.get("__baseline__")
    if not isinstance(baseline, dict):
        diagnostics.append(_diag(
            "non_functional", "notebook produced no baseline result", index, check="notebook"))
        return diagnostics
    if baseline.get("error"):
        diagnostics.append(_diag(
            "non_functional", f"notebook raised at runtime: {baseline.get('error')}",
            index, check="notebook", evidence={"error": baseline.get("error")}))
        return diagnostics
    stdout_text = baseline.get("stdout")
    stdout_str = stdout_text if isinstance(stdout_text, str) else ""
    figures = baseline.get("figures")
    if not stdout_str.strip() and not (isinstance(figures, list) and figures):
        if not _has_diag(diagnostics, "non_functional"):
            diagnostics.append(_diag(
                "non_functional", "notebook produced no printed or plotted output",
                index, check="notebook"))
    if _NONFINITE_RE.search(stdout_str):
        diagnostics.append(_diag(
            "non_functional", "notebook printed NaN or infinite output", index,
            check="notebook", evidence={"snippet": stdout_str[:200]}))
    if not sliders:
        return diagnostics
    for slider in sliders:
        name = slider["name"]
        alternate = results.get(name)
        if not isinstance(alternate, dict):
            continue
        if alternate.get("error"):
            if not _has_diag(diagnostics, "non_functional", name):
                diagnostics.append(_diag(
                    "non_functional",
                    f"changing slider '{name}' causes the notebook to fail: {alternate.get('error')}",
                    index, check="notebook", control=name,
                    evidence={"control": name, "error": alternate.get("error")}))
            continue
        changed = any(
            baseline.get(key) != alternate.get(key)
            for key in ("stdout", "figures", "values")
        )
        if not changed and not _has_diag(diagnostics, "unbound_control", name):
            diagnostics.append(_diag(
                "unbound_control",
                f"changing slider '{name}' does not change notebook output or state",
                index, check="notebook", control=name,
                evidence={"control": name}))
    return diagnostics


def _verify_spreadsheet(params: Mapping[str, Any], index: int) -> list[Diagnostic]:
    diagnostics: list[Diagnostic] = []
    cells = params.get("cells")
    if not isinstance(cells, list) or not cells:
        return diagnostics
    meaningful = False
    for row in cells:
        if not isinstance(row, list):
            continue
        for value in row:
            if value is None:
                continue
            if isinstance(value, str):
                stripped = value.strip()
                if stripped:
                    meaningful = True
                if stripped.startswith("="):
                    formula = stripped[1:].strip()
                    if not formula or formula[-1] in "+-*/^=(":
                        diagnostics.append(_diag(
                            "invalid_formula", f"spreadsheet formula {stripped!r} is incomplete",
                            index, check="spreadsheet", field="cells",
                            evidence={"formula": stripped}))
            else:
                meaningful = True
    if not meaningful:
        diagnostics.append(_diag(
            "empty_spreadsheet", "spreadsheet has no non-empty cell values", index,
            check="spreadsheet", field="cells"))
    return diagnostics


def check_coverage(
    specs: Sequence[Mapping[str, Any]], *,
    important_moments: Sequence[Mapping[str, Any]] | None = None,
    duration: float | None = None,
    tolerance_s: float = 45.0,
) -> list[Diagnostic]:
    diagnostics: list[Diagnostic] = []
    times: list[float] = []
    for spec_index, spec in enumerate(specs):
        time_value = spec.get("time")
        if not is_finite_number(time_value):
            continue
        t = float(time_value)
        times.append(t)
        if t < 0 or (duration is not None and is_finite_number(duration)
                     and t > float(duration) + 0.5):
            diagnostics.append(_diag(
                "timestamp_out_of_range", "widget timestamp is outside the video duration",
                spec_index, check="coverage", field="time",
                evidence={"time": t, "duration": duration}))
    if important_moments is None or len(important_moments) == 0:
        return diagnostics
    covered_count = 0
    for moment_index, moment in enumerate(important_moments):
        start = moment.get("start")
        end = moment.get("end", start)
        if not is_finite_number(start):
            continue
        start_value = float(start)
        end_value = float(end) if is_finite_number(end) else start_value
        covered = any(
            start_value - tolerance_s <= t <= end_value + tolerance_s for t in times)
        if covered:
            covered_count += 1
        else:
            diagnostics.append(_diag(
                "uncovered_important_moment",
                f"important moment {moment.get('label') or moment_index} is not covered",
                None, severity="warning" if covered_count else "error",
                check="coverage",
                evidence={"start": start_value, "end": end_value,
                          "label": moment.get("label"), "reason": moment.get("reason"),
                          "weight": moment.get("weight", 1)}))
    if covered_count == 0 and times:
        diagnostics.append(_diag(
            "zero_coverage", "no important moment is covered by any widget", None,
            check="coverage", evidence={"moments": len(list(important_moments))}))
    return diagnostics


def verify_spec(
    spec: Any, *, index: int | None = None,
    duration: float | None = None,
    frames: Sequence[Mapping[str, Any]] | Mapping[str, Any] | None = None,
    frame_bytes: Mapping[str, Any] | Sequence[str] | None = None,
    transcript: Sequence[Mapping[str, Any]] | None = None,
    run_code: bool = True, check_claims: bool = True,
    require_placement: bool = True,
) -> list[Diagnostic]:
    diagnostics = validate_spec(spec, index=index, require_placement=require_placement)
    if not isinstance(spec, dict):
        return dedupe_diagnostics(diagnostics)
    data = cast(dict[str, Any], spec)
    widget = data.get("widget")
    params = data.get("params")
    if isinstance(widget, str) and isinstance(params, dict):
        if widget == "softmax":
            diagnostics.extend(_verify_softmax(params, index or 0))
        elif widget == "attention":
            diagnostics.extend(_verify_attention(params, index or 0))
        elif widget == "matrix_mul":
            diagnostics.extend(_verify_matrix_mul(params, index or 0))
        elif widget == "function_plot":
            diagnostics.extend(_verify_function_plot(params, index or 0, run_code=run_code))
        elif widget == "notebook":
            diagnostics.extend(_verify_notebook(params, index or 0, run_code=run_code))
        elif widget == "spreadsheet":
            diagnostics.extend(_verify_spreadsheet(params, index or 0))
    if require_placement:
        diagnostics.extend(check_placement(
            data, index, duration=duration, frames=frames, frame_bytes=frame_bytes,
            transcript=transcript))
        if check_claims and transcript is not None:
            diagnostics.extend(check_claim_grounding(
                data, transcript=transcript, index=index))
    return dedupe_diagnostics(diagnostics)


def verify_specs(
    specs: Sequence[Any], *,
    duration: float | None = None,
    frames: Sequence[Mapping[str, Any]] | Mapping[str, Any] | None = None,
    frame_bytes: Mapping[str, Any] | Sequence[str] | None = None,
    transcript: Sequence[Mapping[str, Any]] | None = None,
    run_code: bool = True, check_claims: bool = True,
) -> list[Diagnostic]:
    diagnostics: list[Diagnostic] = []
    for spec_index, spec in enumerate(specs):
        diagnostics.extend(verify_spec(
            spec, index=spec_index, duration=duration, frames=frames,
            frame_bytes=frame_bytes, transcript=transcript, run_code=run_code,
            check_claims=check_claims))
    return diagnostics


def summarize_diagnostics(diagnostics: Sequence[Diagnostic]) -> dict[str, Any]:
    errors = [item for item in diagnostics if item.get("severity", "error") == "error"]
    warnings = [item for item in diagnostics if item.get("severity") == "warning"]
    codes: dict[str, int] = {}
    for item in diagnostics:
        code = str(item.get("code", "unknown"))
        codes[code] = codes.get(code, 0) + 1
    return {
        "ok": not errors,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "codes": dict(sorted(codes.items())),
    }


check_spec = verify_spec
check_specs = verify_specs
check_widget = verify_spec
verify_widget = verify_spec
check_widgets = verify_specs
run_widget_checks = verify_specs
validate_widget_spec = validate_spec


def check_slider_bindings(
    spec: Mapping[str, Any], *, index: int | None = None, run_code: bool = True,
) -> list[Diagnostic]:
    return [
        item for item in verify_spec(
            dict(spec), index=index, run_code=run_code, check_claims=False)
        if item.get("code") in ("unbound_control", "non_functional", "stub_or_placeholder")
    ]
