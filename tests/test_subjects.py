import subprocess
import sys
from typing import override

import pytest
from pydantic import ValidationError

from agent import subjects
from agent.subjects import (
    General,
    LanguageImmersion,
    LanguageLesson,
    SUBJECTS,
    resolve,
)
from agent.subjects.general import GeneralSubject
from agent.subjects.language.cards import (
    ClozeCard,
    PatternCard,
    SentenceMiningCard,
    VocabularyCard,
)
from agent.subjects.language.types import Card, ConjugationRule, Form
from agent.video_meta import VideoMeta


def test_package_surface_and_default_resolution() -> None:
    assert resolve(VideoMeta()) is General
    assert resolve(VideoMeta(subject="   ")) is General
    assert resolve(VideoMeta(subject="language_lesson")) is LanguageLesson
    assert resolve(VideoMeta(subject="language_immersion")) is LanguageImmersion
    assert SUBJECTS == {
        "general": General,
        "language_lesson": LanguageLesson,
        "language_immersion": LanguageImmersion,
    }


def test_unregistered_subject_slots_in_through_registry(monkeypatch: pytest.MonkeyPatch) -> None:
    class LanguageSubject(GeneralSubject):
        name = "language_lesson"

        @override
        def system_prompt(self, base: str) -> str:
            return base + "\nLANGUAGE"

    probe = LanguageSubject()
    monkeypatch.setitem(SUBJECTS, probe.name, probe)
    assert resolve(VideoMeta(subject="language_lesson")) is probe


def test_general_system_prompt_is_identity() -> None:
    base = "base system prompt"
    assert General.system_prompt(base) == base


def test_card_round_trips_and_rejects_invalid_shapes() -> None:
    card = Card(
        kind="sentence",
        front="Hola mundo",
        back="Hello world",
        word="mundo",
        time=12.5,
        tags=["spanish"],
    )
    assert Card.model_validate(card.model_dump()) == card
    with pytest.raises(ValidationError):
        Card.model_validate({"kind": "essay", "front": "x", "back": "y"})
    with pytest.raises(ValidationError):
        Card.model_validate({"kind": "vocab", "back": "y"})


def test_sentence_mining_card_builds() -> None:
    card = SentenceMiningCard(
        sentence="El gato duerme.", translation="The cat sleeps.", word="gato",
        audio="clip.mp3", source="abc", time=4.0, tags=("animals",),
    ).build()
    assert card.kind == "sentence"
    assert card.front == "El {{c1::gato}} duerme."
    assert card.back == "gato\nThe cat sleeps.\nEl gato duerme."
    assert card.word == "gato"
    assert card.sentence == "El gato duerme."
    assert card.audio == "clip.mp3"
    assert card.time == 4.0
    assert card.tags == ["animals"]


def test_cloze_card_blanks_the_word() -> None:
    card = ClozeCard(sentence="El gato duerme.", word="gato").build()
    assert card.kind == "cloze"
    assert card.front == "El {{c1::gato}} duerme."
    assert card.back == "gato"
    assert card.sentence == "El gato duerme."
    assert card.word == "gato"


def test_pattern_card_expands_conjugation_rule() -> None:
    rule = ConjugationRule(
        lemma="hablar", language="Spanish", pattern_name="presente",
        forms=[Form("yo", "hablo"), Form("tú", "hablas")],
    )
    card = PatternCard(rule).build()
    assert card.kind == "pattern"
    assert card.front == "Conjugate hablar (presente)"
    assert card.back == "yo: hablo\ntú: hablas"
    assert card.word == "hablar"
    assert "Spanish" in card.tags and "presente" in card.tags


def test_vocabulary_card_builds() -> None:
    card = VocabularyCard(
        word="gato", definition="cat", sentence="El gato duerme.", image="f.jpg",
    ).build()
    assert card.kind == "vocab"
    assert card.front == "gato"
    assert card.back == "cat\nEl gato duerme."
    assert card.word == "gato"
    assert card.image == "f.jpg"


def test_language_package_imports_without_cycles() -> None:
    subprocess.run(
        [sys.executable, "-c",
         "import agent.subjects, agent.subjects.language, agent.subjects.language.detect, "
         "agent.subjects.language.prompts, agent.subjects.language.media, "
         "agent.subjects.language.select"],
        check=True,
    )
    assert subjects.resolve(VideoMeta()) is General
