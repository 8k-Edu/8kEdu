"""Spreadsheet widget contract and validation."""
from __future__ import annotations

import math
from typing import Annotated, Any

from pydantic import BeforeValidator, Field, ValidationError

from agent.contracts import SPREADSHEET_FEATURES, Diagnostic, WidgetKind, make_diagnostic
from agent.widgets.types import (
    BaseWidgetParams,
    FiniteFloat,
    ModelError,
    OptionalStringList,
    model_errors,
    reject_explicit_none,
    unknown_field_diagnostics,
)

KIND: WidgetKind = WidgetKind.SPREADSHEET


class Highlight(BaseWidgetParams):
    row: Annotated[int, Field(ge=0)]
    col: Annotated[int, Field(ge=0)]


type CellValue = str | bool | int | FiniteFloat | None
type CellRow = Annotated[list[CellValue], Field(min_length=1)]
type Cells = Annotated[list[CellRow], Field(min_length=1)]


class Params(BaseWidgetParams):
    cells: Cells
    features: OptionalStringList = None
    highlight: Annotated[Highlight | None, BeforeValidator(reject_explicit_none)] = None


SCHEMA: dict[str, Any] = {
    "required": ["cells"],
    "properties": {
        "cells": {
            "type": "array", "minItems": 1,
            "items": {"type": "array", "minItems": 1},
        },
    },
}

PROMPT = (
    "an Excel/spreadsheet screen (a grid of cells) is shown → params\n"
    "  {cells: 2D array of the visible values (headers + a few real rows, at most 5 rows by 8 columns), features:\n"
    "  which of wrap/merge_center/orientation/bold/currency/percent this moment teaches,\n"
    "  highlight: {row,col} of the focal cell}. Use the ACTUAL text/numbers in the frame."
)

EXAMPLE: dict[str, Any] = {
    "cells": [["Month", "Sales"], ["Jan", 100], ["Feb", 150]],
    "features": ["bold", "currency"],
    "highlight": {"row": 1, "col": 1},
}


def _cells_shape_diagnostic(
    errors: list[ModelError], params: dict[str, Any], index: int | None,
) -> Diagnostic | None:
    cell_errors = [error for error in errors if error.loc[:1] == ("cells",)]
    if not cell_errors:
        return None
    if any(len(error.loc) <= 1 for error in cell_errors):
        return make_diagnostic(
            "invalid_field", "'cells' must be a non-empty 2D array", widget_index=index,
            field="cells")
    row_errors = [error for error in cell_errors if len(error.loc) == 2]
    if row_errors:
        row_index = row_errors[0].loc[1]
        return make_diagnostic(
            "invalid_field", "each spreadsheet row must be a non-empty array",
            widget_index=index, field="cells", evidence={"row": row_index})
    deep = [error for error in cell_errors if len(error.loc) >= 3]
    if not deep:
        return make_diagnostic(
            "invalid_field", "'cells' must be a non-empty 2D array", widget_index=index,
            field="cells")
    first = min(deep, key=lambda error: (error.loc[1], error.loc[2]))
    row_index, column = first.loc[1], first.loc[2]
    raw_cells = params.get("cells")
    raw_value: object = None
    if isinstance(raw_cells, list) and isinstance(row_index, int) and row_index < len(raw_cells):
        raw_row = raw_cells[row_index]
        if isinstance(raw_row, list) and isinstance(column, int) and column < len(raw_row):
            raw_value = raw_row[column]
    if isinstance(raw_value, float) and not math.isfinite(raw_value):
        return make_diagnostic(
            "invalid_field", "spreadsheet numbers must be finite", widget_index=index,
            field="cells", evidence={"row": row_index, "column": column})
    return make_diagnostic(
        "invalid_field", "spreadsheet cells must be scalar values", widget_index=index,
        field="cells", evidence={"row": row_index, "column": column})


def _features_shape_diagnostics(
    errors: list[ModelError], params: dict[str, Any], index: int | None,
) -> list[Diagnostic]:
    feature_errors = [error for error in errors if error.loc[:1] == ("features",)]
    if not feature_errors:
        return []
    item_indexes = sorted({
        error.loc[1] for error in feature_errors
        if len(error.loc) >= 2 and isinstance(error.loc[1], int)
    })
    raw_features = params.get("features")
    if not item_indexes:
        return [make_diagnostic(
            "invalid_field", "'features' must be an array of feature names",
            widget_index=index, field="features")]
    diagnostics: list[Diagnostic] = []
    for feature_index in item_indexes:
        raw_feature: object = None
        if isinstance(raw_features, list) and feature_index < len(raw_features):
            raw_feature = raw_features[feature_index]
        diagnostics.append(make_diagnostic(
            "invalid_feature", f"unknown spreadsheet feature {raw_feature!r}",
            widget_index=index, field="features", evidence={"feature": raw_feature}))
    return diagnostics


def _highlight_shape_diagnostics(
    errors: list[ModelError], params: dict[str, Any], index: int | None,
) -> list[Diagnostic]:
    highlight_errors = [error for error in errors if error.loc[:1] == ("highlight",)]
    if not highlight_errors:
        return []
    if any(len(error.loc) <= 1 for error in highlight_errors):
        return [make_diagnostic(
            "invalid_field", "'highlight' must be an object with row and col",
            widget_index=index, field="highlight")]
    diagnostics: list[Diagnostic] = []
    for key in ("row", "col"):
        if any(error.loc[:2] == ("highlight", key) for error in highlight_errors):
            diagnostics.append(make_diagnostic(
                "invalid_field", f"'highlight.{key}' must be a non-negative integer",
                widget_index=index, field="highlight"))
    raw_highlight = params.get("highlight")
    raw_cells = params.get("cells")
    cells_valid = (
        isinstance(raw_cells, list) and bool(raw_cells)
        and all(isinstance(row, list) and bool(row) for row in raw_cells)
    )
    if isinstance(raw_highlight, dict) and cells_valid:
        raw_row = raw_highlight.get("row")
        raw_col = raw_highlight.get("col")
        if isinstance(raw_row, int) and isinstance(raw_col, int):
            diagnostics.append(make_diagnostic(
                "invalid_field", "'highlight' is outside the spreadsheet grid",
                widget_index=index, field="highlight",
                evidence={"row": raw_row, "col": raw_col}))
    return diagnostics


def validate(params: dict[str, Any], index: int | None = None) -> list[Diagnostic]:
    diagnostics = unknown_field_diagnostics(KIND.value, params, Params, index)
    try:
        parsed = Params.model_validate(params)
    except ValidationError as error:
        errors = model_errors(error)
        cells_diagnostic = _cells_shape_diagnostic(errors, params, index)
        if cells_diagnostic is not None:
            diagnostics.append(cells_diagnostic)
        diagnostics.extend(_features_shape_diagnostics(errors, params, index))
        diagnostics.extend(_highlight_shape_diagnostics(errors, params, index))
        return diagnostics
    if parsed.features is not None:
        for feature in parsed.features:
            if feature not in SPREADSHEET_FEATURES:
                diagnostics.append(make_diagnostic(
                    "invalid_feature", f"unknown spreadsheet feature {feature!r}",
                    widget_index=index, field="features", evidence={"feature": feature}))
    if parsed.highlight is not None:
        row, col = parsed.highlight.row, parsed.highlight.col
        inside = (0 <= row < len(parsed.cells)
                  and 0 <= col < len(parsed.cells[row]))
        if not inside:
            diagnostics.append(make_diagnostic(
                "invalid_field", "'highlight' is outside the spreadsheet grid",
                widget_index=index, field="highlight", evidence={"row": row, "col": col}))
    return diagnostics
