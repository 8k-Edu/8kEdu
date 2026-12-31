"""Function plot widget contract and validation."""
from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from agent.contracts import Diagnostic, WidgetKind, make_diagnostic
from agent.widgets.types import (
    BaseWidgetParams,
    NonBlankStr,
    Sliders,
    model_errors,
    slider_diagnostics,
    slider_shape_diagnostics,
    unknown_field_diagnostics,
)

KIND: WidgetKind = WidgetKind.FUNCTION_PLOT


class Params(BaseWidgetParams):
    expr: NonBlankStr
    sliders: Sliders = None
    x_min: object = None
    x_max: object = None


SCHEMA: dict[str, Any] = {
    "required": ["expr"],
    "properties": {
        "expr": {
            "type": "string", "pattern": "\\S",
            "description": "A JavaScript expression in x and the slider names.",
        },
        "sliders": {"$ref": "#/$defs/sliders"},
    },
}

PROMPT = (
    "a 2D single-variable curve y=f(x) ONLY → params {expr (JS, in x + slider names), sliders}.\n"
    "  Do NOT use this for a surface, a 3D shape, or a two-variable function — it cannot render those."
)

EXAMPLE: dict[str, Any] = {
    "expr": "a * x + 1",
    "sliders": [{"name": "a", "min": -2.0, "max": 2.0, "value": 1.0}],
}


def validate(params: dict[str, Any], index: int | None = None) -> list[Diagnostic]:
    diagnostics = unknown_field_diagnostics(KIND.value, params, Params, index)
    try:
        parsed = Params.model_validate(params)
    except ValidationError as error:
        errors = model_errors(error)
        if any(item.loc[:1] == ("expr",) for item in errors):
            diagnostics.append(make_diagnostic(
                "invalid_field", "'expr' must be a non-empty string", widget_index=index,
                field="expr"))
        if any(item.loc[:1] == ("sliders",) for item in errors):
            diagnostics.extend(slider_shape_diagnostics(errors, params, index))
        return diagnostics
    diagnostics.extend(slider_diagnostics(parsed.sliders, index))
    return diagnostics
