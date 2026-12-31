"""Prompt lenses for language-subject stages."""
from __future__ import annotations

CARD_LENS = (
    "The video is a language lesson. Focus cards on the grammar rule, pattern, or "
    "vocabulary the teacher explicitly explains, using their examples in the target language."
)
SELECT_LENS = (
    "The video is a language lesson. Select moments where the teacher explicitly finishes "
    "explaining a grammar rule, pattern, or vocabulary set."
)
IMMERSION_CARD_LENS = (
    "The video is native-language immersion. Focus cards on complete, natural sentences from "
    "the speech that teach a high-frequency word or structure."
)
IMMERSION_SELECT_LENS = (
    "The video is native-language immersion. Select moments with a complete, natural sentence "
    "worth mining for a high-frequency word or structure."
)


def with_lens(base: str, lens: str) -> str:
    if not lens.strip():
        return base
    return f"{base}\n\nSUBJECT LENS: {lens}"


def card_system_prompt(base: str) -> str:
    return with_lens(base, CARD_LENS)


def select_system_prompt(base: str) -> str:
    return with_lens(base, SELECT_LENS)


def immersion_card_system_prompt(base: str) -> str:
    return with_lens(base, IMMERSION_CARD_LENS)


def immersion_select_system_prompt(base: str) -> str:
    return with_lens(base, IMMERSION_SELECT_LENS)
