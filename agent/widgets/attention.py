"""Attention widget contract and validation."""
from __future__ import annotations

from typing import Annotated, Any

from pydantic import BeforeValidator, ValidationError

from agent.contracts import Diagnostic, WidgetKind, make_diagnostic
from agent.widgets.types import (
    BaseWidgetParams,
    Matrix,
    matrix_shape_diagnostics,
    model_errors,
    ragged_matrix_diagnostic,
    reject_explicit_none,
    unknown_field_diagnostics,
)

KIND: WidgetKind = WidgetKind.ATTENTION


class Params(BaseWidgetParams):
    q: Matrix
    k: Matrix
    v: Annotated[Matrix | None, BeforeValidator(reject_explicit_none)] = None


SCHEMA: dict[str, Any] = {
    "required": ["q", "k"],
    "properties": {
        "q": {"$ref": "#/$defs/matrix"},
        "k": {"$ref": "#/$defs/matrix"},
    },
}

PROMPT = "queries/keys/attention weights → params {q, k} (2D arrays, same col count)"

EXAMPLE: dict[str, Any] = {
    "q": [[1, 0], [0, 1]],
    "k": [[1, 0], [0, 1]],
}


def validate(params: dict[str, Any], index: int | None = None) -> list[Diagnostic]:
    diagnostics = unknown_field_diagnostics(KIND.value, params, Params, index)
    try:
        parsed = Params.model_validate(params)
    except ValidationError as error:
        diagnostics.extend(matrix_shape_diagnostics(
            ("q", "k", "v"), model_errors(error), index))
        return diagnostics
    q_ragged = ragged_matrix_diagnostic("q", parsed.q, index)
    if q_ragged is not None:
        diagnostics.append(q_ragged)
    k_ragged = ragged_matrix_diagnostic("k", parsed.k, index)
    if k_ragged is not None:
        diagnostics.append(k_ragged)
    if q_ragged is None and k_ragged is None and len(parsed.q[0]) != len(parsed.k[0]):
        diagnostics.append(make_diagnostic(
            "invalid_matrix", "attention query/key dimensions do not match",
            widget_index=index, field="params",
            evidence={"q_columns": len(parsed.q[0]), "k_columns": len(parsed.k[0])}))
    if parsed.v is not None:
        v_ragged = ragged_matrix_diagnostic("v", parsed.v, index)
        if v_ragged is not None:
            diagnostics.append(v_ragged)
        elif k_ragged is None and len(parsed.v) != len(parsed.k):
            diagnostics.append(make_diagnostic(
                "invalid_matrix", "attention value rows must match key rows",
                widget_index=index, field="v",
                evidence={"v_rows": len(parsed.v), "k_rows": len(parsed.k)}))
    return diagnostics
