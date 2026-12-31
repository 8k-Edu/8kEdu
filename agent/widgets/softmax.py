"""Softmax widget contract and validation."""
from __future__ import annotations

from typing import Annotated, Any

from pydantic import Field, FiniteFloat, ValidationError

from agent.contracts import Diagnostic, WidgetKind, make_diagnostic
from agent.widgets.types import (
    BaseWidgetParams,
    OptionalPositiveNumber,
    model_errors,
    unknown_field_diagnostics,
)

KIND: WidgetKind = WidgetKind.SOFTMAX


class Params(BaseWidgetParams):
    logits: Annotated[list[FiniteFloat], Field(min_length=2)]
    temperature: OptionalPositiveNumber = None


SCHEMA: dict[str, Any] = {
    "required": ["logits"],
    "properties": {
        "logits": {"type": "array", "minItems": 2, "items": {"type": "number"}},
        "temperature": {"type": "number", "exclusiveMinimum": 0},
    },
}

PROMPT = "logits→probabilities / sampling / temperature → params {logits} (numbers)"

EXAMPLE: dict[str, Any] = {"logits": [2.0, 0.5], "temperature": 1.0}


def validate(params: dict[str, Any], index: int | None = None) -> list[Diagnostic]:
    diagnostics = unknown_field_diagnostics(KIND.value, params, Params, index)
    try:
        Params.model_validate(params)
    except ValidationError as error:
        errors = model_errors(error)
        logits_errors = [item for item in errors if item.loc[:1] == ("logits",)]
        if logits_errors:
            element_indexes = [
                item.loc[1] for item in logits_errors
                if len(item.loc) >= 2 and isinstance(item.loc[1], int)
            ]
            if element_indexes:
                diagnostics.append(make_diagnostic(
                    "invalid_field", "'logits' must contain only finite numbers",
                    widget_index=index, field="logits",
                    evidence={"index": min(element_indexes)}))
            else:
                diagnostics.append(make_diagnostic(
                    "invalid_field", "'logits' must be an array of at least 2 numbers",
                    widget_index=index, field="logits"))
        if any(item.loc[:1] == ("temperature",) for item in errors):
            diagnostics.append(make_diagnostic(
                "invalid_field", "'temperature' must be a finite number greater than 0",
                widget_index=index, field="temperature"))
    return diagnostics
