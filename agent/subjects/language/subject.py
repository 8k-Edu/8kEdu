"""Language subjects: explicit lessons and native-language immersion."""
from __future__ import annotations

from agent.subjects.language import prompts


class LanguageLessonSubject:
    name = "language_lesson"

    def system_prompt(self, base: str) -> str:
        return prompts.card_system_prompt(base)


class LanguageImmersionSubject:
    name = "language_immersion"

    def system_prompt(self, base: str) -> str:
        return prompts.immersion_card_system_prompt(base)


LanguageLesson = LanguageLessonSubject()
LanguageImmersion = LanguageImmersionSubject()
