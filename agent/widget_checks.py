"""Deterministic verification of widget specs: contracts, stubs, controls, numerics, grounding."""
from __future__ import annotations

import ast
import io
import json
import math
import os
import re
import subprocess
import sys
import tokenize
from collections.abc import Mapping, Sequence
from difflib import SequenceMatcher
from typing import Any, TypedDict, cast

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
TEACH_SETTLE_S = 2.0
MIN_WIDGET_TIME_S = 3.0
TEACH_COVERAGE_THRESHOLD = 0.6
SPEC_DUPLICATE_THRESHOLD = 0.65

_CLAIM_TOKEN_RE = re.compile(r"[a-z][a-z0-9]*")
_CLAIM_STOPWORDS = frozenset({
    "about", "above", "after", "again", "against", "all", "also", "always", "among",
    "and", "another", "any", "are", "around", "because", "been", "before", "being",
    "below", "between", "both", "but", "can", "could", "did", "does", "doing", "done",
    "down", "during", "each", "either", "else", "even", "ever", "every", "few", "for",
    "from", "further", "had", "has", "have", "having", "here", "her", "hers", "him",
    "his", "how", "however", "into", "its", "itself", "just", "like", "look", "made",
    "make", "makes", "many", "may", "more", "most", "much", "must", "near", "need",
    "neither", "never", "not", "now", "off", "once", "one", "only", "onto", "other",
    "our", "ours", "out", "over", "own", "per", "same", "see", "she", "should", "show",
    "shows", "shown", "some", "such", "than", "that", "the", "their", "theirs", "them",
    "then", "there", "these", "they", "this", "those", "through", "too", "toward",
    "under", "until", "upon", "use", "used", "uses", "using", "very", "via", "was",
    "way", "were", "what", "when", "where", "whether", "which", "while", "who", "why",
    "will", "with", "within", "without", "would", "you", "your", "yours", "based",
    "showing", "visualize", "visualizes", "visualizing",
})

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
_INTERACTIVE_HTML_RE = re.compile(
    r"(<canvas|<svg|<input|<button|<select|<textarea|addEventListener|onclick|oninput|"
    r"onchange|onpointer|onmousedown|onmousemove|ontouch|requestAnimationFrame|<script)",
    re.IGNORECASE)
_EXTERNAL_ASSET_RE = re.compile(r"<(?:script|link)[^>]*(?:src|href)\s*=\s*[\"']https?://",
                                re.IGNORECASE)

NOTEBOOK_RUNNER = "\n".join([
    "import contextlib, hashlib, io, json, signal, sys",
    "payload = json.load(sys.stdin)",
    "cells = payload['cells']",
    "sliders = payload['sliders']",
    "scenarios = payload['scenarios']",
    "assertions = payload.get('assertions') or []",
    "injected = {'__name__', 'dark_mode', 'display_html'} | {s['name'] for s in sliders}",
    "def figure_hashes(plt):",
    "    hashes = []",
    "    if plt is None:",
    "        return hashes",
    "    for number in plt.get_fignums():",
    "        figure = plt.figure(number)",
    "        buffer = io.BytesIO()",
    "        figure.savefig(buffer, format='png', bbox_inches='tight')",
    "        hashes.append(hashlib.sha256(buffer.getvalue()).hexdigest()[:16])",
    "    return hashes",
    "def namespace_summary(namespace):",
    "    summary = {}",
    "    for name in sorted(namespace)[:60]:",
    "        if name in injected or name.startswith('__'):",
    "            continue",
    "        try:",
    "            summary[name] = repr(namespace[name])[:200]",
    "        except Exception as exc:",
    "            summary[name] = '<unrepresentable ' + type(exc).__name__ + '>'",
    "    return summary",
    "def assertion_timeout(signum, frame):",
    "    raise TimeoutError('assertion timed out')",
    "def assertion_outcomes(namespace):",
    "    outcomes = []",
    "    for code in assertions:",
    "        try:",
    "            signal.signal(signal.SIGALRM, assertion_timeout)",
    "            signal.setitimer(signal.ITIMER_REAL, 1.0)",
    "            value = eval(compile(code, '<assertion>', 'eval'), namespace, namespace)",
    "        except BaseException as exc:",
    "            outcomes.append({'code': code, 'ok': False,",
    "                             'error': f'{type(exc).__name__}: {str(exc)[:200]}'})",
    "            continue",
    "        finally:",
    "            signal.setitimer(signal.ITIMER_REAL, 0)",
    "        outcomes.append({'code': code, 'ok': bool(value), 'error': None})",
    "    return outcomes",
    "def run(overrides, dark=True):",
    "    htmls = []",
    "    namespace = {'__name__': '__main__', 'dark_mode': dark,",
    "                 'display_html': lambda html: htmls.append(str(html)[:50000])}",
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
    "    cell_outputs = []",
    "    error = None",
    "    for index, cell in enumerate(cells):",
    "        before_html = len(htmls)",
    "        cell_captured = io.StringIO()",
    "        with contextlib.redirect_stdout(cell_captured):",
    "            try:",
    "                exec(compile(cell, f'<cell {index}>', 'exec'), namespace)",
    "            except BaseException as exc:",
    "                error = f'{type(exc).__name__}: {str(exc)[:300]}'",
    "        try:",
    "            hashes = figure_hashes(plt)",
    "        except Exception as exc:",
    "            if error is None:",
    "                error = f'figure: {type(exc).__name__}: {str(exc)[:200]}'",
    "            hashes = []",
    "        cell_outputs.append({'stdout': cell_captured.getvalue()[-2000:],",
    "                             'figures': hashes, 'html': htmls[before_html:]})",
    "        if error is not None:",
    "            break",
    "    figures = []",
    "    if plt is not None:",
    "        try:",
    "            figures = figure_hashes(plt)",
    "            plt.close('all')",
    "        except Exception as exc:",
    "            if error is None:",
    "                error = f'figure: {type(exc).__name__}: {str(exc)[:200]}'",
    "    stdout = ''.join(item['stdout'] for item in cell_outputs)[-4000:]",
    "    result = {'stdout': stdout, 'figures': figures, 'htmls': htmls,",
    "              'cells': cell_outputs, 'error': error}",
    "    result['namespace'] = namespace_summary(namespace)",
    "    result['assertions'] = assertion_outcomes(namespace) if error is None else []",
    "    return result",
    "results = {name: run(overrides) for name, overrides in scenarios.items()}",
    "results['__light__'] = run({}, dark=False)",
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


def _stem_token(token: str) -> str:
    if len(token) > 4 and token.endswith("ies"):
        return token[:-3] + "y"
    if len(token) > 4 and token.endswith(("ses", "xes", "zes", "ches", "shes")):
        return token[:-2]
    if len(token) > 3 and token.endswith("s") and not token.endswith(("ss", "us", "is", "as")):
        return token[:-1]
    return token


def _tokenize_claim(text: str) -> set[str]:
    tokens: set[str] = set()
    for raw in _CLAIM_TOKEN_RE.findall(text.replace("_", " ").lower()):
        if len(raw) < 3 or raw in _CLAIM_STOPWORDS:
            continue
        token = _stem_token(raw)
        if len(token) >= 3 and token not in _CLAIM_STOPWORDS:
            tokens.add(token)
    return tokens


def _spec_claim_tokens(spec: Mapping[str, Any]) -> set[str]:
    parts: list[str] = []
    for key in ("title", "explanation"):
        value = spec.get(key)
        if isinstance(value, str):
            parts.append(value)
    params = spec.get("params")
    if isinstance(params, Mapping):
        titles = params.get("cell_titles")
        if isinstance(titles, list):
            parts.extend(title for title in titles if isinstance(title, str))
        sliders = params.get("sliders")
        if isinstance(sliders, list):
            for item in sliders:
                if isinstance(item, str):
                    parts.append(item)
                elif isinstance(item, Mapping):
                    name = item.get("name")
                    if isinstance(name, str):
                        parts.append(name)
    return _tokenize_claim(" ".join(parts))


def _transcript_cues(
    transcript: Sequence[Mapping[str, Any]],
) -> list[tuple[float, float, set[str], str]]:
    cues: list[tuple[float, float, set[str], str]] = []
    for cue in transcript:
        start = cue.get("start")
        end = cue.get("end", start)
        text = cue.get("text")
        if not is_finite_number(start) or not isinstance(text, str):
            continue
        start_value = float(start)
        end_value = float(end) if is_finite_number(end) else start_value
        if end_value < start_value:
            end_value = start_value
        cues.append((start_value, end_value, _tokenize_claim(text), text.strip()))
    return cues


def _teach_requirement(claim_terms: set[str], target_terms: set[str]) -> int:
    if not target_terms:
        return len(claim_terms) + 1
    required = max(1, math.ceil(TEACH_COVERAGE_THRESHOLD * len(target_terms)))
    if len(claim_terms) >= 2:
        required = max(required, 2)
    return required


def teach_completion_time(
    spec: Mapping[str, Any], transcript: Sequence[Mapping[str, Any]] | None, *,
    settle_s: float = TEACH_SETTLE_S,
) -> float | None:
    if transcript is None or len(transcript) == 0:
        return None
    claim_terms = _spec_claim_tokens(spec)
    if not claim_terms:
        return None
    cues = _transcript_cues(transcript)
    if not cues:
        return None
    transcript_terms: set[str] = set()
    for _start, _end, tokens, _text in cues:
        transcript_terms |= tokens
    target_terms = claim_terms & transcript_terms
    required = _teach_requirement(claim_terms, target_terms)
    if required > len(target_terms):
        return None
    matched: set[str] = set()
    for _start, end, tokens, _text in sorted(cues, key=lambda row: (row[1], row[0])):
        matched |= tokens & target_terms
        if len(matched) >= required:
            return end
    return None


def check_teach_timing(
    spec: Mapping[str, Any], index: int | None = None, *,
    transcript: Sequence[Mapping[str, Any]] | None = None,
    settle_s: float = TEACH_SETTLE_S,
) -> list[Diagnostic]:
    time_value = spec.get("time")
    if not is_finite_number(time_value):
        return []
    t = float(time_value)
    if t < 0:
        return []
    if t < MIN_WIDGET_TIME_S:
        return [_diag(
            "widget_before_taught",
            f"widget at {t:.2f}s is below the minimum placement time "
            f"{MIN_WIDGET_TIME_S:.1f}s",
            index, check="teach_timing", field="time",
            evidence={"time": t, "completion_time": None, "settle_s": settle_s,
                      "reason": "below_min_time"})]
    if transcript is None or len(transcript) == 0:
        return []
    cues = _transcript_cues(transcript)
    if not cues:
        return []
    claim_terms = _spec_claim_tokens(spec)
    transcript_terms: set[str] = set()
    for _start, _end, tokens, _text in cues:
        transcript_terms |= tokens
    target_terms = claim_terms & transcript_terms
    required = _teach_requirement(claim_terms, target_terms)
    cutoff = t - settle_s
    matched: set[str] = set()
    prior_completed = False
    for _start, end, tokens, _text in cues:
        if end <= cutoff:
            prior_completed = True
            matched |= tokens & target_terms
    completion = teach_completion_time(spec, transcript, settle_s=settle_s)
    supporting = [cue for cue in cues if cue[2] & (target_terms or claim_terms)]
    inside = [
        cue for cue in cues
        if completion is not None and cue[0] <= t <= cue[1]
        and abs(cue[1] - completion) < 1e-6 and cue[2] & (target_terms or claim_terms)
    ]
    missing = target_terms - matched
    if not missing and not target_terms:
        missing = set()
    reason: str | None = None
    message = ""
    if t < MIN_WIDGET_TIME_S:
        reason = "below_min_time"
        message = (
            f"widget at {t:.2f}s is below the minimum placement time "
            f"{MIN_WIDGET_TIME_S:.1f}s")
    elif not prior_completed:
        reason = "no_prior_cue"
        message = "widget is placed before any transcript cue has completed"
    elif inside:
        reason = "inside_supporting_cue"
        message = "widget timestamp falls inside a transcript cue that is still teaching the claim"
    elif required > len(target_terms) or len(matched) < required:
        reason = "insufficient_coverage"
        message = (
            f"widget is placed before the claim's supporting terms have been taught "
            f"({len(matched)}/{len(target_terms)} matched)")
    if reason is None:
        return []
    snippet_cue = inside[0] if inside else None
    if snippet_cue is not None:
        snippet = snippet_cue[3][:240]
    else:
        window = _text_window(transcript, t)
        if window is not None and window.strip():
            snippet = window[:240]
        elif supporting:
            snippet = supporting[0][3][:240]
        else:
            snippet = ""
    evidence: dict[str, Any] = {
        "time": t,
        "completion_time": completion,
        "settle_s": settle_s,
        "matched_terms": sorted(matched),
        "missing_terms": sorted(missing if target_terms else claim_terms)[:20],
        "transcript_snippet": snippet,
        "reason": reason,
    }
    return [_diag(
        "widget_before_taught", message, index, check="teach_timing", field="time",
        evidence=evidence)]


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


_GREEK_MATH_RE = re.compile(r"[\u0370-\u03ff\u2202\u2211\u221a\u221e\u2248\u2260\u2264\u2265\u2192\u2190\u2194\u00b1]+")
_RAW_WORD_RE = re.compile(r"[a-z][a-z0-9]+")


def _simple_vocab(text: str) -> set[str]:
    return set(_RAW_WORD_RE.findall(text.lower()))


def check_unintroduced_terms(
    spec: Mapping[str, Any], *, index: int | None = None,
    transcript: Sequence[Mapping[str, Any]] | None = None,
) -> list[Diagnostic]:
    if transcript is None:
        return []
    transcript_text = " ".join(
        str(cue.get("text") or "") for cue in transcript).lower()
    transcript_vocab = _simple_vocab(transcript_text)
    params = spec.get("params")
    params_map: Mapping[str, Any] = params if isinstance(params, Mapping) else {}
    titles = params_map.get("cell_titles")
    title_list = [t for t in titles if isinstance(t, str)] if isinstance(titles, list) else []
    widget_parts = [str(spec.get("title") or ""), str(spec.get("explanation") or "")]
    widget_parts.extend(title_list)
    widget_vocab = _simple_vocab(" ".join(widget_parts))
    combined_vocab = transcript_vocab | widget_vocab
    diagnostics: list[Diagnostic] = []

    def check_text(field_name: str, text: str) -> None:
        for match in _GREEK_MATH_RE.finditer(text):
            token = match.group(0)
            if token not in transcript_text:
                diagnostics.append(_diag(
                    "unintroduced_term",
                    f"{field_name} uses symbol {token!r} the lecture did not introduce",
                    index, check="audience", field=field_name,
                    evidence={"term": token}))
        words = re.findall(r"[A-Za-z][A-Za-z0-9_]*", text)
        title_case = bool(words) and (
            sum(1 for word in words if word[0].isupper()) / len(words) > 0.6)
        for match in re.finditer(r"[A-Za-z][A-Za-z0-9_]*", text):
            token = match.group(0)
            start = match.start()
            sentence_start = start == 0 or text[:start].rstrip()[-1:] in ".!?:;\n"
            if "_" in token or any(ch.isdigit() for ch in token):
                parts = [part.lower() for part in token.split("_") if len(part) >= 2]
                missing = [part for part in parts
                           if part not in combined_vocab and part not in _CLAIM_STOPWORDS]
                if missing:
                    diagnostics.append(_diag(
                        "unintroduced_term",
                        f"{field_name} uses unexplained term {token!r}",
                        index, check="audience", field=field_name,
                        evidence={"term": token, "missing": missing}))
            elif not title_case and token[0].isupper() and not sentence_start \
                    and (len(token) >= 7 or any(ch.isupper() for ch in token[1:])) \
                    and token.lower() not in transcript_vocab:
                diagnostics.append(_diag(
                    "unintroduced_term",
                    f"{field_name} uses technical term {token!r} not introduced in the lecture",
                    index, check="audience", field=field_name,
                    evidence={"term": token}))

    for field_name in ("title", "explanation"):
        value = spec.get(field_name)
        if isinstance(value, str):
            check_text(field_name, value)
    for cell_index, title in enumerate(title_list):
        check_text(f"cell_titles[{cell_index}]", title)
    raw_sliders = params_map.get("sliders")
    if isinstance(raw_sliders, list):
        for item in raw_sliders:
            name = item if isinstance(item, str) else (
                item.get("name") if isinstance(item, Mapping) else None)
            if not isinstance(name, str) or not name.strip():
                continue
            parts = [part.lower() for part in re.findall(r"[A-Za-z]+", name)]
            meaningful = [part for part in parts
                          if len(part) >= 2 and part not in _CLAIM_STOPWORDS]
            all_words = re.findall(r"[a-z][a-z0-9]*", " ".join(widget_parts).lower())
            all_words += _RAW_WORD_RE.findall(transcript_text)
            initials = {a[0] + b[0] for a, b in zip(all_words, all_words[1:])}
            missing = [part for part in meaningful
                       if part not in combined_vocab
                       and not (len(part) >= 2 and part in initials)]
            if missing:
                diagnostics.append(_diag(
                    "unexplained_control",
                    f"control '{name}' is not explained by the video or the widget text",
                    index, check="audience", control=name,
                    evidence={"control": name, "missing": missing}))
    return diagnostics


_META_EXPLANATION_RE = re.compile(
    r"\b(?:this|the)\s+(?:self-contained\s+)?(?:interactive|widget|notebook|simulation)\b"
    r"|\blets?\s+the\s+learner\b|\bno\s+static\s+slide\b|\binteractive\s+recreates\b"
    r"|\bthis\s+self-contained\b",
    re.IGNORECASE,
)
_MISATTRIBUTION_RE = re.compile(
    r"\bteacher\s+(?:is\s+|was\s+)?argu(?:es|ing|ed)\b|\bteacher\s+claims?\b",
    re.IGNORECASE,
)
_THIRD_PERSON_LEARNER_RE = re.compile(
    r"\b(?:students?|learners?)\b", re.IGNORECASE)


def check_explanation_style(
    spec: Mapping[str, Any], *, index: int | None = None,
) -> list[Diagnostic]:
    diagnostics: list[Diagnostic] = []
    for field_name in ("title", "explanation"):
        value = spec.get(field_name)
        if not isinstance(value, str):
            continue
        meta = _META_EXPLANATION_RE.search(value)
        if meta:
            diagnostics.append(_diag(
                "meta_explanation",
                f"{field_name} advertises/justifies the widget instead of explaining the concept: "
                f"{meta.group(0)!r}",
                index, check="copy", field=field_name,
                evidence={"phrase": meta.group(0)}))
        misattributed = _MISATTRIBUTION_RE.search(value)
        if misattributed:
            diagnostics.append(_diag(
                "misattributed_explanation",
                f"{field_name} attributes an argument/claim to the teacher that may be someone "
                f"else's: {misattributed.group(0)!r}",
                index, check="copy", field=field_name,
                evidence={"phrase": misattributed.group(0)}))
        third_person = _THIRD_PERSON_LEARNER_RE.search(value)
        if third_person:
            diagnostics.append(_diag(
                "third_person_copy",
                f"{field_name} addresses the learner in third person "
                f"({third_person.group(0)!r}); use second person ('you')",
                index, check="copy", field=field_name,
                evidence={"phrase": third_person.group(0)}))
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
        diagnostics.extend(check_teach_timing(
            spec, index, transcript=transcript))
    return diagnostics


def _softmax(logits: Sequence[float], temperature: float = 1.0) -> list[float]:
    scaled = [float(value) / temperature for value in logits]
    peak = max(scaled)
    exps = [math.exp(value - peak) for value in scaled]
    total = sum(exps)
    return [value / total for value in exps] if total > 0 else [math.nan] * len(exps)


class SliderBinding(TypedDict):
    name: str
    min: float
    max: float
    value: float


def normalize_sliders(params: Mapping[str, Any]) -> list[SliderBinding]:
    raw = params.get("sliders")
    if not isinstance(raw, list):
        return []
    out: list[SliderBinding] = []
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
    sliders = normalize_sliders(params)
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
    if len(cells) >= 2:
        titles = params.get("cell_titles")
        valid_titles = (
            isinstance(titles, list)
            and len(titles) == len(cells)
            and all(isinstance(title, str) and title.strip() for title in titles)
        )
        if not valid_titles:
            diagnostics.append(_diag(
                "missing_cell_titles",
                f"multi-cell notebook requires {len(cells)} matching non-empty cell_titles",
                index, check="notebook", field="cell_titles",
                evidence={
                    "cells": len(cells),
                    "cell_titles": len(titles) if isinstance(titles, list) else None,
                }))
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
                if isinstance(node.func, ast.Name) and node.func.id in ("print", "display", "display_html"):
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
    if len(trees) > 1:
        for cell_index, tree in enumerate(trees):
            cell_has_output = False
            for node in ast.walk(tree):
                if isinstance(node, ast.Call):
                    if isinstance(node.func, ast.Name) and node.func.id in ("print", "display", "display_html"):
                        cell_has_output = True
                    if isinstance(node.func, ast.Attribute) and (
                            node.func.attr in _OUTPUT_ATTRS or node.func.attr in _PLOT_ATTRS):
                        cell_has_output = True
            if not cell_has_output:
                diagnostics.append(_diag(
                    "cell_without_output",
                    f"notebook cell {cell_index} prints or plots nothing; merge setup into a "
                    "cell that shows an interactive result",
                    index, check="notebook", evidence={"cell_index": cell_index}))
    sliders = normalize_sliders(params)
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


def notebook_scenarios(
    sliders: Sequence[SliderBinding],
) -> dict[str, dict[str, float]]:
    scenarios: dict[str, dict[str, float]] = {"__baseline__": {}}
    for slider in sliders:
        low, high, value = slider["min"], slider["max"], slider["value"]
        alternate = high if value != high else low
        if alternate == value and low != high:
            alternate = low
        if alternate != value:
            scenarios[slider["name"]] = {slider["name"]: alternate}
    return scenarios


def run_notebook(
    cells: Sequence[str], sliders: Sequence[SliderBinding], *,
    scenarios: Mapping[str, Mapping[str, float]] | None = None,
    assertions: Sequence[str] = (),
) -> tuple[dict[str, Any] | None, str | None]:
    chosen = scenarios if scenarios is not None else notebook_scenarios(sliders)
    payload: dict[str, Any] = {
        "cells": list(cells),
        "sliders": [dict(slider) for slider in sliders],
        "scenarios": {name: dict(overrides) for name, overrides in chosen.items()},
        "assertions": list(assertions),
    }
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
    sliders = normalize_sliders(params)
    results, error = run_notebook(typed_cells, sliders)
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
    htmls_raw = baseline.get("htmls")
    htmls = [item for item in htmls_raw if isinstance(item, str)] if isinstance(htmls_raw, list) else []
    if not stdout_str.strip() and not (isinstance(figures, list) and figures) and not htmls:
        if not _has_diag(diagnostics, "non_functional"):
            diagnostics.append(_diag(
                "non_functional", "notebook produced no printed, plotted, or interactive HTML output",
                index, check="notebook"))
    if _NONFINITE_RE.search(stdout_str):
        diagnostics.append(_diag(
            "non_functional", "notebook printed NaN or infinite output", index,
            check="notebook", evidence={"snippet": stdout_str[:200]}))
    if htmls:
        joined_html = "\n".join(htmls)
        if _EXTERNAL_ASSET_RE.search(joined_html):
            diagnostics.append(_diag(
                "non_functional", "interactive HTML must be self-contained without external scripts/styles",
                index, check="notebook"))
        if not _INTERACTIVE_HTML_RE.search(joined_html):
            diagnostics.append(_diag(
                "noninteractive_html",
                "display_html output has no visible interactive controls, events, or animation",
                index, check="notebook"))
        light = results.get("__light__")
        if isinstance(light, dict):
            if light.get("error"):
                diagnostics.append(_diag(
                    "non_functional",
                    f"notebook fails in light mode: {light.get('error')}",
                    index, check="notebook", evidence={"error": light.get("error")}))
            else:
                light_raw = light.get("htmls")
                light_htmls = ([item for item in light_raw if isinstance(item, str)]
                               if isinstance(light_raw, list) else [])
                if light_htmls == htmls:
                    diagnostics.append(_diag(
                        "missing_dark_mode",
                        "HTML output is identical in dark and light themes; branch on dark_mode "
                        "so text, background and canvas colors stay readable",
                        index, check="notebook"))
    if not sliders:
        if not htmls and not _has_diag(diagnostics, "non_functional"):
            diagnostics.append(_diag(
                "not_interactive",
                "notebook is not interactive: expose learner controls or render interactive HTML",
                index, check="notebook"))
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
            for key in ("stdout", "figures", "htmls")
        )
        if not changed and not _has_diag(diagnostics, "unbound_control", name):
            diagnostics.append(_diag(
                "unbound_control",
                f"changing slider '{name}' does not change printed or plotted output",
                index, check="notebook", control=name,
                evidence={"control": name, "reason": "no_output_effect"}))
    if len(typed_cells) > 1:
        baseline_cells = baseline.get("cells")
        if isinstance(baseline_cells, list) and len(baseline_cells) == len(typed_cells):
            for cell_index in range(len(typed_cells)):
                cell_changed = False
                for slider in sliders:
                    alternate = results.get(slider["name"])
                    alt_cells = alternate.get("cells") if isinstance(alternate, dict) else None
                    if isinstance(alt_cells, list) and len(alt_cells) == len(typed_cells):
                        if alt_cells[cell_index] != baseline_cells[cell_index]:
                            cell_changed = True
                            break
                if not cell_changed:
                    diagnostics.append(_diag(
                        "noninteractive_cell",
                        f"notebook cell {cell_index} output never changes with any slider; "
                        "remove static recap cells or connect them to a control",
                        index, check="notebook", evidence={"cell_index": cell_index}))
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


def _verify_flashcard(params: Mapping[str, Any], index: int) -> list[Diagnostic]:
    diagnostics: list[Diagnostic] = []
    cloze = params.get("cloze")
    front = params.get("front")
    if isinstance(cloze, str) and isinstance(front, str) and cloze.strip():
        if cloze not in front:
            diagnostics.append(_diag(
                "cloze_not_in_front", "flashcard cloze must appear in its front text",
                index, check="flashcard", field="cloze", evidence={"cloze": cloze}))
    return diagnostics


def _verify_conjugation(params: Mapping[str, Any], index: int) -> list[Diagnostic]:
    diagnostics: list[Diagnostic] = []
    forms = params.get("forms")
    if not isinstance(forms, list):
        return diagnostics
    seen: set[str] = set()
    duplicates: list[str] = []
    for form in forms:
        if not isinstance(form, Mapping):
            continue
        label = form.get("label")
        if not isinstance(label, str) or not label.strip():
            diagnostics.append(_diag(
                "empty_form_label", "conjugation form labels must be non-empty",
                index, check="conjugation", field="forms", evidence={"label": label}))
            continue
        normalized = label.strip().casefold()
        if normalized in seen:
            duplicates.append(label.strip())
        seen.add(normalized)
    if duplicates:
        diagnostics.append(_diag(
            "duplicate_form_label",
            f"conjugation form labels must be unique: {', '.join(duplicates)}",
            index, check="conjugation", field="forms", evidence={"labels": duplicates}))
    return diagnostics


def _jaccard(left: set[str], right: set[str]) -> float:
    if not left and not right:
        return 0.0
    union = left | right
    if not union:
        return 0.0
    return len(left & right) / len(union)


def _spec_slider_names(spec: Mapping[str, Any]) -> set[str]:
    params = spec.get("params")
    if not isinstance(params, Mapping):
        return set()
    raw = params.get("sliders")
    if not isinstance(raw, list):
        return set()
    names: set[str] = set()
    for item in raw:
        if isinstance(item, str):
            names.add(item)
        elif isinstance(item, Mapping) and isinstance(item.get("name"), str):
            names.add(item["name"])
    return names


def _strip_python_comments(source: str) -> str:
    try:
        tokens = list(tokenize.generate_tokens(io.StringIO(source).readline))
        kept = [token for token in tokens if token.type != tokenize.COMMENT]
        return str(tokenize.untokenize(kept))
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return re.sub(r"#[^\n]*", "", source)


def _spec_code(spec: Mapping[str, Any]) -> str:
    widget = spec.get("widget")
    params = spec.get("params")
    if not isinstance(params, Mapping):
        return ""
    if widget == "notebook":
        cells = params.get("cells")
        if not isinstance(cells, list):
            return ""
        source = "\n".join(cell for cell in cells if isinstance(cell, str))
        return re.sub(r"\s+", "", _strip_python_comments(source)).lower()
    if widget == "function_plot":
        expr = params.get("expr")
        if not isinstance(expr, str):
            return ""
        return re.sub(r"\s+", "", expr).lower()
    return ""


def _code_similarity(left: Mapping[str, Any], right: Mapping[str, Any]) -> float | None:
    code_left = _spec_code(left)
    code_right = _spec_code(right)
    if not code_left and not code_right:
        return None
    if not code_left or not code_right:
        return 0.0
    if code_left == code_right:
        return 1.0
    return SequenceMatcher(None, code_left, code_right).ratio()


def _slider_similarity(left: Mapping[str, Any], right: Mapping[str, Any]) -> float | None:
    names_left = _spec_slider_names(left)
    names_right = _spec_slider_names(right)
    if not names_left and not names_right:
        return None
    if not names_left or not names_right:
        return 0.0
    return _jaccard(names_left, names_right)


def spec_similarity(a: Mapping[str, Any], b: Mapping[str, Any]) -> float:
    claim = _jaccard(_spec_claim_tokens(a), _spec_claim_tokens(b))
    components: list[tuple[float, float]] = [(claim, 0.55)]
    code = _code_similarity(a, b)
    if code is not None:
        components.append((code, 0.30))
    slider = _slider_similarity(a, b)
    if slider is not None:
        components.append((slider, 0.15))
    total_weight = sum(weight for _value, weight in components)
    if total_weight <= 0:
        return 0.0
    score = sum(value * weight for value, weight in components) / total_weight
    kind_a = str(a.get("widget") or "").strip().lower()
    kind_b = str(b.get("widget") or "").strip().lower()
    if kind_a and kind_b and kind_a != kind_b:
        score *= 0.75
    return max(0.0, min(1.0, score))


def specs_are_duplicates(a: Mapping[str, Any], b: Mapping[str, Any]) -> bool:
    kind_a = str(a.get("widget") or "").strip().lower()
    kind_b = str(b.get("widget") or "").strip().lower()
    claim = _jaccard(_spec_claim_tokens(a), _spec_claim_tokens(b))
    code = _code_similarity(a, b)
    slider = _slider_similarity(a, b)
    score = spec_similarity(a, b)
    if kind_a and kind_a == kind_b:
        if code is not None and code >= 0.92:
            return True
        if claim >= 0.9:
            return True
        if claim >= 0.7 and score >= SPEC_DUPLICATE_THRESHOLD:
            return True
        if score >= SPEC_DUPLICATE_THRESHOLD and (
            code is None or code >= 0.6 or (slider is not None and slider >= 0.75)
        ):
            return True
        return False
    return claim >= 0.9 and score >= SPEC_DUPLICATE_THRESHOLD


def find_duplicate_specs(specs: Sequence[Mapping[str, Any]]) -> list[Diagnostic]:
    diagnostics: list[Diagnostic] = []
    for later_index, later in enumerate(specs):
        for earlier_index in range(later_index):
            earlier = specs[earlier_index]
            if specs_are_duplicates(earlier, later):
                similarity = spec_similarity(earlier, later)
                diagnostics.append(_diag(
                    "duplicate_widget",
                    f"widget {later_index} duplicates widget {earlier_index}",
                    later_index, check="duplicates",
                    evidence={
                        "duplicate_of": earlier_index,
                        "similarity": round(similarity, 4),
                    }))
                break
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
        elif widget == "flashcard":
            diagnostics.extend(_verify_flashcard(params, index or 0))
        elif widget == "conjugation":
            diagnostics.extend(_verify_conjugation(params, index or 0))
    diagnostics.extend(check_explanation_style(data, index=index))
    if require_placement:
        diagnostics.extend(check_placement(
            data, index, duration=duration, frames=frames, frame_bytes=frame_bytes,
            transcript=transcript))
        if check_claims and transcript is not None:
            diagnostics.extend(check_claim_grounding(
                data, transcript=transcript, index=index))
            diagnostics.extend(check_unintroduced_terms(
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
        if item.get("code") in ("unbound_control", "non_functional", "stub_or_placeholder",
                                 "noninteractive_cell", "cell_without_output",
                                 "noninteractive_html", "not_interactive", "missing_dark_mode",
                                 "meta_explanation", "misattributed_explanation",
                                 "third_person_copy")
    ]


def notebook_interaction_style(spec: Mapping[str, Any]) -> str:
    if spec.get("widget") != "notebook":
        return str(spec.get("widget") or "unknown")
    params = spec.get("params")
    params_map: Mapping[str, Any] = params if isinstance(params, Mapping) else {}
    cells = params_map.get("cells")
    if isinstance(cells, list) and any(
            isinstance(cell, str) and "display_html" in cell for cell in cells):
        joined = "\n".join(cell for cell in cells if isinstance(cell, str))
        if re.search(r"type\s*=\s*['\"]?range|type\s*=\s*[a-z]+\s+[^>]*range", joined, re.I):
            return "html-sliders"
        return "html"
    sliders = params_map.get("sliders")
    if isinstance(sliders, list) and sliders:
        return "sliders"
    return "static"
