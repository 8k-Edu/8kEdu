import io
import json
import urllib.error
from email.message import Message
from typing import Any

import pytest

from agent import decisions
from agent.subjects.language.detect import detect_subject
from agent.video_meta import VideoMeta


def _no_client(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(decisions, "default_client", lambda: None)


def test_heuristic_detects_language_lesson(monkeypatch: pytest.MonkeyPatch) -> None:
    _no_client(monkeypatch)
    meta = VideoMeta(title="Learn French: past tense conjugation")
    result = detect_subject(meta)

    assert result.subject == "language_lesson"
    assert result.target_language == "fr"
    assert result.lesson_type == "grammar_dense"
    assert result.detection is not None
    dump = result.detection.model_dump()
    assert dump["source"] == "heuristic"
    assert dump["subject"] == "language_lesson"
    assert result.detection.confidence is not None
    assert result.detection.confidence < 0.7


def test_heuristic_does_not_call_french_math_a_language_video(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _no_client(monkeypatch)
    meta = VideoMeta(
        title="Les mathématiques : équations différentielles",
        language="fr",
        description="Cours de mathématiques sur les équations.",
    )
    result = detect_subject(meta)

    assert result.subject == "other"
    assert not result.subject.startswith("language_")
    assert result.target_language == "fr"


def test_heuristic_detects_native_immersion_content(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _no_client(monkeypatch)
    meta = VideoMeta(
        title="Ma journée à Paris",
        channel="Paris Vlog",
        language="fr",
        description="Salut à tous, aujourd'hui une journée dans ma vie.",
    )
    result = detect_subject(meta)

    assert result.subject == "language_immersion"
    assert result.target_language == "fr"
    assert result.detection is not None
    assert result.detection.model_dump()["source"] == "heuristic"


@pytest.mark.parametrize("title,language", [
    ("Cours de mathématiques en français", "fr"),
    ("Physics in French - cours de physique", "fr"),
    ("Linear algebra vocabulary in English", "en"),
    ("Vocabulaire de mathématiques en français", "fr"),
])
def test_academic_lectures_are_not_language_lessons(
    monkeypatch: pytest.MonkeyPatch, title: str, language: str,
) -> None:
    _no_client(monkeypatch)
    result = detect_subject(VideoMeta(title=title, language=language))

    assert result.subject == "other"
    assert not result.subject.startswith("language_")


@pytest.mark.parametrize("title", [
    "Learn French: past tense conjugation",
    "French for beginners - the present tense",
])
def test_genuine_lessons_stay_language_lesson(
    monkeypatch: pytest.MonkeyPatch, title: str,
) -> None:
    _no_client(monkeypatch)
    result = detect_subject(VideoMeta(title=title))

    assert result.subject == "language_lesson"
    assert result.target_language == "fr"


def test_native_content_survives_an_academic_word(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _no_client(monkeypatch)
    result = detect_subject(
        VideoMeta(title="Podcast français: la physique expliquée", language="fr"))

    assert result.subject == "language_immersion"
    assert result.target_language == "fr"


def test_french_math_lecture_with_music_credit_stays_other(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _no_client(monkeypatch)
    meta = VideoMeta(
        title="Tout comprendre en Mathématiques collège/lycée",
        channel="Maths Collège",
        description=(
            "Tout comprendre en mathématiques au collège et au lycée : équations, "
            "géométrie, théorèmes et méthodes expliqués simplement. "
            "Musique de fond libre de droits."
        ),
        language="fr",
    )
    result = detect_subject(meta)

    assert result.subject == "other"
    assert result.target_language == "fr"
    assert result.lesson_type == ""


def test_vlog_native_content_beats_lesson_words_from_description(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _no_client(monkeypatch)
    meta = VideoMeta(
        title="A cosy winter day in Provence | French Vlog with Subtitles",
        channel="Piece of French",
        description=(
            "A cosy winter day in Provence. Apprendre le français en immersion "
            "avec des sous-titres. Learn French with subtitles and improve your "
            "vocabulary."
        ),
        language="fr",
    )
    result = detect_subject(meta)

    assert result.subject == "language_immersion"
    assert result.target_language == "fr"
    assert result.lesson_type == ""


def test_description_only_vlog_signal_beats_weak_vocab_lesson(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _no_client(monkeypatch)
    meta = VideoMeta(
        title="Une semaine au Québec",
        description="Vlog de ma semaine. Vocabulaire québécois.",
        language="fr",
    )
    result = detect_subject(meta)

    assert result.subject == "language_immersion"
    assert result.target_language == "fr"
    assert result.lesson_type == ""


def test_description_only_vlog_signal_beats_weak_grammar_lesson(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _no_client(monkeypatch)
    meta = VideoMeta(
        title="Ma routine matinale",
        description="Vlog quotidien, un peu de vocabulaire et de grammaire.",
        language="fr",
    )
    result = detect_subject(meta)

    assert result.subject == "language_immersion"
    assert result.target_language == "fr"
    assert result.lesson_type == ""


def test_grammar_course_is_grammar_dense_despite_vocabulary_description(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _no_client(monkeypatch)
    meta = VideoMeta(
        title="Learn French Grammar in 2 Hours - ALL the Basics You Need",
        channel="Learn French with FrenchPod101.com",
        description=(
            "In this French lesson, you'll learn essential vocabulary, common words, "
            "phrases, expressions and greetings to speak French fast."
        ),
        language="en",
    )
    result = detect_subject(meta)

    assert result.subject == "language_lesson"
    assert result.target_language == "fr"
    assert result.lesson_type == "grammar_dense"


def test_decision_path_asks_typed_questions_and_writes_choice(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}

    class _Response:
        def __init__(self, payload: object) -> None:
            self._body = json.dumps(payload).encode()

        def read(self) -> bytes:
            return self._body

        def __enter__(self) -> "_Response":
            return self

        def __exit__(self, *_args: object) -> None:
            return None

    def fake_urlopen(request: Any, timeout: float) -> _Response:
        captured["body"] = json.loads(request.data.decode())
        captured["timeout"] = timeout
        return _Response({
            "answers": {
                "subject": {
                    "type": "choice", "choice": "language_lesson",
                    "probabilities": {
                        "language_lesson": 0.9,
                        "language_immersion": 0.05,
                        "other": 0.05,
                    },
                    "confidence": 0.9,
                },
                "target_language": {
                    "type": "choice", "choice": "fr",
                    "probabilities": {"fr": 0.95, "unknown": 0.05},
                    "confidence": 0.95,
                },
                "lesson_type": {
                    "type": "score", "score": 2.0,
                    "probabilities": {"0": 0.1, "1": 0.1, "2": 0.8},
                    "confidence": 0.8,
                },
            },
        })

    monkeypatch.setenv("OPENCODE_API_KEY", "test-key")
    monkeypatch.delenv("OPENCODE_API_KEY_SHARED", raising=False)
    monkeypatch.setattr(decisions.urllib.request, "urlopen", fake_urlopen)

    meta = VideoMeta(
        title="Une vidéo spéciale",
        language="fr",
        description="Une vidéo spéciale sur beaucoup de choses.",
    )
    result = detect_subject(meta)

    assert result.subject == "language_lesson"
    assert result.target_language == "fr"
    assert result.lesson_type == "vocab_dense"
    assert result.detection is not None
    assert result.detection.model_dump()["source"] == "decision"
    assert result.detection.confidence is not None
    assert result.detection.confidence >= 0.6

    questions = captured["body"]["questions"]
    assert set(questions) == {"subject", "target_language", "lesson_type"}
    assert questions["subject"]["type"] == "choice"
    assert set(questions["subject"]["criteria"]) == {
        "language_lesson", "language_immersion", "other",
    }
    assert questions["target_language"]["type"] == "choice"
    assert "fr" in questions["target_language"]["criteria"]
    assert "unknown" in questions["target_language"]["criteria"]
    assert questions["lesson_type"]["type"] == "score"
    assert questions["lesson_type"]["criteria"] == [
        "grammar_dense", "balanced", "vocab_dense",
    ]


def test_decision_failure_falls_back_to_heuristics(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def failing_urlopen(request: Any, timeout: float) -> object:
        raise urllib.error.HTTPError(
            "https://decision.test", 400, "bad", Message(), io.BytesIO(b"bad"))

    monkeypatch.setenv("OPENCODE_API_KEY", "test-key")
    monkeypatch.delenv("OPENCODE_API_KEY_SHARED", raising=False)
    monkeypatch.setattr(decisions.urllib.request, "urlopen", failing_urlopen)

    meta = VideoMeta(title="Learn French: past tense conjugation")
    result = detect_subject(meta)

    assert result.subject == "language_lesson"
    assert result.target_language == "fr"
    assert result.lesson_type == "grammar_dense"
    assert result.detection is not None
    assert result.detection.model_dump()["source"] == "heuristic"


def test_empty_and_malformed_meta_return_unchanged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _no_client(monkeypatch)
    empty = VideoMeta()
    result = detect_subject(empty)
    assert result is empty
    assert result.subject == ""
    assert result.detection is None

    malformed = VideoMeta.model_construct(
        title=123, description=None, language=[], tags="oops")
    result = detect_subject(malformed)
    assert result is malformed
    assert result.subject == ""
