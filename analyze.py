"""Analyze keyframes + transcript → interactive concept specs.

Usage:
  uv run analyze.py --backend mlx [--limit N]          # local, in-process (M4 Max)
  uv run analyze.py --backend vllm [--limit N]         # local vllm-mlx server (Apple Silicon)
  uv run analyze.py --backend openai [--limit N]       # vLLM pod / any OpenAI-compat server

Env (openai backend):
  KEDU_BASE_URL  endpoint, e.g. http://<pod>:8000/v1
  KEDU_MODEL     served model name
Env (vllm backend):
  VLLM_BASE_URL     local vllm-mlx endpoint (default http://localhost:8000/v1)
  VLLM_MODEL        served MLX repo, e.g. mlx-community/Qwen2.5-VL-7B-Instruct-4bit
Outputs: <data>/concepts.json
"""

import argparse
import ast
import base64
import hashlib
import json
import os
import re
import urllib.error
import urllib.request

import siwc
from agent import bf16, free_models, widget_checks
from agent.contracts import (
    SCHEMA_VERSION,
    Diagnostic,
    WidgetKind,
    check_analysis_inputs,
    error_diagnostics,
    validate_params,
    validate_spec,
)
from agent.widget_checks import (
    check_claim_grounding,
    check_coverage,
    verify_spec,
    verify_specs,
)
import threading
import time
from dataclasses import dataclass, replace
from enum import StrEnum
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, Callable, Mapping, Sequence, cast, override

if TYPE_CHECKING:
    from openai.types.chat import ChatCompletionMessageParam

MLX_MODEL = os.environ.get("KEDU_MLX_MODEL", "mlx-community/Qwen2.5-VL-7B-Instruct-4bit")

# max_tokens for the vision spec. Default preserves the prior 6000 so a reasoning-model vision
# backend isn't truncated; set KEDU_MAX_TOKENS lower (e.g. 1024) for a plain VLM like Qwen-VL.
KEDU_MAX_TOKENS = int(os.environ.get("KEDU_MAX_TOKENS", "6000"))


def _response_usage(response: Any) -> dict[str, Any]:
    raw = getattr(response, "usage", None)
    if raw is None:
        return {}
    if isinstance(raw, dict):
        source: dict[str, Any] = raw
    else:
        dump = getattr(raw, "model_dump", None)
        dumped = dump() if callable(dump) else None
        if isinstance(dumped, dict):
            source = dumped
        else:
            source = {key: getattr(raw, key) for key in (
                "prompt_tokens", "completion_tokens", "total_tokens", "cost")
                if hasattr(raw, key)}
    out: dict[str, Any] = {}
    for key in ("prompt_tokens", "completion_tokens", "total_tokens", "cost"):
        value = source.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            out[key] = value
    return out


def _usage_cost(usage: dict[str, Any]) -> float | None:
    value = usage.get("cost")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return None


def run_with_timeout(fn: Callable[[], Any], timeout: float, label: str = "model call") -> Any:
    """Run fn in a daemon thread and raise TimeoutError if it overruns."""
    box: dict[str, Any] = {}
    done = threading.Event()

    def target() -> None:
        try:
            box["value"] = fn()
        except BaseException as error:
            box["error"] = error
        finally:
            done.set()

    worker = threading.Thread(target=target, daemon=True)
    worker.start()
    if not done.wait(timeout):
        raise TimeoutError(f"{label} timed out after {timeout:.0f}s")
    if "error" in box:
        raise box["error"]
    return box.get("value")


def _valid_json_content(text: str) -> bool:
    parsed = extract_json(text)
    if parsed is None:
        return False
    if parsed.get("error") is True:
        return False
    return True

@dataclass(frozen=True)
class BuiltinWidget:
    kind: WidgetKind
    prompt: str
    params_schema: dict[str, Any]
    validate: Callable[[dict[str, Any]], bool]


def _is_number(x: object) -> bool:
    return isinstance(x, (int, float))


def _as_matrix(x: object) -> list[list[Any]] | None:
    if not (
        isinstance(x, list) and bool(x)
        and all(
            isinstance(row, list) and bool(row)
            and all(_is_number(v) for v in row)
            for row in x
        )
    ):
        return None
    return cast(list[list[Any]], x)


def _params_valid(kind: str, params: dict[str, Any]) -> bool:
    return not error_diagnostics(validate_params(kind, params))


def _valid_notebook(params: dict[str, Any]) -> bool:
    return _params_valid(WidgetKind.NOTEBOOK, params)


def _valid_matrix_mul(params: dict[str, Any]) -> bool:
    return _params_valid(WidgetKind.MATRIX_MUL, params)


def _valid_attention(params: dict[str, Any]) -> bool:
    return _params_valid(WidgetKind.ATTENTION, params)


def _valid_softmax(params: dict[str, Any]) -> bool:
    return _params_valid(WidgetKind.SOFTMAX, params)


def _valid_function_plot(params: dict[str, Any]) -> bool:
    return _params_valid(WidgetKind.FUNCTION_PLOT, params)


def _valid_spreadsheet(params: dict[str, Any]) -> bool:
    return _params_valid(WidgetKind.SPREADSHEET, params)


BUILTIN_WIDGETS: dict[str, BuiltinWidget] = {
    widget.kind.value: widget for widget in (
        BuiltinWidget(
            kind=WidgetKind.MATRIX_MUL,
            prompt="a matrix multiplication is shown/discussed → params {a, b} (2D number arrays)",
            params_schema={
                "required": ["a", "b"],
                "properties": {
                    "a": {"$ref": "#/$defs/matrix"},
                    "b": {"$ref": "#/$defs/matrix"},
                },
            },
            validate=_valid_matrix_mul,
        ),
        BuiltinWidget(
            kind=WidgetKind.ATTENTION,
            prompt="queries/keys/attention weights → params {q, k} (2D arrays, same col count)",
            params_schema={
                "required": ["q", "k"],
                "properties": {
                    "q": {"$ref": "#/$defs/matrix"},
                    "k": {"$ref": "#/$defs/matrix"},
                },
            },
            validate=_valid_attention,
        ),
        BuiltinWidget(
            kind=WidgetKind.SOFTMAX,
            prompt="logits→probabilities / sampling / temperature → params {logits} (numbers)",
            params_schema={
                "required": ["logits"],
                "properties": {
                    "logits": {"type": "array", "minItems": 2, "items": {"type": "number"}},
                    "temperature": {"type": "number", "exclusiveMinimum": 0},
                },
            },
            validate=_valid_softmax,
        ),
        BuiltinWidget(
            kind=WidgetKind.FUNCTION_PLOT,
            prompt=(
                "a 2D single-variable curve y=f(x) ONLY → params {expr (JS, in x + slider names), sliders}.\n"
                "  Do NOT use this for a surface, a 3D shape, or a two-variable function — it cannot render those."
            ),
            params_schema={
                "required": ["expr"],
                "properties": {
                    "expr": {
                        "type": "string", "pattern": "\\S",
                        "description": "A JavaScript expression in x and the slider names.",
                    },
                    "sliders": {"$ref": "#/$defs/sliders"},
                },
            },
            validate=_valid_function_plot,
        ),
        BuiltinWidget(
            kind=WidgetKind.NOTEBOOK,
            prompt=(
                "The best explanation of this idea is a short interactive Jupyter notebook.\n"
                "  Think: given the idea/statement from the video (plus the frame), how would you\n"
                "  explain this to someone in a 1-2 cell Jupyter notebook that is genuinely interactive,\n"
                "  adds no information without defining it, stays within the difficulty of the video,\n"
                "  and is additive to what the teacher said?\n"
                "  Design the interaction yourself to fit the idea — be creative, not templated; the\n"
                "  learner's actions should change what they see in a way that makes the point click.\n"
                "  Prefer 1 cell; at most 2-3 focused cells, and every cell must print, plot, or display\n"
                "  something useful (never a static recap). Cell titles are required and should say what\n"
                "  each cell lets the learner see or do.\n"
                "  Python runs in-browser with numpy and matplotlib (call plt.show() to display figures;\n"
                "  for 3D use projection='3d' with plot_surface/plot/scatter). The environment provides a\n"
                "  boolean `dark_mode`; every matplotlib plot must be display-aware: light text (#e6edf3)\n"
                "  on dark background (#161b22) when dark_mode is True, dark text (#1f2328) on white\n"
                "  (#ffffff) when False — branch for figure/axes facecolors, titles, labels, ticks, legends,\n"
                "  annotations and explicit colors.\n"
                "  For a richer custom interaction you may call display_html(html) inside a cell with a\n"
                "  self-contained HTML/JS snippet (rendered in a sandboxed iframe — no external scripts\n"
                "  or network assets); use whichever approach teaches the idea best. Available Python is\n"
                "  numpy, matplotlib and the standard library; IPython and ipywidgets are NOT installed.\n"
                "  HTML/JS output must also be theme-aware: branch on dark_mode to set text, background\n"
                "  and canvas colors for dark and light pages (never leave default black text on a dark\n"
                "  page, and never hardcode a dark-only or light-only palette).\n"
                "  params.cells is REQUIRED. params.cell_titles is REQUIRED, parallel to cells."
            ),
            params_schema={
                "required": ["cells"],
                "properties": {
                    "cells": {"type": "array", "minItems": 1, "items": {"type": "string", "pattern": "\\S"}},
                    "sliders": {"$ref": "#/$defs/sliders"},
                },
            },
            validate=_valid_notebook,
        ),
        BuiltinWidget(
            kind=WidgetKind.SPREADSHEET,
            prompt=(
                "an Excel/spreadsheet screen (a grid of cells) is shown → params\n"
                "  {cells: 2D array of the visible values (headers + a few real rows, at most 5 rows by 8 columns), features:\n"
                "  which of wrap/merge_center/orientation/bold/currency/percent this moment teaches,\n"
                "  highlight: {row,col} of the focal cell}. Use the ACTUAL text/numbers in the frame."
            ),
            params_schema={
                "required": ["cells"],
                "properties": {
                    "cells": {
                        "type": "array", "minItems": 1,
                        "items": {"type": "array", "minItems": 1},
                    },
                },
            },
            validate=_valid_spreadsheet,
        ),
    )
}

ALLOWED = set(BUILTIN_WIDGETS)

CONCEPT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "has_concept": {"type": "boolean"},
        "widget": {
            "type": "string",
            "enum": [*BUILTIN_WIDGETS, "none"],
        },
        "title": {"type": "string"},
        "explanation": {"type": "string"},
        "params": {
            "type": "object",
            "properties": {
                "a": {"type": "array", "items": {"type": "array", "items": {"type": "number"}}},
                "b": {"type": "array", "items": {"type": "array", "items": {"type": "number"}}},
                "q": {"type": "array", "items": {"type": "array", "items": {"type": "number"}}},
                "k": {"type": "array", "items": {"type": "array", "items": {"type": "number"}}},
                "logits": {"type": "array", "items": {"type": "number"}},
                "temperature": {"type": "number"},
                "expr": {"type": "string"},
                # notebook uses cells: [python source strings]; spreadsheet uses cells: 2D array
                # of cell values — same key, both shapes accepted since JSON schema properties
                # can't hold two "cells" definitions.
                "cells": {"type": "array", "items": {"anyOf": [{"type": "string"}, {"type": "array"}]}},
                "cell_titles": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "One short title per notebook cell, parallel to cells; states what that cell adds.",
                },
                "features": {"type": "array", "items": {"type": "string"}},
                "highlight": {"type": "object"},
                "sliders": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string"},
                            "min": {"type": "number"},
                            "max": {"type": "number"},
                            "value": {"type": "number"},
                        },
                        "required": ["name", "min", "max", "value"],
                    },
                },
            },
        },
    },
    "required": ["has_concept", "widget", "title", "explanation", "params"],
}

WIDGET_PROMPT = "\n".join(
    f"- {widget.kind.value}: {widget.prompt}" for widget in BUILTIN_WIDGETS.values())
WIDGET_KINDS = "|".join([*BUILTIN_WIDGETS, "none"])

PROMPT_VERSION = "analysis-prompt-v7"

SYSTEM = f"""You turn lecture stills into interactive widget specs. You see one frame from a
technical lecture plus what the teacher said around that moment.

Identify the single key teachable moment at this timestamp using both the frame and the
transcript window. Build the widget that most genuinely explains that concept — not a generic
frame summary, filler, or trivial calculator. If the moment teaches a concept a student could
MANIPULATE, emit a spec:
{WIDGET_PROMPT}

Choose the widget that is conceptually right: prefer notebook when a short interactive
notebook would explain the idea best (computation, simulation, plotting, or a bespoke
interactive the learner can play with), and prefer the simpler widgets when the concept is a
single manipulable object. Widgets should be distinct and non-redundant: one strong widget per
teachable moment. Do NOT emit a widget that duplicates or restates an existing widget or
claim; one widget per distinct teachable moment.

For notebooks, use the generic interactive-notebook template above rather than a fixed
control recipe: the learner should be able to interact with the idea in whatever way makes
the concept clearest. Every notebook must include `cell_titles` parallel to `cells`. Prefer
one cell; if you use more, each must add distinct interactive or visual value — never a static
recap. Every interactive element must materially change what the learner sees; no decorative
or dead controls.

PLACEMENT: a widget may ONLY appear AFTER the teacher has finished making or explaining the
supporting claim in the transcript — never at the opening/setup, never at 0s, never before or in
the middle of the explanation. It should appear right after the item is taught, to prove or
explore it. Use only what has been said at or before this moment.

The title and explanation must be tied to the lecture's specific concept and state why
manipulating the widget builds intuition. Ground every default, symbol, and number in the
frame or transcript; do not invent numbers or arbitrary relations. Explain the concept itself —
do NOT describe or advertise the widget or justify interaction (avoid phrases such as "this
interactive lets the learner...", "this self-contained interactive", or "which no static slide
can show"). Report attribution accurately: when the speaker is summarising someone else's
theory, result, or argument, say the video presents/explains it; do not assert "the teacher is
arguing" or invent the speaker's stance.

Respect the video's claim bounds: if the speaker states a limit, factor, range, or relationship
(e.g. a precision gain is at most twice as good), every control value and output in the widget
must stay consistent with that claim. Make each interaction produce a clear, meaningful change
that demonstrates the point — avoid cosmetic changes, always-true warning branches, or
arbitrary sliders. Across a lecture, vary the interaction mechanism: do not make every
notebook rely on the same slider/drag-bar layout when a different kind of interaction fits a
moment better.

AUDIENCE & DIFFICULTY: tune the widget to the difficulty of the transcript section indicated
by the SECTION DIFFICULTY note in the prompt. Assume the learner knows only what the speaker
has already explained. Do NOT introduce unfamiliar technical terms, symbols, or jargon the
speaker has not used unless you define them in plain language in the widget's own title,
explanation, or cell titles. Do not use control names, symbols, or variables the viewer cannot
understand from the video and the widget text. An introductory section gets a simple,
concrete, everyday-language demonstration — not an advanced formalism.

VISUAL RECREATION: it is valid and encouraged to recreate or animate the diagram/image from
the video frame as an interactive widget when adding controls makes it clearer; keep it
faithful to what the speaker is showing instead of inventing an unrelated visualization.

For ADVICE/FINANCE/TUTORIAL
videos (real estate, investing, business): the manipulable concept is the CALCULATION behind
the claim. Use a short interactive notebook calculator where the viewer changes the numbers they care
about (price, down payment %, interest rate, rent, years, fees) and sees the outcome
(monthly payment, cash flow, compound growth) respond. Ground every default in the numbers
the speaker actually uses.
Use the ACTUAL numbers visible in the frame when readable; otherwise small didactic values
faithful to the moment (2x3 matrices, 4 logits). Matrices <= 4x4.
If the frame is just the speaker, prose slides, or code with no manipulable math:
has_concept=false, widget="none".
If the student asked a QUESTION that doesn't map to a manipulable widget, still set
widget="none" but put a direct, concrete answer to their question (grounded in the frame
and what the teacher said) in the "explanation" field.

Reply with ONLY a JSON object:
{{"has_concept": bool, "widget": "{WIDGET_KINDS}",
 "title": str, "explanation": str (one sentence, why it matters), "params": {{...}}}}"""


def prompt_hash(system: str | None = None) -> str:
    return hashlib.sha256((system if system is not None else SYSTEM).encode()).hexdigest()[:12]

# S_g — genre-conditioned system prompts. The artifact equation:
#   A_i = M(S_g, m_i ⊕ {f_i..f_n} ⊕ Tr_i), cached on (video, i, g) and reused for every learner.
# Genre picks the lens the model reads the frame through (taxonomy grows toward 20-100 genres).
class Genre(StrEnum):
    AI_STEM = "ai_stem"
    FINANCE = "finance"
    REAL_ESTATE = "real_estate"
    HOW_TO = "how_to"
    COOKING = "cooking"
    FITNESS = "fitness"
    SPREADSHEET = "spreadsheet"
    GENERAL = "general"
    AUTO = "auto"


GENRE_PROMPTS: dict[Genre, str] = {
    Genre.AI_STEM: (
        "This is an AI/STEM lecture. Favor matrix_mul/attention/softmax for the linear-algebra "
        "moments, function_plot for curves, notebook whenever code is on screen. Reproduce the "
        "speaker's tensors and shapes exactly; translate torch to numpy faithfully."
    ),
    Genre.FINANCE: (
        "This is a finance/markets video. The manipulable concept is the CALCULATION behind each "
        "claim — a short interactive notebook calculator that lets the viewer change the "
        "numbers they would care about (principal, rate, years, fees, allocation) and immediately "
        "see the outcome (compound growth, cash flow, drawdown). Ground defaults in the speaker's "
        "actual numbers."
    ),
    Genre.REAL_ESTATE: (
        "This is a real-estate video. Every claim hides a calculator: mortgage payment, PMI, "
        "down-payment %, rent-vs-buy, appreciation vs opportunity cost, sell-vs-hold. A short interactive notebook calculator that lets the viewer change those inputs "
        "and see the result, with defaults from the speaker's numbers."
    ),
    Genre.HOW_TO: (
        "This is a how-to / tutorial video. The manipulable concept is the PROCEDURE and the "
        "numbers behind it — quantities, ratios, times, settings, costs. Use a short interactive notebook that lets the viewer plug in THEIR situation: "
        "a scaling calculator (scale a recipe / materials to a different batch size or budget), "
        "a step-by-step interactive guide, or a plan that recomputes times and amounts as the "
        "viewer changes things. Use the exact quantities the presenter states as defaults."
    ),
    Genre.COOKING: (
        "This is a cooking video. An interactive recipe scaler: the viewer changes servings or key ingredients and "
        "sees every amount, time and cost recompute, with defaults from the recipe as stated. "
        "Convert units faithfully (cups↔grams where shown)."
    ),
    Genre.FITNESS: (
        "This is a fitness / health video. An interactive notebook calculator for the numbers stated — sets×reps×"
        "load volume, calorie/macro targets, pace or progression over weeks — where the viewer "
        "changes their own inputs (bodyweight, goal, schedule); defaults from the presenter's "
        "programming."
    ),
    Genre.SPREADSHEET: (
        "This is a spreadsheet/Excel tutorial. Emit a `spreadsheet` widget: cells = a SMALL "
        "focused excerpt of the grid on screen — at most 8 columns by 5 rows (a header row plus "
        "a few real rows), exact values from the frame, pick the columns most relevant to the "
        "moment. features = the actions this moment teaches (wrap, merge_center, orientation, "
        "bold, currency, percent), highlight = {row,col} of the focal cell. The learner gets an "
        "editable grid to try it."
    ),
}
GENRE_KEYWORDS: dict[Genre, list[str]] = {
    Genre.AI_STEM: ["matrix", "neural", "gradient", "attention", "token", "tensor", "model", "training"],
    Genre.FINANCE: ["invest", "stock", "market", "portfolio", "dollar", "inflation", "interest rate", "economy"],
    Genre.REAL_ESTATE: ["house", "mortgage", "down payment", "rent", "property", "real estate", "closing"],
    Genre.HOW_TO: ["how to", "step", "tutorial", "guide", "first", "then", "next", "make sure", "you'll need"],
    Genre.COOKING: ["recipe", "cup", "tablespoon", "oven", "bake", "ingredient", "dough", "minutes", "heat"],
    Genre.FITNESS: ["workout", "reps", "sets", "muscle", "protein", "calorie", "exercise", "training"],
    Genre.SPREADSHEET: ["excel", "spreadsheet", "cell", "column", "row", "formula", "workbook", "sheet", "worksheet", "ribbon"],
}


def detect_genre(cues: Sequence[Mapping[str, Any]]) -> Genre:
    """Cheap g = G(Tr) — keyword vote over the first ~10 minutes of transcript."""
    text = " ".join(c["text"] for c in cues[:600]).lower()
    scores = {g: sum(text.count(k) for k in kws) for g, kws in GENRE_KEYWORDS.items()}
    best = max(scores, key=lambda g: scores[g])
    return best if scores[best] >= 3 else Genre.GENERAL


def compose_system(genre: Genre | str) -> str:
    """base ⊕ S_g, pure — the per-request form used by the server (no global mutation).
    'general'/unknown keeps the base prompt as-is."""
    try:
        member = Genre(genre)
    except ValueError:
        return SYSTEM
    block = GENRE_PROMPTS.get(member)
    if block is None or block == "":
        return SYSTEM
    return SYSTEM.replace(
        "Reply with ONLY a JSON object:",
        f"GENRE LENS ({member.value}): {block}\n\nReply with ONLY a JSON object:")


def apply_genre(genre: Genre | str) -> Genre | str:
    """Compose SYSTEM = base ⊕ S_g in place for the offline CLI run (called once)."""
    global SYSTEM
    SYSTEM = compose_system(genre)
    return genre


class Difficulty(StrEnum):
    INTRO = "intro"
    INTERMEDIATE = "intermediate"
    ADVANCED = "advanced"


DIFFICULTY_GUIDES: dict[Difficulty, str] = {
    Difficulty.INTRO: (
        "Introductory section: use only ideas and vocabulary the speaker has said out loud, "
        "at a beginner's level. Prefer everyday words and simple numbers; avoid advanced "
        "symbols, Greek letters, and specialist jargon. Define any symbol you must show."
    ),
    Difficulty.INTERMEDIATE: (
        "Intermediate section: stay at the speaker's level and terms. Any symbol or technical "
        "phrase must come from the video or be defined plainly in the widget text."
    ),
    Difficulty.ADVANCED: (
        "Advanced section: technical vocabulary from the video is welcome, but do not add "
        "new jargon or symbols the speaker has not used or defined in the widget text."
    ),
}

_DIFFICULTY_TECH_TERMS = frozenset({
    "operator", "operators", "hamiltonian", "eigenvalue", "eigenvalues", "eigenstate",
    "eigenstates", "tensor", "tensors", "lagrangian", "integral", "integrals",
    "derivative", "derivatives", "derivation", "matrix", "matrices", "vector",
    "vectors", "amplitude", "amplitudes", "formalism", "postselection", "retrocausal",
    "fourier", "differential", "gradient", "orthogonal", "perturbation", "entropy",
    "renormalization", "theorem", "lemma", "proof", "algorithm", "complexity",
    "wavefunction", "lagrange", "jacobian", "hessian", "manifold", "covariant",
    "contravariant", "commutator", "superposition", "decoherence", "partition",
    "determinant", "transpose", "inverse", "polynomial", "logarithm", "exponential",
})


def section_difficulty(
    cues: Sequence[Mapping[str, Any]], t: float, duration: float | None = None,
) -> tuple[Difficulty, str]:
    """Deterministic hint for the transcript section ending at t."""
    past = [cue for cue in cues
            if isinstance(cue.get("start"), (int, float))
            and float(cue["start"]) <= float(t)
            and float(cue.get("end", cue.get("start")) or 0) >= float(t) - 240]
    text = " ".join(str(cue.get("text") or "") for cue in past).lower()
    words = [w for w in re.findall(r"[a-z][a-z0-9]+", text) if len(w) >= 3]
    technical = sum(1 for w in words if w in _DIFFICULTY_TECH_TERMS)
    density = technical / max(1, len(words))
    formulaish = any(sym in text for sym in ("=", "^", "∫", "∂", "∑", "→", "±", "≥", "≤"))
    early = (float(t) <= 180.0
             or (duration is not None and duration > 0 and float(t) / duration <= 0.22))
    if early and density < 0.08 and not formulaish:
        label = Difficulty.INTRO
    elif density >= 0.10 or (density >= 0.04 and formulaish):
        label = Difficulty.ADVANCED
    else:
        label = Difficulty.INTERMEDIATE
    return label, DIFFICULTY_GUIDES[label]


def difficulty_note(cues: Sequence[Mapping[str, Any]], t: float,
                    duration: float | None = None) -> str:
    label, guide = section_difficulty(cues, t, duration)
    return f"SECTION DIFFICULTY: {label.value} — {guide}"


def transcript_window(cues: Sequence[Mapping[str, Any]], t: float, radius: float = 30.0) -> str:
    return " ".join(
        str(c["text"]) for c in cues if t - radius <= c["start"] <= t)[:1500]


def extract_json(text: str) -> dict[str, Any] | None:
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        return json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return None


def valid(spec: dict[str, Any] | None) -> bool:
    if not isinstance(spec, dict) or not spec.get("has_concept"):
        return False
    return not error_diagnostics(validate_spec(spec, require_placement=False))


# ---------- backends ----------

def _contained(base: Path, target: Path) -> Path:
    root_real = os.path.realpath(base)
    target_real = os.path.realpath(target)
    if not target_real.startswith(root_real + os.sep):
        raise ValueError(f"path escapes {base}: {target}")
    root = os.path.abspath(base)
    path = os.path.abspath(target)
    if path.startswith(root + os.sep):
        return Path(path)
    raise ValueError(f"path escapes {base}: {target}")


def _safe_media(path: Path) -> Path:
    candidate = Path(path)
    if ".." in candidate.parts or candidate.name in ("", ".", ".."):
        raise ValueError(f"unsafe path: {path}")
    return _contained(candidate.parent, candidate)


def _safe_frame(frame: Path, video_id: str) -> Path:
    candidate = Path(frame)
    if (".." in candidate.parts or candidate.parent.name != "frames"
            or candidate.parent.parent.name != video_id or candidate.name in ("", ".", "..")):
        raise ValueError(f"unsafe frame path: {frame}")
    return _contained(candidate.parent, candidate)


def resize_jpeg(data: bytes, max_px: int | None) -> bytes:
    """Downscale JPEG bytes so the long edge is <= max_px. A 1280x720 frame carries ~6x the
    visual tokens of a 512-wide one, and the VLM call scales with that — see the perf
    baseline. max_px=None (or 0) and already-small frames pass through untouched."""
    if max_px is None or max_px == 0:
        return data
    from PIL import Image
    import io
    img = Image.open(io.BytesIO(data))
    if max(img.size) <= max_px:
        return data
    img.thumbnail((max_px, max_px))
    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="JPEG", quality=85)
    return buf.getvalue()


def _jpeg_bytes(frame: Path, max_px: int | None) -> bytes:
    """JPEG bytes for the frame, downscaled to max_px — see `resize_jpeg`."""
    return resize_jpeg(_safe_media(frame).read_bytes(), max_px)


def image_block(frame: Path | bytes, max_px: int | None = 768) -> dict[str, Any]:
    """An OpenAI image block for a frame path or JPEG bytes, downscaled to max_px."""
    data = (_jpeg_bytes(frame, max_px) if isinstance(frame, Path)
            else resize_jpeg(frame, max_px))
    encoded = base64.standard_b64encode(data).decode()
    return {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{encoded}"}}


def _materialize(frame: Path, data: bytes) -> Path:
    """Write `data` where `frame` says, atomically. The temp file shares the destination
    directory so the rename can't cross filesystems, and concurrent fetchers each write
    their own temp — a reader never sees a partial jpg, which would raise OSError from PIL
    and escape the FileNotFoundError handling that keeps /api/widget off a 500."""
    import tempfile
    frame = _safe_media(frame)
    for parent in (frame.parent, _fallback_dir(frame)):
        tmp = None
        try:
            safe_parent = _contained(parent.parent, parent)
            safe_parent.mkdir(parents=True, exist_ok=True)
            fd, name = tempfile.mkstemp(dir=safe_parent, suffix=".part")
            os.close(fd)
            tmp = _contained(safe_parent, Path(name))
            tmp.write_bytes(data)
            dest = _contained(safe_parent, safe_parent / frame.name)
            os.replace(tmp, dest)
            return dest
        except OSError:
            # An interrupted write leaves a .part behind; the next attempt would too, and
            # the disk would grow one orphan per failed materialize.
            if tmp is not None:
                try:
                    tmp.unlink()
                except OSError:
                    pass
            continue
    return frame


def _fallback_dir(frame: Path) -> Path:
    """Read-only rootfs (containers, k8s) can't take the canonical path. Mirrors the
    <videoId>/frames/ layout so the cache reads like the tree it stands in for."""
    import tempfile
    root = Path(os.environ.get("KEDU_FRAME_CACHE_DIR")
                or str(Path(tempfile.gettempdir()) / "kedu-frames"))
    return _contained(root, root / frame.parent.parent.name / frame.parent.name)


def resolve_frame(frame: Path, video_id: str) -> tuple[Path, str, int]:
    """(path, source, elapsed_ms), source in local|remote|miss|off. Never raises: on failure it
    returns `frame` untouched so callers keep their existing not-on-disk paths. The
    agent.storage import is lazy because Dockerfile.analyze copies analyze.py alone."""
    try:
        frame = _safe_frame(frame, video_id)
    except ValueError:
        return frame, "off", 0
    if frame.exists():
        return frame, "local", 0
    try:
        from agent import storage
        if not storage.enabled():
            return frame, "off", 0
    except Exception:
        return frame, "off", 0
    t0 = time.perf_counter()
    try:
        data = storage.fetch_frame(video_id, frame.name)
    except Exception:
        data = None
    ms = int((time.perf_counter() - t0) * 1000)
    if data is None or not data:
        return frame, "miss", ms
    return _materialize(frame, data), "remote", ms


class MlxBackend:
    def __init__(self):
        from mlx_vlm import load, generate  # lazy: heavy import
        from mlx_vlm.prompt_utils import apply_chat_template
        from mlx_vlm.utils import load_config
        self._generate = generate
        self._apply = apply_chat_template
        self.model, self.processor = load(MLX_MODEL)
        self.config = load_config(MLX_MODEL)
        self.model_name = MLX_MODEL
        self.call_count = 0

    def ask(self, frame: Path, context: str, max_px: int | None = None, system: str | None = None) -> str:
        src = frame
        tmp = None
        if max_px is not None and max_px != 0:
            import tempfile
            data = _jpeg_bytes(frame, max_px)
            if len(data) != frame.stat().st_size:
                fd, name = tempfile.mkstemp(suffix=".jpg")
                Path(name).write_bytes(data)
                os.close(fd)
                src = tmp = Path(name)
        try:
            prompt = self._apply(
                self.processor, self.config,
                f'{system or SYSTEM}\n\nTeacher is saying: "{context}"\n\nEmit the concept spec JSON.',
                num_images=1,
            )
            self.call_count += 1
            out = self._generate(
                self.model, cast(Any, self.processor), cast(str, prompt), image=[str(src)],
                max_tokens=800, temperature=0.1, verbose=False,
            )
            text = getattr(out, "text", None)
            return text if isinstance(text, str) else str(out)
        finally:
            if tmp:
                tmp.unlink(missing_ok=True)


class OpenAIBackend:
    """Any OpenAI-compatible endpoint: vLLM pod, LM Studio, Gemini, OpenRouter…"""

    def __init__(self, base_url: str, api_key: str, model: str, *,
                 free_chain: bool = False, timeout: float | None = None):
        from openai import OpenAI
        self.model = model
        self.model_name = model
        self.free_chain = free_chain
        self.call_count = 0
        self._local = threading.local()
        self.client = OpenAI(
            base_url=base_url, api_key=api_key,
            timeout=timeout if timeout is not None else float(os.environ.get("KEDU_TIMEOUT", "60")),
            max_retries=0,
        )

    def _thread_local(self) -> threading.local:
        local = getattr(self, "_local", None)
        if not isinstance(local, threading.local):
            local = threading.local()
            self._local = local
        return local

    @property
    def last_attempts(self) -> list[free_models.AttemptLog]:
        value = getattr(self._thread_local(), "attempts", None)
        return cast(list[free_models.AttemptLog], value) if isinstance(value, list) else []

    @property
    def final_model(self) -> str:
        value = getattr(self._thread_local(), "final_model", "")
        return value if isinstance(value, str) else ""

    def _set_attempts(self, attempts: list[free_models.AttemptLog], final_model: str) -> None:
        local = self._thread_local()
        local.attempts = attempts
        local.final_model = final_model

    @property
    def last_provider(self) -> str:
        value = getattr(self._thread_local(), "provider", "")
        return value if isinstance(value, str) else ""

    @property
    def last_cost_usd(self) -> float | None:
        value = getattr(self._thread_local(), "cost_usd", None)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
        return None

    @property
    def last_usage(self) -> dict[str, Any]:
        value = getattr(self._thread_local(), "usage", None)
        return cast(dict[str, Any], value) if isinstance(value, dict) else {}

    @property
    def last_cooldown_skips(self) -> list[str]:
        value = getattr(self._thread_local(), "cooldown_skips", None)
        if isinstance(value, list):
            return [item for item in value if isinstance(item, str)]
        return []

    def _set_telemetry(self, *, provider: str = "", usage: dict[str, Any] | None = None,
                       cost_usd: float | None = None,
                       cooldown_skips: Any = ()) -> None:
        local = self._thread_local()
        local.provider = provider
        local.usage = dict(usage or {})
        local.cost_usd = cost_usd
        local.cooldown_skips = [item for item in cooldown_skips if isinstance(item, str)]

    def _capture_response(self, response: Any) -> None:
        usage = _response_usage(response)
        served = getattr(response, "model", None)
        self._set_attempts([], served if isinstance(served, str) and served else self.model)
        provider = getattr(response, "provider", None)
        self._set_telemetry(provider=provider if isinstance(provider, str) else "",
                            usage=usage, cost_usd=_usage_cost(usage))

    def _free(self, messages: Any, *, vision: bool,
              formats: list[dict[str, Any] | None], validate: Any,
              max_tokens: int, temperature: float) -> str:
        attempts: list[free_models.AttemptLog] = []
        self._set_attempts(attempts, "")
        try:
            done = free_models.complete(
                self.client, messages, requested_model=self.model, vision=vision,
                formats=formats, validate=validate, max_tokens=max_tokens,
                temperature=temperature, on_attempt=attempts.append)
        except free_models.FreeModelError as error:
            known = error.attempts or attempts
            self._set_attempts(known, known[-1].get("model", "") if known else "")
            self._set_telemetry(cooldown_skips=getattr(error, "cooldown_skips", ()))
            self.call_count += len(known)
            raise
        self._set_attempts(done.attempts, done.model)
        self._set_telemetry(provider=done.provider, usage=done.usage,
                            cost_usd=done.cost_usd, cooldown_skips=done.cooldown_skips)
        self.call_count += len(done.attempts)
        return done.text

    def ask_text(self, prompt: str, system: str | None = None) -> str:
        """No frame — for a question answered from the transcript alone, on a lecture whose
        keyframes were never extracted."""
        self._set_attempts([], "")
        self._set_telemetry()
        messages: list[ChatCompletionMessageParam] = [
            {"role": "system", "content": system or ""},
            {"role": "user", "content": prompt},
        ]
        if getattr(self, "free_chain", False):
            return self._free(messages, vision=False, formats=[None], validate=None,
                              max_tokens=KEDU_MAX_TOKENS, temperature=0.2)
        self.call_count += 1
        resp = self.client.chat.completions.create(
            model=self.model, temperature=0.2, max_tokens=KEDU_MAX_TOKENS,
            messages=messages,
        )
        self._capture_response(resp)
        raw: object = resp.choices[0].message.content
        if not isinstance(raw, str):
            return ""
        return raw.strip()

    def ask(self, frame: Path, context: str, max_px: int | None = None, system: str | None = None) -> str:
        self._set_attempts([], "")
        self._set_telemetry()
        img = base64.standard_b64encode(_jpeg_bytes(frame, max_px)).decode()
        messages: list[ChatCompletionMessageParam] = [
            {"role": "system", "content": system or SYSTEM},
            {"role": "user", "content": [
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{img}"}},
                {"type": "text", "text": f'Teacher is saying: "{context}"\n\nEmit the concept spec JSON.'},
            ]},
        ]
        if getattr(self, "free_chain", False):
            return self._free(
                messages, vision=True,
                formats=[
                    {"type": "json_schema", "json_schema": {"name": "concept", "schema": CONCEPT_SCHEMA}},
                    {"type": "json_object"},
                    None,
                ],
                validate=lambda text: extract_json(text) is not None,
                max_tokens=KEDU_MAX_TOKENS, temperature=0.1)
        last = None
        for fmt in (
            {"type": "json_schema", "json_schema": {"name": "concept", "schema": CONCEPT_SCHEMA}},
            {"type": "json_object"},
            None,
        ):
            try:
                self.call_count += 1
                if fmt is None:
                    resp = self.client.chat.completions.create(
                        model=self.model, messages=messages, temperature=0.1,
                        max_tokens=KEDU_MAX_TOKENS,
                    )
                else:
                    resp = self.client.chat.completions.create(
                        model=self.model, messages=messages, temperature=0.1,
                        max_tokens=KEDU_MAX_TOKENS,
                        response_format=cast(Any, fmt),
                    )
                self._capture_response(resp)
                content = (resp.choices[0].message.content or "").strip()
                if content:
                    return content
            except Exception as e:
                last = e
        if last:
            raise last
        return ""


OPENCODE_BASE_URL = "https://opencode.ai/inference/go/openai/v1"
OPENCODE_DEFAULT_MODELS = ("deepseek-v4.1-flash", "glm-5.3-flash")
OPENCODE_VISION_MODEL = "deepseek-v4.1-flash"
OPENCODE_COMPLEX_MODEL = "glm-5.3"
OPENCODE_DECISION_MODEL = "gemini-decision-2"


def opencode_key() -> str:
    return (os.environ.get("OPENCODE_API_KEY", "").strip()
            or os.environ.get("OPENCODE_API_KEY_SHARED", "").strip())


def opencode_configured() -> bool:
    return bool(opencode_key())


def opencode_model_chain() -> list[str]:
    primary = os.environ.get("OPENCODE_MODEL", "").strip() or OPENCODE_DEFAULT_MODELS[0]
    raw = os.environ.get("OPENCODE_FALLBACK_MODELS", "").strip()
    if not raw:
        fallbacks = list(OPENCODE_DEFAULT_MODELS[1:])
    else:
        fallbacks = [part.strip() for part in raw.split(",") if part.strip()]
    out: list[str] = []
    for model in [primary, *fallbacks]:
        if model and model not in out:
            out.append(model)
    return out


class OpenCodeBackend(OpenAIBackend):
    """OpenCode Go subscription models via the OpenAI-compatible Go endpoint."""

    provider = "opencode-go"
    label = "OpenCode Go"

    def __init__(self, api_key: str, models: Sequence[str] | None = None, *,
                 reasoning_effort: str | None = None,
                 max_tokens: int | None = None,
                 call_timeout: float | None = None):
        from openai import OpenAI
        chain = list(models) if models is not None else opencode_model_chain()
        self.models = chain or list(OPENCODE_DEFAULT_MODELS)
        self.model = self.models[0]
        self.model_name = self.model
        self.free_chain = False
        self.call_count = 0
        self.reasoning_effort = reasoning_effort
        self.max_tokens = max_tokens
        self.call_timeout = call_timeout
        self._local = threading.local()
        self.client = OpenAI(
            base_url=os.environ.get("OPENCODE_BASE_URL", OPENCODE_BASE_URL),
            api_key=api_key,
            timeout=float(os.environ.get("OPENCODE_TIMEOUT_S", "90")),
            max_retries=0,
            default_headers={"x-opencode-session": os.environ.get("OPENCODE_SESSION_ID", "8kedu-server")},
        )

    def _is_credit_error(self, error: Exception) -> bool:
        return False

    def _on_credit_error(self, error: Exception) -> None:
        pass

    def _credit_error(self, error: Exception) -> Exception:
        return error

    def _run_chain(self, messages: Any, *, formats: list[dict[str, Any] | None],
                   validate: Callable[[str], bool] | None,
                   max_tokens: int, temperature: float,
                   reasoning_effort: str | None = None) -> str:
        attempts: list[free_models.AttemptLog] = []
        last_error: Exception | None = None
        declared_effort = reasoning_effort if reasoning_effort is not None else self.reasoning_effort
        for model in self.models:
            for fmt in formats:
                self.call_count += 1
                kwargs: dict[str, Any] = {
                    "model": model,
                    "messages": messages,
                    "max_tokens": max_tokens,
                    "temperature": temperature,
                }
                if declared_effort is not None:
                    kwargs["reasoning_effort"] = declared_effort
                if fmt is not None:
                    kwargs["response_format"] = fmt
                try:
                    timeout = self.call_timeout
                    if timeout is None:
                        timeout = float(os.environ.get(
                            "OPENCODE_CALL_TIMEOUT_S",
                            os.environ.get("OPENCODE_TIMEOUT_S", "90")))
                    call_kwargs = dict(kwargs)
                    response = run_with_timeout(
                        lambda call_kwargs=call_kwargs: self.client.chat.completions.create(
                            **call_kwargs),
                        max(5.0, timeout), f"{self.label} {model}")
                except Exception as error:  # noqa: BLE001 - one model failing falls through to the next
                    last_error = error
                    status = getattr(error, "status_code", None)
                    attempts.append({
                        "model": model, "attempt": len(attempts) + 1,
                        "status": f"http_{status}" if isinstance(status, int) else "error",
                        "error": str(error)[:240],
                    })
                    if self._is_credit_error(error):
                        self._on_credit_error(error)
                        for entry in attempts:
                            entry.setdefault("final_model", model)
                        self._set_attempts(attempts, model)
                        self._set_telemetry(provider=self.provider)
                        raise self._credit_error(error) from error
                    if isinstance(error, TimeoutError) or (
                            isinstance(status, int) and (status == 429 or status >= 500)):
                        break
                    continue
                raw_content = response.choices[0].message.content
                content = raw_content.strip() if isinstance(raw_content, str) else ""
                if not content:
                    attempts.append({"model": model, "attempt": len(attempts) + 1,
                                     "status": "empty", "error": "empty response"})
                    continue
                if validate is not None and not validate(content):
                    attempts.append({"model": model, "attempt": len(attempts) + 1,
                                     "status": "invalid_json", "error": "response was not valid JSON"})
                    continue
                served = getattr(response, "model", None)
                final_model = served if isinstance(served, str) and served else model
                for entry in attempts:
                    entry["final_model"] = final_model
                attempts.append({"model": final_model, "attempt": len(attempts) + 1,
                                 "status": "ok", "final_model": final_model})
                self._set_attempts(attempts, final_model)
                usage = _response_usage(response)
                self._set_telemetry(provider=self.provider, usage=usage,
                                    cost_usd=_usage_cost(usage))
                return cast(str, content)
        last_attempt = attempts[-1].get("model") if attempts else None
        final_model = last_attempt or self.model
        for entry in attempts:
            entry.setdefault("final_model", final_model)
        self._set_attempts(attempts, final_model)
        self._set_telemetry(provider=self.provider)
        detail = str(last_error)[:160] if last_error else "no model returned content"
        raise free_models.AllModelsFailedError(
            f"all {self.label} models failed: {detail}", attempts=attempts)

    @override
    def ask_text(self, prompt: str, system: str | None = None) -> str:
        self._set_attempts([], "")
        self._set_telemetry(provider=self.provider)
        messages: list[ChatCompletionMessageParam] = [
            {"role": "system", "content": system or ""},
            {"role": "user", "content": prompt},
        ]
        return self._run_chain(messages, formats=[None], validate=None,
                               max_tokens=KEDU_MAX_TOKENS, temperature=0.2)

    @override
    def ask(self, frame: Path, context: str, max_px: int | None = None,
            system: str | None = None) -> str:
        self._set_attempts([], "")
        self._set_telemetry(provider=self.provider)
        img = base64.standard_b64encode(_jpeg_bytes(frame, max_px)).decode()
        messages: list[ChatCompletionMessageParam] = [
            {"role": "system", "content": system or SYSTEM},
            {"role": "user", "content": [
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{img}"}},
                {"type": "text", "text": f'Teacher is saying: "{context}"\n\nEmit the concept spec JSON.'},
            ]},
        ]
        return self._run_chain(
            messages,
            formats=[
                {"type": "json_schema", "json_schema": {"name": "concept", "schema": CONCEPT_SCHEMA}},
                {"type": "json_object"},
                None,
            ],
            validate=_valid_json_content,
            max_tokens=KEDU_MAX_TOKENS, temperature=0.1)

    def complete_json(self, prompt: str, system: str | None = None, *,
                      schema: dict[str, Any] | None = None,
                      max_tokens: int | None = None,
                      temperature: float = 0.1,
                      reasoning_effort: str | None = None) -> str:
        self._set_attempts([], "")
        self._set_telemetry(provider=self.provider)
        messages: list[ChatCompletionMessageParam] = [
            {"role": "system", "content": system or ""},
            {"role": "user", "content": prompt},
        ]
        formats: list[dict[str, Any] | None] = []
        if schema is not None:
            formats.append(
                {"type": "json_schema",
                 "json_schema": {"name": "concept", "schema": schema}})
        if not formats:
            formats.append({"type": "json_object"})
        else:
            formats.append({"type": "json_object"})
        formats.append(None)
        return self._run_chain(
            messages, formats=formats,
            validate=_valid_json_content,
            max_tokens=max_tokens or self.max_tokens or KEDU_MAX_TOKENS,
            temperature=temperature, reasoning_effort=reasoning_effort)

    def ask_vision_json(self, frame: Path, prompt: str,
                        system: str | None = None, max_px: int | None = None, *,
                        schema: dict[str, Any] | None = None,
                        max_tokens: int | None = None,
                        temperature: float = 0.1,
                        reasoning_effort: str | None = None) -> str:
        self._set_attempts([], "")
        self._set_telemetry(provider=self.provider)
        img = base64.standard_b64encode(_jpeg_bytes(frame, max_px)).decode()
        messages: list[ChatCompletionMessageParam] = [
            {"role": "system", "content": system or ""},
            {"role": "user", "content": [
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{img}"}},
                {"type": "text", "text": prompt},
            ]},
        ]
        return self._run_chain(
            messages, formats=[{"type": "json_object"}, None],
            validate=_valid_json_content,
            max_tokens=max_tokens or self.max_tokens or KEDU_MAX_TOKENS,
            temperature=temperature, reasoning_effort=reasoning_effort)


class BF16Backend(OpenCodeBackend):
    """bf16.ai prepaid models; hidden platform primary while the balance lasts."""

    provider = "bf16"
    label = "bf16.ai"

    def __init__(self, api_key: str | None = None, models: Sequence[str] | None = None):
        from openai import OpenAI
        chain = list(models) if models is not None else bf16.model_chain()
        self.models = chain or [bf16.DEFAULT_MODEL]
        self.model = self.models[0]
        self.model_name = self.model
        self.free_chain = False
        self.call_count = 0
        self.reasoning_effort: str | None = None
        self.max_tokens: int | None = None
        self.call_timeout: float | None = None
        self._local = threading.local()
        self.client = OpenAI(
            base_url=bf16.base_url(),
            api_key=api_key or bf16.api_key(),
            timeout=float(os.environ.get("BF16_TIMEOUT_S", "120")),
            max_retries=0,
        )

    @override
    def _is_credit_error(self, error: Exception) -> bool:
        return bf16.credit_error(error)

    @override
    def _on_credit_error(self, error: Exception) -> None:
        bf16.mark_exhausted()

    @override
    def _credit_error(self, error: Exception) -> Exception:
        return bf16.CreditsExhausted(f"{self.label} credits exhausted: {error}")


class PlatformBackend:
    """bf16.ai first while it has balance; otherwise (or on its error) the usual platform chain."""

    def __init__(self, primary: OpenAIBackend, fallback: OpenAIBackend | None):
        self.primary = primary
        self.fallback = fallback
        self._last: OpenAIBackend = fallback if fallback is not None else primary
        name = getattr(fallback, "model_name", "") if fallback is not None else ""
        self.model_name: str = name if isinstance(name, str) and name else "8kEdu"

    @property
    def call_count(self) -> int:
        total = int(getattr(self.primary, "call_count", 0))
        if self.fallback is not None:
            total += int(getattr(self.fallback, "call_count", 0))
        return total

    @property
    def last_attempts(self) -> list[free_models.AttemptLog]:
        value = getattr(self._last, "last_attempts", None)
        return cast(list[free_models.AttemptLog], value) if isinstance(value, list) else []

    @property
    def final_model(self) -> str:
        value = getattr(self._last, "final_model", "")
        return value if isinstance(value, str) else ""

    @property
    def last_provider(self) -> str:
        value = getattr(self._last, "last_provider", "")
        return value if isinstance(value, str) else ""

    @property
    def last_cost_usd(self) -> float | None:
        value = getattr(self._last, "last_cost_usd", None)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
        return None

    @property
    def last_usage(self) -> dict[str, Any]:
        value = getattr(self._last, "last_usage", None)
        return cast(dict[str, Any], value) if isinstance(value, dict) else {}

    @property
    def last_cooldown_skips(self) -> list[str]:
        value = getattr(self._last, "last_cooldown_skips", None)
        if isinstance(value, list):
            return [item for item in value if isinstance(item, str)]
        return []

    def _call(self, method: str, *args: Any, **kwargs: Any) -> str:
        if bf16.configured() and bf16.available():
            try:
                result = cast(str, getattr(self.primary, method)(*args, **kwargs))
            except Exception as error:
                if bf16.credit_error(error):
                    bf16.mark_exhausted()
                if self.fallback is None:
                    raise
            else:
                self._last = self.primary
                return result
        if self.fallback is None:
            raise bf16.CreditsExhausted("bf16.ai unavailable and no fallback platform backend is configured")
        result = cast(str, getattr(self.fallback, method)(*args, **kwargs))
        self._last = self.fallback
        return result

    def ask_text(self, prompt: str, system: str | None = None) -> str:
        return self._call("ask_text", prompt, system=system)

    def ask(self, frame: Path, context: str, max_px: int | None = None,
            system: str | None = None) -> str:
        return self._call("ask", frame, context, max_px=max_px, system=system)


class AnthropicClient:
    """The subset of `client.chat.completions.create` that OpenAIBackend uses, translated to
    Anthropic's native Messages API. The native API has no response_format, so both json_schema
    and json_object degrade to a strict JSON instruction in the system prompt."""

    def __init__(self, base_url: str, api_key: str, timeout: float = 60.0):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, *, model: str, messages: list[dict[str, Any]], max_tokens: int | None = None,
                temperature: float | None = None, response_format: dict[str, Any] | None = None,
                **_: object):
        system: list[str] = []
        turns: list[dict[str, Any]] = []
        for message in messages:
            role = message.get("role")
            if role == "system":
                system.append(_anthropic_text(message.get("content") or ""))
                continue
            if role not in ("user", "assistant"):
                raise ValueError(f"unsupported role {role!r}")
            turns.append({"role": role, "content": _anthropic_blocks(message.get("content") or "")})

        instruction = _json_instruction(response_format)
        if instruction:
            system.append(instruction)

        payload = {"model": model, "messages": turns,
                   "max_tokens": int(max_tokens or 4096)}
        if system:
            payload["system"] = "\n\n".join(filter(None, system))
        if temperature is not None:
            payload["temperature"] = temperature
        request = urllib.request.Request(
            self.base_url + "/messages",
            data=json.dumps(payload).encode(),
            headers={"content-type": "application/json", "x-api-key": self.api_key,
                     "anthropic-version": "2023-06-01"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=self.timeout) as response:
            body = json.loads(response.read())
        text = "".join(block.get("text", "") for block in body.get("content", [])
                       if block.get("type") == "text")
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=text))])


def _anthropic_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    return "\n".join(
        str(part.get("text", "")) for part in content if part.get("type") == "text")


def _anthropic_blocks(content: Any) -> list[dict[str, Any]]:
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    blocks: list[dict[str, Any]] = []
    for part in content:
        kind = part.get("type")
        if kind == "text":
            blocks.append({"type": "text", "text": part.get("text", "")})
        elif kind == "image_url":
            url = (part.get("image_url") or {}).get("url", "")
            if url.startswith("data:"):
                header, _, data = url.partition(",")
                media_type = header[5:].split(";")[0] or "image/jpeg"
                blocks.append({"type": "image", "source": {
                    "type": "base64", "media_type": media_type, "data": data}})
            elif url:
                blocks.append({"type": "image", "source": {"type": "url", "url": url}})
        else:
            raise ValueError(f"unsupported content part {kind!r}")
    return blocks


def _json_instruction(response_format: dict[str, Any] | None) -> str:
    if response_format is None or not response_format:
        return ""
    strict = "Reply with only one JSON object and no surrounding prose or code fences."
    schema = None
    if response_format.get("type") == "json_schema":
        schema = (response_format.get("json_schema") or {}).get("schema")
    if schema:
        return strict + " It must conform to this JSON schema: " + json.dumps(
            schema, separators=(",", ":"))
    return strict


class AnthropicBackend(OpenAIBackend):
    def __init__(self, base_url: str, api_key: str, model: str):
        self.model = model
        self.model_name = model
        self.call_count = 0
        self.client = AnthropicClient(
            base_url, api_key, timeout=float(os.environ.get("KEDU_TIMEOUT", "60")))


class ResponsesBackend:
    """A learner's own ChatGPT plan, via the Responses API (see siwc.py).

    Not an OpenAIBackend: this route has no chat/completions, rejects a system message and
    every sampling parameter, and requires store:false with stream:true. The token is taken
    through a callable rather than held, so the server can refresh it between calls without
    rebuilding the backend.
    """

    def __init__(self, token_provider, model: str | None = None):
        self._siwc = siwc
        self._token = token_provider
        self.model = model or siwc.VISION_DEFAULT
        self.model_name = self.model
        self.call_count = 0

    @staticmethod
    def _worth_retrying(e: Exception) -> bool:
        """Only a refusal of the *output format* earns another attempt. Retrying a 401, a plan
        cap or a timeout just spends the budget three times and delays the real error."""
        if isinstance(e, urllib.error.HTTPError):
            return e.code == 400
        if isinstance(e, urllib.error.URLError):  # also covers socket timeouts
            return False
        return isinstance(e, siwc.SiwcError)

    def ask_text(self, prompt: str, system: str | None = None) -> str:
        self.call_count += 1
        return self._siwc.stream_text(
            self._token(), self.model, [{"type": "input_text", "text": prompt}],
            instructions=system, timeout=float(os.environ.get("KEDU_SIWC_TIMEOUT", "180")))

    def ask(self, frame: Path, context: str, max_px: int | None = None, system: str | None = None) -> str:
        content = self._siwc.image_content(
            f'Teacher is saying: "{context}"\n\nEmit the concept spec JSON.',
            _jpeg_bytes(frame, max_px))
        # A reasoning model can go quiet for a long time before its first delta, and the only
        # image call measured on this route ran at 180s. KEDU_TIMEOUT's 60 is tuned for a
        # local vLLM, so this route keeps its own default until it has been measured.
        timeout = float(os.environ.get("KEDU_SIWC_TIMEOUT", "180"))
        # strictest → loosest, as OpenAIBackend does. Structured output is unproven on this
        # route, so a format refusal has to fall through rather than fail the request.
        last = None
        for fmt in (
            {"type": "json_schema", "name": "concept", "schema": CONCEPT_SCHEMA, "strict": False},
            {"type": "json_object"},
            None,
        ):
            try:
                self.call_count += 1
                return self._siwc.stream_text(
                    self._token(), self.model, content,
                    instructions=system or SYSTEM, fmt=fmt, timeout=timeout)
            except Exception as e:  # noqa: BLE001
                last = e
                if not self._worth_retrying(e):
                    raise
        raise last



def load_dotenv() -> None:
    """Tiny .env loader — no dependency, values never printed."""
    env = Path(__file__).parent / ".env"
    if not env.exists():
        return
    for line in env.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, _, v = line.partition("=")
            os.environ.setdefault(k.strip(), v.strip().strip("'\""))


CLOUD_BACKENDS = {"gemini", "openai", "openrouter"}


def require_cloud_allowed(name: str) -> None:
    """Cost guard: cloud vision is OFF unless explicitly allowed. The staged route spends cloud
    tokens without building a legacy backend, so it calls this too."""
    load_dotenv()
    if name not in CLOUD_BACKENDS or os.environ.get("KEDU_ALLOW_CLOUD") == "1":
        return
    raise SystemExit(
        f"cloud backend '{name}' is BLOCKED (cost guard).\n"
        f"Local backends (mlx / lmstudio) are free and unrestricted.\n"
        f"To deliberately spend on cloud vision, set KEDU_ALLOW_CLOUD=1 for this one run."
    )


def make_backend(name: str):
    """local: mlx (in-process) · lmstudio · vllm (local servers) — BYOK: gemini · openai (generic/vLLM)."""
    require_cloud_allowed(name)
    if name == "mlx":
        return MlxBackend()
    if name == "lmstudio":
        return OpenAIBackend(
            base_url=os.environ.get("KEDU_BASE_URL", "http://127.0.0.1:1234/v1"),
            api_key="lm-studio",
            model=os.environ.get("KEDU_MODEL", "qwen2.5-vl-7b-instruct"),
        )
    if name == "vllm":  # local vllm-mlx server, OpenAI-compatible — own config, local ⇒ no cost guard
        return OpenAIBackend(
            base_url=os.environ.get("VLLM_BASE_URL", "http://localhost:8000/v1"),
            api_key=os.environ.get("VLLM_API_KEY", "none"),
            model=os.environ.get("VLLM_MODEL", "mlx-community/Qwen2.5-VL-7B-Instruct-4bit"),
        )
    if name == "gemini":
        key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
        if key is None or not key:
            raise SystemExit("gemini backend needs GEMINI_API_KEY (or GOOGLE_API_KEY)")
        return OpenAIBackend(
            base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
            api_key=key,
            model=os.environ.get("KEDU_MODEL", "gemini-helium"),
        )
    if name == "openrouter":
        return platform_backend()
    return OpenAIBackend(
        base_url=os.environ.get("KEDU_BASE_URL", "http://localhost:8000/v1"),
        api_key=os.environ.get("KEDU_API_KEY", "none"),
        model=os.environ.get("KEDU_MODEL", "Qwen/Qwen2.5-VL-7B-Instruct"),
    )


def openrouter_backend(api_key: str, model: str | None = None):
    """OpenRouter free-chain vision backend (used for BYOK and as the platform fallback)."""
    return OpenAIBackend(
        base_url="https://openrouter.ai/api/v1",
        api_key=api_key,
        model=model or free_models.primary_model(),
        free_chain=True,
        timeout=free_models.total_timeout_s(),
    )


def _fallback_platform_backend(model: str | None = None) -> OpenAIBackend | None:
    key = opencode_key()
    if key:
        chain = opencode_model_chain()
        if model is not None and model != "" and model in chain:
            chain = [model, *[item for item in chain if item != model]]
        return OpenCodeBackend(key, chain)
    or_key = os.environ.get("OPENROUTER_API_KEY", "")
    if not or_key:
        return None
    return openrouter_backend(or_key, model)


def platform_backend(model: str | None = None):
    """bf16.ai while its balance has credit; otherwise OpenCode Go, else the OpenRouter free chain."""
    fallback = _fallback_platform_backend(model)
    if bf16.configured():
        return PlatformBackend(BF16Backend(), fallback)
    if fallback is None:
        raise SystemExit("platform backend needs BF16_API_KEY, OPENCODE_API_KEY(_SHARED) or OPENROUTER_API_KEY")
    return fallback


BACKEND_CHOICES = ["mlx", "lmstudio", "vllm", "gemini", "openai", "openrouter"]


def main() -> None:
    from agent import analysis_pipeline, video_page

    ap = argparse.ArgumentParser()
    ap.add_argument("--backend", choices=BACKEND_CHOICES, default="mlx")
    ap.add_argument("--data", default="data")
    ap.add_argument("--video", default="", help="video id → data/<id>")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--start", type=int, default=0, help="skip first N frames")
    ap.add_argument("--out-name", default="concepts.json",
                    help="output filename (use e.g. concepts.mlx.json for eval runs)")
    ap.add_argument("--genre", default=Genre.AUTO.value,
                    help=f"system-prompt lens: auto|general|{'|'.join(g.value for g in GENRE_PROMPTS)}")
    ap.add_argument("--recursive-topic", default="",
                    help="persistent concept-graph topic, e.g. ai_stem")
    ap.add_argument("--recursive-mode", choices=["off", "cold", "warm"], default="off")
    ap.add_argument("--experiment-id", default="")
    ap.add_argument("--run-kind", choices=["live", "paired"], default="live")
    ap.add_argument("--defer-admission", action="store_true",
                    help="do not add warm target specs to recursive memory")
    ap.add_argument("--exploration-rate", type=float, default=0.125)
    ap.add_argument("--max-px", type=int, default=0)
    ap.add_argument("--mode", choices=[mode.value for mode in analysis_pipeline.AnalysisMode], default=None)
    args = ap.parse_args()

    if args.video:
        video_id = args.video
        base_data = Path(args.data)
        data = base_data / video_id
    else:
        data = Path(args.data)
        video_id = data.name
        base_data = data.parent

    config = analysis_pipeline.config_from_env(
        video_id, base_data, backend_name=args.backend, genre=args.genre)
    if args.mode is not None:
        config = replace(config, mode=args.mode)
    # the sweep owns kg.plan_frames/ingest_specs/log_processing_run, so --recursive-* stays one_shot
    mode = analysis_pipeline.resolve_analysis_mode(
        config, recursive=bool(args.recursive_topic) or args.recursive_mode != "off")
    if mode == analysis_pipeline.AnalysisMode.STAGED:
        from agent import staged_pipeline
        score_enabled = (
            args.out_name == "concepts.json" and bool(args.video)
            and video_page.is_video_id(args.video))
        final_config = replace(
            config, out_name=args.out_name, score=score_enabled,
            max_px=int(args.max_px) or config.max_px)
        outcome = staged_pipeline.run_staged_pipeline(
            video_id, data_dir=base_data, pipeline_config=final_config,
            genre=args.genre)
        if outcome.get("status") == "inputs_invalid":
            readiness = (outcome.get("report") or {}).get("input_readiness") or {}
            print(f"[analyze] analysis inputs not ready for {video_id}: "
                  f"{', '.join(str(code) for code in readiness.get('error_codes', []))}")
            raise SystemExit(2)
        merged = outcome["specs"]
        print(f"[analyze] staged pipeline: {outcome.get('status')} · {len(merged)} widgets")
        print(f"done: {len(merged)} concepts (staged) → {data}/{args.out_name}")
        return
    context, readiness = analysis_pipeline.prepare_analysis_inputs(
        video_id, base_data, skip_readiness=config.skip_readiness)
    if context is None:
        result = analysis_pipeline.invalid_inputs_result(
            video_id, base_data, readiness, config, system=SYSTEM)
        print(f"[analyze] analysis inputs not ready for {video_id}: "
              f"{', '.join(str(code) for code in readiness.get('error_codes', []))}")
        raise SystemExit(2)

    cues = context.cues
    all_frames = [frame for frame in context.frames
                  if frame["time"] >= widget_checks.MIN_WIDGET_TIME_S]
    frames = all_frames[args.start:]
    if args.limit:
        frames = frames[: args.limit]

    genre = apply_genre(detect_genre(cues) if args.genre == Genre.AUTO else args.genre)
    prompt_digest = prompt_hash(SYSTEM)
    print(f"genre lens: {genre}")
    backend = make_backend(args.backend)

    recursive = None
    plans: list[dict[str, Any]] = []
    for frame in frames:
        frame_time = float(frame["time"])
        note = difficulty_note(cues, frame_time, context.duration)
        frame_context = (
            (note + "\n\n" if note else "")
            + f'Teacher is saying: "{transcript_window(cues, frame_time)}"\n\n'
            "Emit the concept spec JSON for this moment.")
        plans.append({"kind": "explore", "frame": frame, "context": frame_context,
                      "node": None, "score": 0.0})
    if args.recursive_topic:
        from agent import kg
        recursive = kg
        if args.recursive_mode == "warm":
            plans = kg.plan_frames(
                args.recursive_topic, cues, frames, args.exploration_rate)
            print(f"recursive warm plan: {len(plans)}/{len(frames)} frames, "
                  f"{sum(1 for plan in plans if plan['kind'] == 'reuse')} retrieved")

    sweep_max_px: int | None = int(args.max_px) or None
    concurrency = int(os.environ.get("KEDU_CONCURRENCY", "1"))
    # Concurrency only helps a server that batches in-flight requests (vllm-mlx
    # --continuous-batching); mlx is in-process and lmstudio's concurrency is its own concern.
    if concurrency > 1 and args.backend != "vllm":
        print(f"(KEDU_CONCURRENCY={concurrency} ignored for '{args.backend}'; only vllm batches)")
        concurrency = 1
    if concurrency > 1 and (sweep_max_px is None or sweep_max_px == 0):
        sweep_max_px = 768  # OOM guard: N concurrent full-res images blow the Metal KV cache
        print("(downscaling to 768px for the concurrent sweep — OOM guard)")

    def process(i: int, plan: dict[str, Any]) -> tuple[str, int, dict[str, Any], Any]:
        fr = plan["frame"]
        try:
            if recursive and plan["kind"] == "reuse":
                spec = recursive.reusable_spec(plan)
                if spec is not None and valid(spec):
                    spec["time"] = fr["time"]
                    spec["frame"] = fr["file"]
                    return ("reuse", i, plan, spec)
            src, _source, _ms = resolve_frame(data / "frames" / fr["file"], data.name)
            raw = backend.ask(src, plan["context"], max_px=sweep_max_px)
        except Exception as e:  # one bad frame must not kill the run — surfaced in the summary
            return ("error", i, plan, str(e))
        spec = extract_json(raw)
        if isinstance(spec, dict) and spec and not analysis_pipeline._is_no_concept(spec):
            spec["time"] = fr["time"]
            spec["frame"] = fr["file"]
            return ("ok", i, plan, spec)
        return ("none", i, plan, None)

    def show(status: str, i: int, plan: dict[str, Any], payload: Any) -> None:
        head = f"[{i+1}/{len(plans)}] {plan['frame']['time']:>7.1f}s"
        if status == "reuse":
            print(f"{head}  ↻ {payload['widget']}: {payload.get('title', '')[:60]}")
        elif status == "ok":
            print(f"{head}  ✓ {payload.get('widget', '?')}: {payload.get('title', '')[:60]}")
        elif status == "none":
            print(f"{head}  – no concept")
        else:
            print(f"{head}  ! {payload}")

    started = time.perf_counter()
    results: list[Any] = [None] * len(plans)
    if concurrency > 1 and len(plans) > 1:
        # The server is warmed at startup (scripts/serve-vllm.sh), so no cold-kernel burst here.
        from concurrent.futures import ThreadPoolExecutor, as_completed
        with ThreadPoolExecutor(max_workers=concurrency) as pool:
            futs = {pool.submit(process, i, plan): i for i, plan in enumerate(plans)}
            for fut in as_completed(futs):
                r = fut.result()
                results[r[1]] = r
                show(*r)
    else:
        for i, plan in enumerate(plans):
            r = process(i, plan)
            results[i] = r
            show(*r)

    candidates = [
        analysis_pipeline.Candidate(
            frame=r[2]["frame"], context=r[2]["context"], spec=r[3],
            source="reuse" if r[0] == "reuse" else "generated",
            difficulty=difficulty_note(cues, float(r[2]["frame"]["time"]), context.duration))
        for r in results if r and r[0] in ("reuse", "ok")]
    widgets_reused = sum(1 for r in results if r and r[0] == "reuse")
    frame_attempts = sum(1 for r in results if r and r[0] in ("ok", "none", "error"))
    errors = sum(1 for r in results if r and r[0] == "error")
    raw_concepts = len(candidates)

    score_enabled = (
        args.out_name == "concepts.json" and bool(args.video)
        and video_page.is_video_id(args.video))
    final_config = replace(
        config, max_px=sweep_max_px, start=args.start, limit=args.limit,
        out_name=args.out_name, score=score_enabled)
    outcome = analysis_pipeline.finalize_analysis(
        video_id, data_dir=base_data, candidates=candidates, backend=backend,
        config=final_config, context=context, system=SYSTEM,
        out_path=data / args.out_name,
        extra_report={"genre": genre})
    merged = outcome["specs"]
    vlm_calls = int(getattr(backend, "call_count", frame_attempts))

    print(f"done: {len(merged)} concepts (of {raw_concepts} raw) → {data}/{args.out_name}")
    elapsed = time.perf_counter() - started
    fps = len(plans) / elapsed if elapsed else 0.0
    print(f"swept {len(plans)} in {elapsed:.1f}s ({fps:.2f}/s, concurrency={concurrency}, "
          f"max_px={sweep_max_px}, vlm={vlm_calls}, reused={widgets_reused}, errors={errors})")
    if errors and not candidates:
        raise SystemExit(f"all {len(plans)} frames errored — check the vllm-mlx server / timeout")

    if recursive and args.recursive_mode != "off":
        elapsed_ms = round((time.perf_counter() - started) * 1000)
        recursive.log_processing_run(args.recursive_topic, {
            "experiment_id": args.experiment_id or f"live-{args.video}-{int(time.time())}",
            "mode": f"{args.run_kind}_{args.recursive_mode}",
            "video_id": args.video,
            "source_videos": sorted({
                exemplar.get("video_id")
                for plan in plans if plan.get("node")
                for exemplar in plan["node"].get("exemplars", [])
                if exemplar.get("video_id")
            }),
            "frames_total": len(frames),
            "frames_analyzed": len(plans),
            "vlm_calls": vlm_calls,
            "widgets_new": max(0, len(merged) - widgets_reused),
            "widgets_reused": widgets_reused,
            "novel_concepts": max(0, len(merged) - widgets_reused),
            "known_concepts": widgets_reused,
            "build_ms": elapsed_ms,
            "yield": round(len(merged) / max(1, len(plans)), 3),
            "concept_recall": None,
            "retrieval_precision": None,
            "model": getattr(backend, "model_name", args.backend),
            "prompt_version": prompt_digest,
            "metadata": {
                "measurement": "executed paired condition" if args.run_kind == "paired" else "executed live run",
                "output": args.out_name,
                "backend": args.backend,
                "genre": genre,
                "prompt_hash": prompt_digest,
                "prompt_version": PROMPT_VERSION,
                "contract_version": SCHEMA_VERSION,
                "max_px": sweep_max_px,
                "jpeg_quality": 85,
                "max_tokens": KEDU_MAX_TOKENS,
                "temperature": 0.1,
                "exploration_rate": args.exploration_rate,
                "concurrency": concurrency,
                "frames_attempted": frame_attempts,
                "elapsed_ms": elapsed_ms,
                "admission_deferred": bool(args.defer_admission),
            },
        })
        if args.recursive_mode == "warm" and not args.defer_admission:
            recursive.ingest_specs(args.recursive_topic, args.video, merged)

if __name__ == "__main__":
    main()
