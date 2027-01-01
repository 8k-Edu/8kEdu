"""Flashcard widget."""
from __future__ import annotations

from typing import Annotated, Any

from pydantic import Field, FiniteFloat, ValidationError

from agent.contracts import WidgetKind
from agent.widgets.types import (
    BaseWidgetParams,
    Diagnostic,
    NonBlankStr,
    OptionalNonBlankStr,
    make_diagnostic,
    model_errors,
    shape_diagnostics,
    unknown_field_diagnostics,
)

KIND: WidgetKind = WidgetKind.FLASHCARD


class Media(BaseWidgetParams):
    image: OptionalNonBlankStr = None
    audio: OptionalNonBlankStr = None
    start: Annotated[FiniteFloat, Field(ge=0)] | None = None
    end: Annotated[FiniteFloat, Field(ge=0)] | None = None


class Params(BaseWidgetParams):
    front: NonBlankStr
    back: NonBlankStr
    cloze: OptionalNonBlankStr = None
    media: Media | None = None


SCHEMA: dict[str, Any] = {
    "required": ["front", "back"],
    "properties": {
        "front": {"type": "string", "pattern": "\\S"},
        "back": {"type": "string", "pattern": "\\S"},
        "cloze": {"type": "string", "pattern": "\\S"},
        "media": {
            "type": "object",
            "x-start-lte-end": True,
            "properties": {
                "image": {"type": "string", "pattern": "\\S"},
                "audio": {"type": "string", "pattern": "\\S"},
                "start": {"type": "number", "minimum": 0},
                "end": {"type": "number", "minimum": 0},
            },
        },
    },
}

PROMPT = (
    "the lecture teaches a term, definition, or fact worth recalling later → params "
    "{front, back} (prompt and answer), optional cloze (the blanked word) and media "
    "{image, audio, start, end} when the frame or audio carries the idea."
)

EXAMPLE: dict[str, Any] = {
    "front": "What does an attention head compute?",
    "back": "A weighted mix of value vectors using query-key similarity",
}


def validate(params: dict[str, Any], index: int | None = None) -> list[Diagnostic]:
    diagnostics = unknown_field_diagnostics(KIND, params, Params, index)
    try:
        parsed = Params.model_validate(params)
    except ValidationError as error:
        diagnostics.extend(shape_diagnostics(KIND, model_errors(error), index))
        return diagnostics
    if (parsed.media is not None and parsed.media.start is not None
            and parsed.media.end is not None and parsed.media.start > parsed.media.end):
        diagnostics.append(make_diagnostic(
            "invalid_field", "'media.start' must not exceed 'media.end'",
            widget_index=index, field="media"))
    return diagnostics
