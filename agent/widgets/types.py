"""Shared widget contracts, pydantic base models and diagnostic helpers."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Annotated, Any, Callable, Protocol

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    FiniteFloat,
    ValidationError,
)

from agent.contracts import (
    Diagnostic,
    WidgetKind,
    dedupe_diagnostics,
    diagnostic_codes,
    error_diagnostics,
    has_errors,
    is_finite_number,
    make_diagnostic,
)

__all__ = [
    "BaseWidgetParams",
    "Diagnostic",
    "FiniteFloat",
    "Matrix",
    "ModelError",
    "NonBlankStr",
    "OptionalNonBlankStr",
    "OptionalNumber",
    "OptionalPositiveNumber",
    "OptionalStringList",
    "ParamsProtocol",
    "Slider",
    "Sliders",
    "ValidateFn",
    "WidgetDef",
    "dedupe_diagnostics",
    "diagnostic_codes",
    "error_diagnostics",
    "has_errors",
    "is_finite_number",
    "make_diagnostic",
    "matrix_field_diagnostic",
    "matrix_shape_diagnostics",
    "model_errors",
    "ragged_matrix_diagnostic",
    "shape_diagnostics",
    "slider_diagnostics",
    "slider_shape_diagnostics",
    "unknown_field_diagnostics",
]


class BaseWidgetParams(BaseModel):
    model_config = ConfigDict(strict=True, extra="ignore")


def reject_explicit_none(value: object) -> object:
    if value is None:
        raise ValueError("null is not allowed")
    return value


def _require_nonblank(value: str) -> str:
    if not value.strip():
        raise ValueError("must be a non-empty string")
    return value


type NonBlankStr = Annotated[str, AfterValidator(_require_nonblank)]
type OptionalNonBlankStr = Annotated[
    NonBlankStr | None, BeforeValidator(reject_explicit_none)]
type OptionalNumber = Annotated[FiniteFloat | None, BeforeValidator(reject_explicit_none)]
type PositiveNumber = Annotated[FiniteFloat, Field(gt=0)]
type OptionalPositiveNumber = Annotated[
    PositiveNumber | None, BeforeValidator(reject_explicit_none)]
type OptionalStringList = Annotated[
    list[str] | None, BeforeValidator(reject_explicit_none)]
type Matrix = Annotated[
    list[Annotated[list[FiniteFloat], Field(min_length=1)]],
    Field(min_length=1),
]


class Slider(BaseWidgetParams):
    name: str
    min: OptionalNumber = None
    max: OptionalNumber = None
    value: OptionalNumber = None
    step: OptionalNumber = None


type Sliders = Annotated[list[Slider | str] | None, BeforeValidator(reject_explicit_none)]


type ValidateFn = Callable[[dict[str, Any], int | None], list[Diagnostic]]


class ParamsProtocol(Protocol):
    """Uniform export surface of a per-kind widget module."""

    @property
    def KIND(self) -> WidgetKind: ...

    @property
    def Params(self) -> type[BaseWidgetParams]: ...

    @property
    def SCHEMA(self) -> dict[str, Any]: ...

    @property
    def PROMPT(self) -> str: ...

    @property
    def EXAMPLE(self) -> dict[str, Any]: ...

    @staticmethod
    def validate(params: dict[str, Any], index: int | None = None) -> list[Diagnostic]: ...


@dataclass(frozen=True)
class WidgetDef:
    kind: WidgetKind
    params_model: type[BaseWidgetParams]
    schema: dict[str, Any]
    prompt: str
    validate: ValidateFn
    example: dict[str, Any]

    @property
    def allowed_fields(self) -> frozenset[str]:
        return frozenset(self.params_model.model_fields)


@dataclass(frozen=True)
class ModelError:
    type: str
    loc: tuple[int | str, ...]
    msg: str


def model_errors(error: ValidationError) -> list[ModelError]:
    return [
        ModelError(type=item["type"], loc=tuple(item["loc"]), msg=item["msg"])
        for item in error.errors()
    ]


def unknown_field_diagnostics(
    kind: str, params: Mapping[str, Any], model: type[BaseWidgetParams],
    index: int | None,
) -> list[Diagnostic]:
    allowed = set(model.model_fields)
    return [
        make_diagnostic(
            "unknown_field", f"unknown param '{key}' for widget '{kind}'",
            severity="warning", widget_index=index, field=str(key))
        for key in params if key not in allowed
    ]


def shape_diagnostics(
    kind: str, errors: list[ModelError], index: int | None,
) -> list[Diagnostic]:
    diagnostics: list[Diagnostic] = []
    for error in errors:
        field_name = ".".join(str(part) for part in error.loc) or "params"
        diagnostics.append(make_diagnostic(
            "invalid_field",
            f"'{field_name}' is invalid for widget '{kind}': {error.msg}",
            widget_index=index, field=field_name))
    return diagnostics


def matrix_field_diagnostic(
    field_name: str, error: ModelError, index: int | None,
) -> Diagnostic:
    loc = error.loc
    if len(loc) <= 1:
        return make_diagnostic(
            "invalid_matrix", f"'{field_name}' must be a non-empty 2D number array",
            widget_index=index, field=field_name)
    if len(loc) == 2:
        return make_diagnostic(
            "invalid_matrix", f"'{field_name}[{loc[1]}]' must be a non-empty row",
            widget_index=index, field=field_name, evidence={"row": loc[1]})
    return make_diagnostic(
        "invalid_matrix", f"'{field_name}[{loc[1]}][{loc[2]}]' must be a finite number",
        widget_index=index, field=field_name,
        evidence={"row": loc[1], "column": loc[2]})


def matrix_shape_diagnostics(
    fields: tuple[str, ...], errors: list[ModelError], index: int | None,
) -> list[Diagnostic]:
    diagnostics: list[Diagnostic] = []
    for field_name in fields:
        matches = [error for error in errors if error.loc[:1] == (field_name,)]
        if matches:
            diagnostics.append(matrix_field_diagnostic(field_name, matches[0], index))
    return diagnostics


def ragged_matrix_diagnostic(
    field_name: str, matrix: list[list[float]], index: int | None,
) -> Diagnostic | None:
    width = len(matrix[0])
    for row_index, row in enumerate(matrix):
        if len(row) != width:
            return make_diagnostic(
                "invalid_matrix", f"'{field_name}' has ragged rows",
                widget_index=index, field=field_name,
                evidence={"row": row_index, "expected_width": width, "width": len(row)})
    return None


def slider_shape_diagnostics(
    errors: list[ModelError], params: Mapping[str, Any], index: int | None,
) -> list[Diagnostic]:
    raw_sliders = params.get("sliders")
    if not isinstance(raw_sliders, list):
        return [make_diagnostic(
            "invalid_field", "'sliders' must be an array", widget_index=index,
            field="sliders")]
    by_index: dict[int, ModelError] = {}
    for error in errors:
        if (len(error.loc) >= 2 and error.loc[0] == "sliders"
                and isinstance(error.loc[1], int)):
            by_index.setdefault(error.loc[1], error)
    diagnostics: list[Diagnostic] = []
    for slider_index, error in sorted(by_index.items()):
        raw_item = raw_sliders[slider_index] if slider_index < len(raw_sliders) else None
        if not isinstance(raw_item, (dict, str)):
            diagnostics.append(make_diagnostic(
                "invalid_field", "each slider must be a name or object", widget_index=index,
                field="sliders", evidence={"slider_index": slider_index}))
            continue
        if isinstance(raw_item, str):
            continue
        field_name = next(
            (str(part) for part in error.loc[2:]
             if isinstance(part, str) and part != "Slider"), "")
        if field_name == "name":
            diagnostics.append(make_diagnostic(
                "invalid_field", "slider 'name' must be a valid identifier",
                widget_index=index, field="sliders",
                evidence={"slider_index": slider_index}))
            continue
        name = str(raw_item.get("name"))
        if field_name in ("min", "max", "value", "step"):
            diagnostics.append(make_diagnostic(
                "invalid_field", f"slider '{name}' has non-numeric '{field_name}'",
                widget_index=index, field="sliders", control=name,
                evidence={"slider_index": slider_index, "key": field_name}))
            continue
        diagnostics.append(make_diagnostic(
            "invalid_field", "each slider must be a name or object", widget_index=index,
            field="sliders", evidence={"slider_index": slider_index}))
    return diagnostics


def slider_diagnostics(
    sliders: list[Slider | str] | None, index: int | None,
) -> list[Diagnostic]:
    if sliders is None:
        return []
    diagnostics: list[Diagnostic] = []
    names: set[str] = set()
    for slider_index, slider in enumerate(sliders):
        if isinstance(slider, str):
            name = slider
            if not name.isidentifier():
                diagnostics.append(make_diagnostic(
                    "invalid_field", f"slider '{name}' is not a valid identifier",
                    widget_index=index, field="sliders",
                    evidence={"slider_index": slider_index, "name": name}))
            elif name in names:
                diagnostics.append(make_diagnostic(
                    "invalid_field", f"duplicate slider name '{name}'", widget_index=index,
                    field="sliders", control=name, evidence={"slider_index": slider_index}))
            else:
                names.add(name)
            continue
        name = slider.name
        if not name.isidentifier():
            diagnostics.append(make_diagnostic(
                "invalid_field", "slider 'name' must be a valid identifier",
                widget_index=index, field="sliders",
                evidence={"slider_index": slider_index}))
            continue
        if name in names:
            diagnostics.append(make_diagnostic(
                "invalid_field", f"duplicate slider name '{name}'", widget_index=index,
                field="sliders", control=name, evidence={"slider_index": slider_index}))
        names.add(name)
        if slider.step is not None and slider.step <= 0:
            diagnostics.append(make_diagnostic(
                "invalid_field", f"slider '{name}' step must be positive", widget_index=index,
                field="sliders", control=name, evidence={"key": "step"}))
        low, high, value = slider.min, slider.max, slider.value
        if low is not None and high is not None and low > high:
            diagnostics.append(make_diagnostic(
                "invalid_field", f"slider '{name}' min exceeds max", widget_index=index,
                field="sliders", control=name, evidence={"min": low, "max": high}))
        if value is not None:
            if low is not None and value < low:
                diagnostics.append(make_diagnostic(
                    "invalid_field", f"slider '{name}' value is below min", widget_index=index,
                    field="sliders", control=name, evidence={"value": value, "min": low}))
            if high is not None and value > high:
                diagnostics.append(make_diagnostic(
                    "invalid_field", f"slider '{name}' value is above max", widget_index=index,
                    field="sliders", control=name, evidence={"value": value, "max": high}))
    return diagnostics

