"""Language-subject types: Card, CardGenerator and the language-specific data shapes."""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, Protocol

import genanki
from pydantic import BaseModel, ConfigDict, Field

from agent.video_meta import Frame, VideoMeta

if TYPE_CHECKING:
    from agent.analysis_pipeline import VideoContext


type CardKind = Literal["sentence", "cloze", "pattern", "vocab", "listening"]


class Card(BaseModel):
    model_config = ConfigDict(strict=True)

    kind: CardKind
    front: str
    back: str
    word: str = ""
    sentence: str = ""
    audio: str = ""
    image: str = ""
    source: str = ""
    time: float = 0.0
    tags: list[str] = Field(default_factory=list)


class CardGenerator(Protocol):
    def select(self, context: VideoContext, meta: VideoMeta) -> list[Card]: ...

    def to_note(self, card: Card) -> genanki.Note: ...


@dataclass(frozen=True)
class Form:
    label: str
    form: str


@dataclass(frozen=True)
class ConjugationRule:
    lemma: str
    language: str
    pattern_name: str
    forms: list[Form]


@dataclass(frozen=True)
class VocabBudget:
    total: int = 24
    per_kind_floor: int = 1


@dataclass(frozen=True)
class ClozeBox:
    frame: Frame
    x: float
    y: float
    w: float
    h: float
