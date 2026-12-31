"""Card constructors: pure input→Card builders, no LLM or media fetch.

Each class holds the raw inputs and `build()` produces the Card that a future CardGenerator
turns into an Anki note via card-specific templates.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from agent.subjects.language.types import Card, ConjugationRule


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

    def build(self) -> Card:
        return Card(
            kind="sentence",
            front=self.sentence,
            back=self.translation,
            word=self.word,
            sentence=self.sentence,
            audio=self.audio,
            image=self.image,
            source=self.source,
            time=self.time,
            tags=list(self.tags),
        )


@dataclass(frozen=True)
class ClozeCard:
    sentence: str
    word: str
    audio: str = ""
    image: str = ""
    source: str = ""
    time: float = 0.0
    tags: Sequence[str] = ()

    def build(self) -> Card:
        front = (
            self.sentence.replace(self.word, f"{{{{c1::{self.word}}}}}", 1)
            if self.word and self.word in self.sentence
            else self.sentence
        )
        return Card(
            kind="cloze",
            front=front,
            back=self.word,
            word=self.word,
            sentence=self.sentence,
            audio=self.audio,
            image=self.image,
            source=self.source,
            time=self.time,
            tags=list(self.tags),
        )


@dataclass(frozen=True)
class PatternCard:
    rule: ConjugationRule
    audio: str = ""
    image: str = ""
    source: str = ""
    time: float = 0.0
    tags: Sequence[str] = ()

    def build(self) -> Card:
        back = "\n".join(f"{item.label}: {item.form}" for item in self.rule.forms)
        extra_tags = [tag for tag in (self.rule.language, self.rule.pattern_name) if tag]
        return Card(
            kind="pattern",
            front=self.rule.lemma,
            back=back,
            word=self.rule.lemma,
            audio=self.audio,
            image=self.image,
            source=self.source,
            time=self.time,
            tags=[*extra_tags, *self.tags],
        )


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
        return Card(
            kind="vocab",
            front=self.word,
            back=self.definition,
            word=self.word,
            sentence=self.sentence,
            audio=self.audio,
            image=self.image,
            source=self.source,
            time=self.time,
            tags=list(self.tags),
        )
