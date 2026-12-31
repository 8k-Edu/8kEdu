"""Notebook widget contract and validation."""
from __future__ import annotations

import ast
from typing import Annotated, Any

from pydantic import Field, ValidationError

from agent.contracts import Diagnostic, WidgetKind, make_diagnostic
from agent.widgets.types import (
    BaseWidgetParams,
    OptionalStringList,
    Sliders,
    model_errors,
    slider_diagnostics,
    slider_shape_diagnostics,
    unknown_field_diagnostics,
)

KIND: WidgetKind = WidgetKind.NOTEBOOK


class Params(BaseWidgetParams):
    cells: Annotated[list[str], Field(min_length=1)]
    sliders: Sliders = None
    cell_titles: OptionalStringList = None


SCHEMA: dict[str, Any] = {
    "required": ["cells"],
    "properties": {
        "cells": {"type": "array", "minItems": 1, "items": {"type": "string", "pattern": "\\S"}},
        "sliders": {"$ref": "#/$defs/sliders"},
    },
}

PROMPT = (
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
)

EXAMPLE: dict[str, Any] = {
    "cells": ["a = rate * 2\nprint(a)"],
    "cell_titles": ["Double the rate"],
    "sliders": [{"name": "rate", "min": 1.0, "max": 5.0, "value": 2.0}],
}


def validate(params: dict[str, Any], index: int | None = None) -> list[Diagnostic]:
    diagnostics = unknown_field_diagnostics(KIND.value, params, Params, index)
    try:
        parsed = Params.model_validate(params)
    except ValidationError as error:
        errors = model_errors(error)
        cell_errors = [item for item in errors if item.loc[:1] == ("cells",)]
        if cell_errors:
            item_indexes = [
                item.loc[1] for item in cell_errors
                if len(item.loc) >= 2 and isinstance(item.loc[1], int)
            ]
            if item_indexes:
                for cell_index in sorted(set(item_indexes)):
                    diagnostics.append(make_diagnostic(
                        "invalid_field", "each notebook cell must be a non-empty string",
                        widget_index=index, field="cells", evidence={"cell_index": cell_index}))
            else:
                diagnostics.append(make_diagnostic(
                    "invalid_field", "'cells' must be a non-empty array of Python source strings",
                    widget_index=index, field="cells"))
        if any(item.loc[:1] == ("sliders",) for item in errors):
            diagnostics.extend(slider_shape_diagnostics(errors, params, index))
        title_errors = [item for item in errors if item.loc[:1] == ("cell_titles",)]
        if title_errors:
            title_indexes = [
                item.loc[1] for item in title_errors
                if len(item.loc) >= 2 and isinstance(item.loc[1], int)
            ]
            if title_indexes:
                for title_index in sorted(set(title_indexes)):
                    diagnostics.append(make_diagnostic(
                        "invalid_field", "each notebook cell title must be a non-empty string",
                        widget_index=index, field="cell_titles",
                        evidence={"title_index": title_index}))
            else:
                diagnostics.append(make_diagnostic(
                    "invalid_field", "'cell_titles' must be an array of non-empty strings",
                    widget_index=index, field="cell_titles"))
        return diagnostics
    for cell_index, cell in enumerate(parsed.cells):
        if not cell.strip():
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
    if parsed.cell_titles is not None:
        for title_index, title in enumerate(parsed.cell_titles):
            if not title.strip():
                diagnostics.append(make_diagnostic(
                    "invalid_field", "each notebook cell title must be a non-empty string",
                    widget_index=index, field="cell_titles",
                    evidence={"title_index": title_index}))
        if len(parsed.cell_titles) != len(parsed.cells):
            diagnostics.append(make_diagnostic(
                "invalid_field", "'cell_titles' length must match 'cells' length",
                widget_index=index, field="cell_titles",
                evidence={"cells": len(parsed.cells), "cell_titles": len(parsed.cell_titles)}))
    diagnostics.extend(slider_diagnostics(parsed.sliders, index))
    return diagnostics
