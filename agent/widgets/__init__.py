"""Built-in widget registry. Add a kind by copying a module, registering it here, and adding its enum member."""
from __future__ import annotations

from typing import Any

from agent.contracts import Diagnostic, WidgetKind, make_diagnostic
from agent.widgets import (
    attention,
    conjugation,
    flashcard,
    function_plot,
    matrix_mul,
    notebook,
    softmax,
    spreadsheet,
)
from agent.widgets.types import ParamsProtocol, WidgetDef

__all__ = ["WIDGETS", "get_widget", "validate_params"]


def _definition(module: ParamsProtocol) -> WidgetDef:
    return WidgetDef(
        kind=module.KIND,
        params_model=module.Params,
        schema=module.SCHEMA,
        prompt=module.PROMPT,
        validate=module.validate,
        example=module.EXAMPLE,
    )


_MODULES: tuple[ParamsProtocol, ...] = (
    matrix_mul,
    attention,
    softmax,
    function_plot,
    notebook,
    spreadsheet,
    flashcard,
    conjugation,
)

WIDGETS: dict[WidgetKind, WidgetDef] = {
    module.KIND: _definition(module) for module in _MODULES
}


def get_widget(kind: str) -> WidgetDef | None:
    try:
        member = WidgetKind(kind)
    except ValueError:
        return None
    return WIDGETS.get(member)


def validate_params(
    kind: str, params: Any, *, index: int | None = None,
) -> list[Diagnostic]:
    if not isinstance(params, dict):
        return [make_diagnostic(
            "invalid_field", "'params' must be an object", widget_index=index,
            field="params")]
    if not params:
        return [make_diagnostic(
            "invalid_field", "'params' must not be empty", widget_index=index,
            field="params")]
    definition = get_widget(kind)
    if definition is None:
        diagnostics = [
            make_diagnostic(
                "unknown_field", f"unknown param '{key}' for widget '{kind}'",
                severity="warning", widget_index=index, field=str(key))
            for key in params
        ]
        diagnostics.append(make_diagnostic(
            "unknown_widget", f"unknown widget kind {kind!r}", widget_index=index,
            field="widget"))
        return diagnostics
    return definition.validate(params, index)
