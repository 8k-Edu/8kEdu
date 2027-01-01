"""Card constructors: pure input→Card builders, no LLM or media fetch.

Each class holds the raw inputs and `build()` produces the Card that a future CardGenerator
turns into an Anki note via card-specific templates.
"""
from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from agent.subjects.language.types import Card, ConjugationRule
from agent.video_meta import Cue, Frame


def _cloze(sentence: str, word: str) -> str:
    if not word:
        raise ValueError("cloze requires a target word")
    pattern = re.compile(rf"(?<!\w){re.escape(word)}(?!\w)", re.IGNORECASE)
    match = pattern.search(sentence)
    if match is None:
        raise ValueError(f"word {word!r} is not present in sentence {sentence!r}")
    return f"{sentence[:match.start()]}{{{{c1::{word}}}}}{sentence[match.end():]}"


def _checked(card: Card) -> Card:
    return Card.model_validate(card.model_dump())


def _lines(*parts: str) -> str:
    return "\n".join(part for part in parts if part)


@dataclass(frozen=True)
class SentenceMiningCard:
    sentence: str
    translation: str
    word: str = ""
    audio: str = ""
    image: str = ""
    source: str = ""
    time: float = 0.0
    tags: Sequence[str] = ()

    @classmethod
    def from_cue(
        cls,
        cue: Cue,
        word: str,
        translation: str = "",
        *,
        frame: Frame | None = None,
        audio: str = "",
        image: str = "",
        source: str = "",
        tags: Sequence[str] = (),
    ) -> SentenceMiningCard:
        return cls(
            sentence=cue["text"],
            translation=translation,
            word=word,
            audio=audio,
            image=image if image else (frame["file"] if frame is not None else ""),
            source=source,
            time=cue["start"],
            tags=tags,
        )

    def build(self) -> Card:
        front = _cloze(self.sentence, self.word) if self.word else self.sentence
        return _checked(Card(
            kind="sentence",
            front=front,
            back=_lines(self.word, self.translation, self.sentence),
            word=self.word,
            sentence=self.sentence,
            audio=self.audio,
            image=self.image,
            source=self.source,
            time=self.time,
            tags=list(self.tags),
        ))


@dataclass(frozen=True)
class ClozeCard:
    sentence: str
    word: str
    audio: str = ""
    image: str = ""
    source: str = ""
    time: float = 0.0
    tags: Sequence[str] = ()

    @classmethod
    def from_cue(
        cls,
        cue: Cue,
        word: str,
        *,
        frame: Frame | None = None,
        audio: str = "",
        image: str = "",
        source: str = "",
        tags: Sequence[str] = (),
    ) -> ClozeCard:
        return cls(
            sentence=cue["text"],
            word=word,
            audio=audio,
            image=image if image else (frame["file"] if frame is not None else ""),
            source=source,
            time=cue["start"],
            tags=tags,
        )

    def build(self) -> Card:
        return _checked(Card(
            kind="cloze",
            front=_cloze(self.sentence, self.word),
            back=self.word,
            word=self.word,
            sentence=self.sentence,
            audio=self.audio,
            image=self.image,
            source=self.source,
            time=self.time,
            tags=list(self.tags),
        ))


@dataclass(frozen=True)
class PatternCard:
    rule: ConjugationRule
    audio: str = ""
    image: str = ""
    source: str = ""
    time: float = 0.0
    tags: Sequence[str] = ()

    def build(self) -> Card:
        if not self.rule.forms:
            raise ValueError(f"conjugation rule {self.rule.lemma!r} has no forms")
        front = (
            f"Conjugate {self.rule.lemma} ({self.rule.pattern_name})"
            if self.rule.pattern_name
            else f"Conjugate {self.rule.lemma}"
        )
        back = "\n".join(f"{item.label}: {item.form}" for item in self.rule.forms)
        extra_tags = [tag for tag in (self.rule.language, self.rule.pattern_name) if tag]
        return _checked(Card(
            kind="pattern",
            front=front,
            back=back,
            word=self.rule.lemma,
            audio=self.audio,
            image=self.image,
            source=self.source,
            time=self.time,
            tags=[*extra_tags, *self.tags],
        ))


@dataclass(frozen=True)
class VocabularyCard:
    word: str
    definition: str
    sentence: str = ""
    audio: str = ""
    image: str = ""
    source: str = ""
    time: float = 0.0
    tags: Sequence[str] = ()

    def build(self) -> Card:
        if not self.word and not self.sentence:
            raise ValueError("vocabulary card requires a word or example sentence")
        return _checked(Card(
            kind="vocab",
            front=self.word or self.sentence,
            back=_lines(self.definition, self.sentence),
            word=self.word,
            sentence=self.sentence,
            audio=self.audio,
            image=self.image,
            source=self.source,
            time=self.time,
            tags=list(self.tags),
        ))
