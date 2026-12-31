"""Prompt helpers for language-subject stages (skeleton)."""
from __future__ import annotations

CARD_LENS = ""
SELECT_LENS = ""


def with_lens(base: str, lens: str) -> str:
    if not lens.strip():
        return base
    return f"{base}\n\nSUBJECT LENS: {lens}"


def card_system_prompt(base: str) -> str:
    return with_lens(base, CARD_LENS)


def select_system_prompt(base: str) -> str:
    return with_lens(base, SELECT_LENS)
