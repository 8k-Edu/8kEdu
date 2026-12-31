"""Language-learning subject: cards, detection, prompts, media and selection scaffolds."""
from __future__ import annotations

from agent.subjects.language.cards import (
    ClozeCard,
    PatternCard,
    SentenceMiningCard,
    VocabularyCard,
)
from agent.subjects.language.subject import (
    LanguageImmersion,
    LanguageImmersionSubject,
    LanguageLesson,
    LanguageLessonSubject,
)
from agent.subjects.language.types import (
    Card,
    CardGenerator,
    ClozeBox,
    ConjugationRule,
    Form,
    VocabBudget,
)

__all__ = [
    "Card",
    "CardGenerator",
    "ClozeBox",
    "ClozeCard",
    "ConjugationRule",
    "Form",
    "LanguageImmersion",
    "LanguageImmersionSubject",
    "LanguageLesson",
    "LanguageLessonSubject",
    "PatternCard",
    "SentenceMiningCard",
    "VocabBudget",
    "VocabularyCard",
]
