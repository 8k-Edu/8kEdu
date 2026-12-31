"""Matrix multiplication widget contract and validation."""
from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from agent.contracts import Diagnostic, WidgetKind, make_diagnostic
from agent.widgets.types import (
    BaseWidgetParams,
    Matrix,
    matrix_shape_diagnostics,
    model_errors,
    ragged_matrix_diagnostic,
    unknown_field_diagnostics,
)

KIND: WidgetKind = WidgetKind.MATRIX_MUL


class Params(BaseWidgetParams):
    a: Matrix
    b: Matrix


SCHEMA: dict[str, Any] = {
    "required": ["a", "b"],
    "properties": {
        "a": {"$ref": "#/$defs/matrix"},
        "b": {"$ref": "#/$defs/matrix"},
    },
}

PROMPT = (
    "a matrix multiplication is shown/discussed → params {a, b} (2D number arrays)"
)

EXAMPLE: dict[str, Any] = {
    "a": [[1, 2], [3, 4]],
    "b": [[5, 6], [7, 8]],
}


def validate(params: dict[str, Any], index: int | None = None) -> list[Diagnostic]:
    diagnostics = unknown_field_diagnostics(KIND.value, params, Params, index)
    try:
        parsed = Params.model_validate(params)
    except ValidationError as error:
        diagnostics.extend(matrix_shape_diagnostics(("a", "b"), model_errors(error), index))
        return diagnostics
    valid_matrices: dict[str, list[list[float]]] = {}
    for field_name, matrix in (("a", parsed.a), ("b", parsed.b)):
        ragged = ragged_matrix_diagnostic(field_name, matrix, index)
        if ragged is not None:
            diagnostics.append(ragged)
        else:
            valid_matrices[field_name] = matrix
    a = valid_matrices.get("a")
    b = valid_matrices.get("b")
    if a is not None and b is not None and len(a[0]) != len(b):
        diagnostics.append(make_diagnostic(
            "invalid_matrix", "matrix_mul inner dimensions do not match", widget_index=index,
            field="params", evidence={"a_columns": len(a[0]), "b_rows": len(b)}))
    return diagnostics
