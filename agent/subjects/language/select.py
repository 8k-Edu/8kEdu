"""Word salience and vocabulary budget helpers for the language subject (skeleton)."""
from __future__ import annotations

import re
from collections import Counter
from collections.abc import Sequence

from agent.subjects.language.types import Card, VocabBudget

_WORD_RE = re.compile(r"[^\W\d_]+(?:'[^\W\d_]+)?", re.UNICODE)


def word_salience(text: str) -> list[str]:
    counts = Counter(
        token.lower() for token in _WORD_RE.findall(text) if len(token) >= 3)
    return [word for word, _ in sorted(
        counts.items(), key=lambda item: (-item[1], -len(item[0]), item[0]))]


def allocate(cards: Sequence[Card], budget: VocabBudget) -> list[Card]:
    if len(cards) <= budget.total:
        return list(cards)
    kinds = list(dict.fromkeys(card.kind for card in cards))
    floor = min(budget.per_kind_floor, budget.total // max(1, len(kinds)))
    picked: list[int] = []
    for kind in kinds:
        for index, card in enumerate(cards):
            if len(picked) >= budget.total:
                break
            if card.kind == kind and sum(1 for i in picked if cards[i].kind == kind) < floor:
                picked.append(index)
    for index in range(len(cards)):
        if len(picked) >= budget.total:
            break
        if index not in picked:
            picked.append(index)
    return [cards[index] for index in sorted(picked)]
