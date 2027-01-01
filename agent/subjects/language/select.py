"""Word salience and vocabulary budget helpers for the language subject."""
from __future__ import annotations

import re
from collections import Counter
from collections.abc import Sequence

from agent.subjects.language.types import Card, VocabBudget
from agent.video_meta import Cue

_WORD_RE = re.compile(r"[^\W\d_]+(?:'[^\W\d_]+)?", re.UNICODE)

_STOPWORDS = frozenset({
    "a", "an", "and", "are", "as", "at", "be", "but", "by", "can", "de", "del",
    "do", "does", "el", "en", "es", "et", "for", "from", "ha", "has", "have",
    "he", "her", "his", "i", "in", "is", "it", "its", "la", "las", "le", "les",
    "lo", "los", "me", "mi", "my", "no", "not", "o", "of", "on", "or", "para",
    "pero", "por", "que", "se", "she", "si", "so", "su", "that", "the", "their",
    "them", "they", "this", "to", "un", "una", "uno", "unos", "was", "we",
    "were", "with", "y", "yo", "you", "your",
})
_STOPWORD_PENALTY = 0.1


def _tokens(text: str) -> list[str]:
    return [token.lower() for token in _WORD_RE.findall(text)]


def _salience_from_texts(texts: Sequence[str], word: str) -> float:
    target = word.strip().lower()
    if not target:
        return 0.0
    counts = Counter(token for text in texts for token in _tokens(text))
    count = counts.get(target, 0)
    if count == 0:
        return 0.0
    score = count / max(counts.values())
    if target in _STOPWORDS:
        score *= _STOPWORD_PENALTY
    return max(0.0, min(1.0, score))


def word_salience(cues: Sequence[Cue], word: str) -> float:
    return _salience_from_texts([cue["text"] for cue in cues], word)


def rank_words(cues: Sequence[Cue], limit: int = 24) -> list[str]:
    if limit <= 0:
        return []
    counts = Counter(token for cue in cues for token in _tokens(cue["text"]))
    words = [word for word in counts if len(word) > 1 and word not in _STOPWORDS]
    return sorted(words, key=lambda word: (-counts[word], word))[:limit]


def allocate(
    cards: Sequence[Card],
    budget: VocabBudget,
    *,
    cues: Sequence[Cue] = (),
) -> list[Card]:
    if budget.total <= 0 or not cards:
        return []
    texts = (
        [cue["text"] for cue in cues]
        if cues
        else [card.sentence or card.front for card in cards]
    )
    scores = [_salience_from_texts(texts, card.word or card.front) for card in cards]
    ranked = sorted(range(len(cards)), key=lambda index: (-scores[index], index))
    kinds = list(dict.fromkeys(card.kind for card in cards))
    floor = max(0, min(budget.per_kind_floor, budget.total // max(1, len(kinds))))
    picked: list[int] = []
    for kind in kinds:
        chosen = 0
        for index in ranked:
            if chosen >= floor or len(picked) >= budget.total:
                break
            if cards[index].kind == kind:
                picked.append(index)
                chosen += 1
    for index in ranked:
        if len(picked) >= budget.total:
            break
        if index not in picked:
            picked.append(index)
    return [cards[index] for index in sorted(picked)]
