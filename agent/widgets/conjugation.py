"""Conjugation widget scaffold. Activate by adding CONJUGATION to WidgetKind and WIDGETS."""
from __future__ import annotations

from typing import Annotated, Any

from pydantic import Field, ValidationError

from agent.widgets.types import (
    BaseWidgetParams,
    Diagnostic,
    NonBlankStr,
    OptionalNonBlankStr,
    model_errors,
    shape_diagnostics,
    unknown_field_diagnostics,
)

KIND: str = "conjugation"


class Form(BaseWidgetParams):
    label: NonBlankStr
    form: NonBlankStr


class Params(BaseWidgetParams):
    lemma: NonBlankStr
    language: NonBlankStr
    headword: NonBlankStr
    forms: Annotated[list[Form], Field(min_length=1)]
    note: OptionalNonBlankStr = None


SCHEMA: dict[str, Any] = {
    "required": ["lemma", "language", "headword", "forms"],
    "properties": {
        "lemma": {"type": "string", "pattern": "\\S"},
        "language": {"type": "string", "pattern": "\\S"},
        "headword": {"type": "string", "pattern": "\\S"},
        "forms": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "required": ["label", "form"],
                "properties": {
                    "label": {"type": "string", "pattern": "\\S"},
                    "form": {"type": "string", "pattern": "\\S"},
                },
            },
        },
        "note": {"type": "string", "pattern": "\\S"},
    },
}

PROMPT = (
    "a verb paradigm or inflection table is shown/discussed → params "
    "{lemma, language, headword, forms: [{label, form}]} (the dictionary form, language, "
    "displayed headword, and labelled inflections), optional note on the pattern."
)

EXAMPLE: dict[str, Any] = {
    "lemma": "hablar",
    "language": "Spanish",
    "headword": "hablar (presente)",
    "forms": [
        {"label": "yo", "form": "hablo"},
        {"label": "tú", "form": "hablas"},
        {"label": "él/ella", "form": "habla"},
    ],
}


def validate(params: dict[str, Any], index: int | None = None) -> list[Diagnostic]:
    diagnostics = unknown_field_diagnostics(KIND, params, Params, index)
    try:
        Params.model_validate(params)
    except ValidationError as error:
        diagnostics.extend(shape_diagnostics(KIND, model_errors(error), index))
    return diagnostics
