import pytest

from agent.subjects.language.cards import (
    ClozeCard,
    PatternCard,
    SentenceMiningCard,
    VocabularyCard,
)
from agent.subjects.language.select import allocate, word_salience
from agent.subjects.language.types import (
    Card,
    CardKind,
    ConjugationRule,
    Form,
    VocabBudget,
)
from agent.video_meta import Cue, Frame


def test_sentence_mining_card_from_cue_blanks_word_and_keeps_fields() -> None:
    cue: Cue = {"start": 4.0, "end": 6.0, "text": "El gato duerme."}
    frame: Frame = {"time": 4.0, "file": "f_000004.jpg"}
    card = SentenceMiningCard.from_cue(
        cue,
        "gato",
        "The cat sleeps.",
        frame=frame,
        audio="clip_004.mp3",
        source="abcdefghijk",
        tags=("animals",),
    ).build()
    assert card.kind == "sentence"
    assert card.front == "El {{c1::gato}} duerme."
    assert card.back == "gato\nThe cat sleeps.\nEl gato duerme."
    assert card.word == "gato"
    assert card.sentence == "El gato duerme."
    assert card.audio == "clip_004.mp3"
    assert card.image == "f_000004.jpg"
    assert card.source == "abcdefghijk"
    assert card.time == 4.0
    assert card.tags == ["animals"]
    assert Card.model_validate(card.model_dump()) == card


def test_cloze_card_blanks_word_and_rejects_absent_word() -> None:
    card = ClozeCard(
        sentence="El gato duerme.", word="gato", source="abcdefghijk", time=3.5,
    ).build()
    assert card.kind == "cloze"
    assert card.front == "El {{c1::gato}} duerme."
    assert card.back == "gato"
    assert card.sentence == "El gato duerme."
    assert card.word == "gato"
    assert Card.model_validate(card.model_dump()) == card

    with pytest.raises(ValueError):
        ClozeCard(sentence="El gato duerme.", word="perro").build()


def test_pattern_card_expands_forms_and_rejects_empty_forms() -> None:
    rule = ConjugationRule(
        lemma="hablar",
        language="Spanish",
        pattern_name="presente",
        forms=[Form("yo", "hablo"), Form("tú", "hablas")],
    )
    card = PatternCard(rule, image="f.jpg", time=8.0, tags=("grammar",)).build()
    assert card.kind == "pattern"
    assert card.front == "Conjugate hablar (presente)"
    assert card.back == "yo: hablo\ntú: hablas"
    assert card.word == "hablar"
    assert card.image == "f.jpg"
    assert card.time == 8.0
    assert card.tags == ["Spanish", "presente", "grammar"]
    assert Card.model_validate(card.model_dump()) == card

    empty = ConjugationRule(
        lemma="hablar", language="Spanish", pattern_name="presente", forms=[],
    )
    with pytest.raises(ValueError):
        PatternCard(empty).build()


def test_vocabulary_card_joins_gloss_and_example() -> None:
    card = VocabularyCard(
        word="gato", definition="cat", sentence="El gato duerme.", image="f.jpg",
    ).build()
    assert card.kind == "vocab"
    assert card.front == "gato"
    assert card.back == "cat\nEl gato duerme."
    assert card.word == "gato"
    assert card.sentence == "El gato duerme."
    assert card.image == "f.jpg"
    assert Card.model_validate(card.model_dump()) == card

    sentence_only = VocabularyCard(
        word="", definition="cat", sentence="El gato duerme.",
    ).build()
    assert sentence_only.front == "El gato duerme."
    assert sentence_only.back == "cat\nEl gato duerme."


def test_word_salience_ranks_frequent_above_rare_and_stays_unit_scaled() -> None:
    cues: list[Cue] = [
        {"start": 0.0, "end": 2.0, "text": "El gato come. El gato duerme. El gato salta."},
        {"start": 2.0, "end": 4.0, "text": "Un perro corre."},
    ]
    frequent = word_salience(cues, "gato")
    rare = word_salience(cues, "perro")
    stopword = word_salience(cues, "el")
    assert 0.0 <= rare < frequent <= 1.0
    assert 0.0 <= stopword < frequent <= 1.0
    assert word_salience(cues, "gato") == frequent
    assert word_salience(cues, "ausente") == 0.0


def _card(kind: CardKind, word: str) -> Card:
    return Card(
        kind=kind,
        front=word,
        back=word,
        word=word,
        sentence=f"{word} {word}",
    )


def test_allocate_respects_total_and_per_kind_floor() -> None:
    cues: list[Cue] = [{"start": 0.0, "end": 5.0, "text": "gato gato gato perro perro casa"}]
    cards = [
        _card("vocab", "perro"),
        _card("sentence", "gato"),
        _card("cloze", "casa"),
        _card("vocab", "gato"),
    ]

    floored = allocate(cards, VocabBudget(total=3, per_kind_floor=1), cues=cues)
    assert len(floored) == 3
    assert {card.kind for card in floored} == {"vocab", "sentence", "cloze"}
    vocab = [card for card in floored if card.kind == "vocab"]
    assert [card.word for card in vocab] == ["gato"]

    capped = allocate(cards, VocabBudget(total=2, per_kind_floor=0), cues=cues)
    assert len(capped) == 2
    assert [card.word for card in capped] == ["gato", "gato"]

    infeasible = allocate(cards, VocabBudget(total=2, per_kind_floor=1), cues=cues)
    assert len(infeasible) <= 2
    assert allocate(cards, VocabBudget(total=0), cues=cues) == []
