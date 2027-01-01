"""Deterministic text-driven card generation over a transcript and keyframes."""
from __future__ import annotations

import re
from collections.abc import Sequence

from agent.subjects.language.cards import (
    ClozeCard,
    SentenceMiningCard,
    VocabularyCard,
)
from agent.subjects.language.media import nearest_frame
from agent.subjects.language.select import allocate, rank_words
from agent.subjects.language.types import Card, VocabBudget
from agent.video_meta import Cue, Frame


def _match_word(text: str, word: str) -> re.Match[str] | None:
    pattern = re.compile(rf"(?<!\w){re.escape(word)}(?!\w)", re.IGNORECASE)
    return pattern.search(text)


def generate_cards(
    cues: Sequence[Cue],
    frames: Sequence[Frame],
    *,
    source: str,
    target_language: str = "",
    budget: VocabBudget | None = None,
) -> list[Card]:
    if not cues:
        return []
    tags = (target_language,) if target_language else ()
    candidates: list[Card] = []
    for index, word in enumerate(rank_words(cues, limit=16)):
        cue_index = next(
            (i for i, cue in enumerate(cues) if _match_word(cue["text"], word)),
            None,
        )
        if cue_index is None:
            continue
        cue = cues[cue_index]
        match = _match_word(cue["text"], word)
        surface = match.group(0) if match is not None else word
        frame = nearest_frame(frames, cue["start"])
        image = frame["file"] if frame is not None else ""
        candidates.append(VocabularyCard(
            word=word,
            definition="",
            sentence=cue["text"],
            image=image,
            source=source,
            time=cue["start"],
            tags=tags,
        ).build())
        if index % 2 == 0:
            candidates.append(SentenceMiningCard.from_cue(
                cue,
                surface,
                frame=frame,
                source=source,
                tags=tags,
            ).build())
        else:
            candidates.append(ClozeCard.from_cue(
                cue,
                surface,
                frame=frame,
                source=source,
                tags=tags,
            ).build())
    return allocate(candidates, budget or VocabBudget(), cues=cues)
