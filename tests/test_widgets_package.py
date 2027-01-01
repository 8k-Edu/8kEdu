import importlib
import json
from typing import Any

import pytest
from pydantic import BaseModel

import analyze
from agent import contracts, widgets
from agent.contracts import WidgetKind
from agent.widgets.types import BaseWidgetParams

LIVE_KINDS = [kind.value for kind in WidgetKind]
ACTIVATED_KINDS = ["flashcard", "conjugation"]
ALL_KINDS = LIVE_KINDS

EXPECTED_WIDGET_PROMPT = """\
- matrix_mul: a matrix multiplication is shown/discussed → params {a, b} (2D number arrays)
- attention: queries/keys/attention weights → params {q, k} (2D arrays, same col count)
- softmax: logits→probabilities / sampling / temperature → params {logits} (numbers)
- function_plot: a 2D single-variable curve y=f(x) ONLY → params {expr (JS, in x + slider names), sliders}.
  Do NOT use this for a surface, a 3D shape, or a two-variable function — it cannot render those.
- notebook: The best explanation of this idea is a short interactive Jupyter notebook.
  Think: given the idea/statement from the video (plus the frame), how would you
  explain this to someone in a 1-2 cell Jupyter notebook that is genuinely interactive,
  adds no information without defining it, stays within the difficulty of the video,
  and is additive to what the teacher said?
  Design the interaction yourself to fit the idea — be creative, not templated; the
  learner's actions should change what they see in a way that makes the point click.
  Prefer 1 cell; at most 2-3 focused cells, and every cell must print, plot, or display
  something useful (never a static recap). Cell titles are required and should say what
  each cell lets the learner see or do.
  Python runs in-browser with numpy and matplotlib (call plt.show() to display figures;
  for 3D use projection='3d' with plot_surface/plot/scatter). The environment provides a
  boolean `dark_mode`; every matplotlib plot must be display-aware: light text (#e6edf3)
  on dark background (#161b22) when dark_mode is True, dark text (#1f2328) on white
  (#ffffff) when False — branch for figure/axes facecolors, titles, labels, ticks, legends,
  annotations and explicit colors.
  For a richer custom interaction you may call display_html(html) inside a cell with a
  self-contained HTML/JS snippet (rendered in a sandboxed iframe — no external scripts
  or network assets); use whichever approach teaches the idea best. Available Python is
  numpy, matplotlib and the standard library; IPython and ipywidgets are NOT installed.
  HTML/JS output must also be theme-aware: branch on dark_mode to set text, background
  and canvas colors for dark and light pages (never leave default black text on a dark
  page, and never hardcode a dark-only or light-only palette).
  params.cells is REQUIRED. params.cell_titles is REQUIRED, parallel to cells.
- spreadsheet: an Excel/spreadsheet screen (a grid of cells) is shown → params
  {cells: 2D array of the visible values (headers + a few real rows, at most 5 rows by 8 columns), features:
  which of wrap/merge_center/orientation/bold/currency/percent this moment teaches,
  highlight: {row,col} of the focal cell}. Use the ACTUAL text/numbers in the frame.
- flashcard: the lecture teaches a term, definition, or fact worth recalling later → params {front, back} (prompt and answer), optional cloze (the blanked word) and media {image, audio, start, end} when the frame or audio carries the idea.
- conjugation: a verb paradigm or inflection table is shown/discussed → params {lemma, language, headword, forms: [{label, form}]} (the dictionary form, language, displayed headword, and labelled inflections), optional note on the pattern."""

EXPECTED_ENUM = ['matrix_mul', 'attention', 'softmax', 'function_plot', 'notebook', 'spreadsheet', 'flashcard', 'conjugation', 'none']
EXPECTED_PROMPT_HASH = '9bb3964821f4'


def _module(name: str) -> Any:
    return importlib.import_module(f"agent.widgets.{name}")


@pytest.mark.parametrize("name", ALL_KINDS)
def test_every_kind_module_exposes_the_uniform_surface(name: str) -> None:
    module = _module(name)
    assert module.KIND == WidgetKind(name)
    assert isinstance(module.Params, type) and issubclass(module.Params, BaseWidgetParams)
    assert isinstance(module.SCHEMA, dict)
    assert isinstance(module.PROMPT, str) and module.PROMPT.strip()
    assert isinstance(module.EXAMPLE, dict)
    assert callable(module.validate)


def test_registry_keys_match_widget_kinds_and_enum() -> None:
    assert list(widgets.WIDGETS) == list(WidgetKind)
    assert tuple(widgets.WIDGETS) == contracts.WIDGET_KINDS
    assert set(widgets.WIDGETS) == set(WidgetKind)
    for kind, definition in widgets.WIDGETS.items():
        module = _module(kind.value)
        assert definition.kind == kind
        assert definition.params_model is module.Params
        assert definition.schema == module.SCHEMA
        assert definition.prompt == module.PROMPT
        assert definition.example == module.EXAMPLE
        assert definition.validate is module.validate


def test_analyze_prompt_and_schema_are_pinned() -> None:
    assert analyze.WIDGET_PROMPT == EXPECTED_WIDGET_PROMPT
    assert analyze.CONCEPT_SCHEMA["properties"]["widget"]["enum"] == EXPECTED_ENUM
    assert analyze.WIDGET_KINDS == "|".join([*LIVE_KINDS, "none"])
    assert analyze.ALLOWED == set(LIVE_KINDS)
    assert analyze.prompt_hash() == EXPECTED_PROMPT_HASH


@pytest.mark.parametrize("name", ALL_KINDS)
def test_every_example_validates(name: str) -> None:
    module = _module(name)
    assert contracts.error_diagnostics(module.validate(module.EXAMPLE, index=0)) == []
    assert json.loads(json.dumps(module.EXAMPLE)) == module.EXAMPLE
    assert contracts.error_diagnostics(
        contracts.validate_params(name, module.EXAMPLE, index=0)) == []


@pytest.mark.parametrize("name,params", [
    ("matrix_mul", {"a": [[1, 2]], "b": [[1, 2]]}),
    ("attention", {"q": [[1]], "k": "nope"}),
    ("softmax", {"logits": [1]}),
    ("function_plot", {"expr": "   "}),
    ("notebook", {"cells": ["def ("]}),
    ("spreadsheet", {"cells": [["a"]], "features": ["teleport"]}),
    ("flashcard", {"front": "Only a front"}),
    ("conjugation", {
        "lemma": "hablar", "language": "Spanish", "headword": "hablar", "forms": [],
    }),
])
def test_malformed_params_are_rejected(name: str, params: dict[str, Any]) -> None:
    module = _module(name)
    assert contracts.has_errors(module.validate(params, index=0))
    assert contracts.has_errors(contracts.validate_params(name, params, index=0))


def test_flashcard_and_conjugation_are_activated() -> None:
    for name in ACTIVATED_KINDS:
        assert widgets.get_widget(name) is not None
        assert name in analyze.ALLOWED
        assert name in EXPECTED_ENUM
        assert name in {kind.value for kind in WidgetKind}
    assert _module("flashcard").KIND is WidgetKind.FLASHCARD
    assert _module("conjugation").KIND is WidgetKind.CONJUGATION


def test_activated_params_models_validate_examples_directly() -> None:
    for name in ACTIVATED_KINDS:
        module = _module(name)
        parsed = module.Params.model_validate(module.EXAMPLE)
        assert isinstance(parsed, BaseModel)
