"""Subject detection: classifies a video into subject/target_language/lesson_type."""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass

from agent import decisions
from agent.video_meta import Detection, VideoMeta

logger = logging.getLogger(__name__)

SUBJECT_LESSON = "language_lesson"
SUBJECT_IMMERSION = "language_immersion"
SUBJECT_OTHER = "other"

LESSON_TYPES = ("grammar_dense", "balanced", "vocab_dense")

_LANGUAGE_NAMES: dict[str, tuple[str, ...]] = {
    "en": ("english",),
    "fr": ("french", "français", "francais"),
    "es": ("spanish", "español", "espanol", "castellano"),
    "de": ("german", "deutsch"),
    "it": ("italian", "italiano"),
    "pt": ("portuguese", "português", "portugues"),
    "ru": ("russian", "русский"),
    "ja": ("japanese", "日本語"),
    "ko": ("korean", "한국어"),
    "zh": ("chinese", "mandarin", "中文", "普通话"),
    "ar": ("arabic", "العربية"),
    "nl": ("dutch", "nederlands"),
    "sv": ("swedish", "svenska"),
    "pl": ("polish", "polski"),
    "tr": ("turkish", "türkçe", "turkce"),
    "hi": ("hindi", "हिन्दी"),
}

LANGUAGES: dict[str, str] = {
    code: names[0].title() for code, names in _LANGUAGE_NAMES.items()
}

_LEARN_RE = re.compile(
    r"\b(?:learn|learning|study|studying|speak|speaking|practice|practising|"
    r"practicing|master|mastering|teach|teaching|how\s+to|introduction\s+to|"
    r"intro\s+to)\b"
)
_BEGINNER_RE = re.compile(r"\b(?:beginner|beginners|for\s+beginners|basics|intro)\b")
_UNAMBIGUOUS_LESSON_RE = re.compile(
    r"\bconjugat(?:e|es|ed|ing|ion|ions)\b|\bduolingo\b|\bphrasebook\b|"
    r"\bpronunciation\b|\blanguage\s+(?:lesson|lessons|course|class|tutorial)\b|"
    r"\b(?:learn|learning|study|studying|teach|teaching)\s+(?:a\s+|new\s+)?"
    r"(?:language|languages|foreign\s+language)\b|"
    r"\b(?:grammar|vocabulary|vocab)\s+(?:lesson|lessons|course|class|tutorial|"
    r"drill|drills|practice)\b|"
    r"\b(?:past|present|future|simple|perfect|imperfect|conditional|subjunctive)"
    r"\s+tense\b"
)
_STRONG_LESSON_RE = re.compile(
    r"\b(?:lessons?|courses?|classes?|tutorials?|grammar|grammaire|gramática|"
    r"grammatica|grammatik|conjugation|conjugations|conjugaison|conjugación|"
    r"konjugation|pronunciation|prononciation|pronunciación|leçon|lección)\b"
)
_WEAK_LESSON_RE = re.compile(
    r"\b(?:vocabulary|vocab|vocabulaire|vocabulario|phrases?|verbs?|tenses?|"
    r"words?|slang|expressions?|cours|curso|aprender|aprende)\b"
)
_GRAMMAR_RE = re.compile(
    r"grammar|grammaire|gramática|grammatica|grammatik|conjugat|conjugaison|"
    r"conjugaci|konjugation|\btenses?\b|\bverbs?\b|verbos|verbes|pronoun|subjunctive|"
    r"agreement|declension|déclinaison|syntax|particle|aspect"
)
_STRONG_GRAMMAR_RE = re.compile(
    r"\b(?:grammar|grammaire|gramática|grammatica|grammatik|conjugat\w*|"
    r"conjugaison|conjugaci\w*|konjugation|tenses?|verbs?|verbos|verbes|"
    r"moods?|subjunctive)\b"
)
_VOCAB_RE = re.compile(
    r"vocab|vocabulary|vocabulaire|vocabulario|word\s*list|words|lexique|léxico|"
    r"phrases?|expressions?|slang|flashcards?|most\s+(?:common|used)|"
    r"greetings|numbers|colors|colours|animals|food|shopping|travel"
)
_ACADEMIC_RE = re.compile(
    r"\bmath\w*\b|\balgebra\b|\balgèbre\b|\bcalculus\b|\bgeometry\b|\bgéométrie\b|"
    r"\bphysics\b|\bphysique\b|\bchemistry\b|\bchimie\b|\bbiology\b|\bbiologie\b|"
    r"\bequations?\b|\béquations?\b|\btheorems?\b|\bthéorèmes?\b|\bintegrals?\b|"
    r"\bintégrales?\b|\bderivatives?\b|\bdérivées?\b|\bmatri(?:x|ces)\b|"
    r"\bquantum\b|\balgorithms?\b|\balgorithmes?\b|\bprogramming\b|"
    r"\bprogrammation\b|\bsoftware\b|\blecture\b|\buniversity\b|\buniversité\b|"
    r"\béquation\b|\bmathématiques?\b"
)
_NATIVE_CONTENT_RE = re.compile(
    r"\b(?:vlogs?|vloggers?|news|noticias|actualités|notícias|journal|podcasts?|"
    r"documentary|documentaire|documental|interview|entrevista|entretien|reportage|"
    r"story|stories|historia|história|cuento|conto|novel|reading|prose|native|"
    r"conversation|conversación|dialogue|daily\s+life|day\s+in\s+my\s+life|"
    r"journée\s+dans\s+ma\s+vie|street|travel|voyage|viaje|viagem|recipe|recette|"
    r"receta|receita|cooking|cuisine|film|movie|series|episode|épisode|episodio|"
    r"radio|music|musique|música)\b"
)

_ALIAS_PATTERNS: dict[str, re.Pattern[str]] = {}
for _code, _aliases in _LANGUAGE_NAMES.items():
    for _alias in _aliases:
        _pattern = (
            re.compile(rf"(?<!\w){re.escape(_alias)}(?!\w)")
            if _alias.isascii()
            else re.compile(re.escape(_alias))
        )
        _ALIAS_PATTERNS[_alias] = _pattern


@dataclass(frozen=True)
class _Classification:
    subject: str
    target_language: str
    lesson_type: str
    confidence: float


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _string_list(value: object) -> list[str]:
    if not isinstance(value, (list, tuple)):
        return []
    return [item.strip() for item in value if isinstance(item, str) and item.strip()]


def _language_code(raw: object) -> str:
    text = _text(raw).lower()
    if not text:
        return ""
    if text in _LANGUAGE_NAMES:
        return text
    for code, aliases in _LANGUAGE_NAMES.items():
        if text in aliases:
            return code
    base = text.split("-", 1)[0].split("_", 1)[0]
    return base if base in _LANGUAGE_NAMES else ""


def _languages_in_text(text: str) -> list[str]:
    lowered = text.lower()
    found: list[str] = []
    for code, aliases in _LANGUAGE_NAMES.items():
        if any(_ALIAS_PATTERNS[alias].search(lowered) for alias in aliases):
            found.append(code)
    return found


def _combined_text(meta: VideoMeta) -> str:
    parts = [
        _text(meta.title),
        _text(meta.channel),
        _text(meta.description),
        *_string_list(meta.tags),
        *_string_list(meta.categories),
    ]
    return "\n".join(part for part in parts if part)


def _headline_text(meta: VideoMeta) -> str:
    return "\n".join(part for part in (_text(meta.title), _text(meta.channel)) if part)


def _has_content(meta: VideoMeta) -> bool:
    return bool(
        _text(meta.title)
        or _text(meta.channel)
        or _text(meta.description)
        or _string_list(meta.tags)
        or _string_list(meta.categories)
        or _text(meta.language)
    )


def _target_language(meta: VideoMeta, text: str) -> str:
    in_title = _languages_in_text(_text(meta.title))
    if in_title:
        return in_title[0]
    field_code = _language_code(meta.language)
    if field_code:
        return field_code
    in_text = _languages_in_text(text)
    return in_text[0] if in_text else ""


def _lesson_signals(text: str, target: str) -> tuple[int, bool]:
    lowered = text.lower()
    has_language = bool(_languages_in_text(lowered))
    language_context = has_language or bool(target)
    standalone = bool(_UNAMBIGUOUS_LESSON_RE.search(lowered))
    learn = has_language and bool(_LEARN_RE.search(lowered))
    strong = has_language and not standalone and bool(_STRONG_LESSON_RE.search(lowered))
    beginner = has_language and not standalone and bool(_BEGINNER_RE.search(lowered))
    weak = (
        language_context
        and not (standalone or learn or strong or beginner)
        and bool(_WEAK_LESSON_RE.search(lowered))
    )
    unambiguous = standalone or learn or strong or beginner
    score = sum((standalone, learn, strong, beginner, weak))
    return score, unambiguous


def _lesson_type(text: str) -> str:
    lowered = text.lower()
    if _STRONG_GRAMMAR_RE.search(lowered):
        return "grammar_dense"
    grammar = len(_GRAMMAR_RE.findall(lowered))
    vocab = len(_VOCAB_RE.findall(lowered))
    if grammar > vocab:
        return "grammar_dense"
    if vocab > grammar:
        return "vocab_dense"
    return "balanced"


def _heuristic(meta: VideoMeta) -> _Classification | None:
    if not _has_content(meta):
        return None
    text = _combined_text(meta)
    lowered = text.lower()
    headline = _headline_text(meta)
    target = _target_language(meta, text)
    field_code = _language_code(meta.language)
    non_english = bool(
        (field_code and field_code != "en") or (target and target != "en")
    )
    native_content = non_english and bool(_NATIVE_CONTENT_RE.search(headline.lower()))
    headline_unambiguous = _lesson_signals(headline, target)[1]

    score, unambiguous = _lesson_signals(text, target)
    academic = bool(_ACADEMIC_RE.search(lowered))
    if native_content and not headline_unambiguous:
        return _Classification(
            subject=SUBJECT_IMMERSION,
            target_language=target,
            lesson_type="",
            confidence=0.45,
        )
    if unambiguous:
        return _Classification(
            subject=SUBJECT_LESSON,
            target_language=target,
            lesson_type=_lesson_type(text),
            confidence=0.5,
        )
    if academic:
        return _Classification(
            subject=SUBJECT_OTHER,
            target_language=target,
            lesson_type="",
            confidence=0.35,
        )
    if non_english and _NATIVE_CONTENT_RE.search(lowered):
        return _Classification(
            subject=SUBJECT_IMMERSION,
            target_language=target,
            lesson_type="",
            confidence=0.45,
        )

    immersion = 0
    if field_code and field_code != "en":
        immersion += 2
    if target and target != "en":
        immersion += 1
    if _text(meta.description) and (field_code or (target and target != "en")):
        immersion += 1
    if _NATIVE_CONTENT_RE.search(lowered):
        immersion += 2

    if score > 0:
        return _Classification(
            subject=SUBJECT_LESSON,
            target_language=target,
            lesson_type=_lesson_type(text),
            confidence=0.5,
        )
    if immersion > 0:
        return _Classification(
            subject=SUBJECT_IMMERSION,
            target_language=target,
            lesson_type="",
            confidence=0.45,
        )
    return _Classification(
        subject=SUBJECT_OTHER,
        target_language=target,
        lesson_type="",
        confidence=0.35,
    )


def _state_text(meta: VideoMeta) -> str:
    lines = [
        "Classify this video for a language-learning pipeline. Metadata:",
        f"Title: {_text(meta.title)}",
        f"Channel: {_text(meta.channel)}",
        f"Language field: {_text(meta.language)}",
        f"Tags: {', '.join(_string_list(meta.tags))}",
        f"Categories: {', '.join(_string_list(meta.categories))}",
        f"Description: {_text(meta.description)[:900]}",
    ]
    return "\n".join(lines)


def _target_candidates(meta: VideoMeta, text: str, target: str) -> list[str]:
    candidates: list[str] = []
    for code in [target, *_languages_in_text(text)]:
        if code in LANGUAGES and code not in candidates:
            candidates.append(code)
    if not candidates:
        candidates.extend(LANGUAGES)
    return candidates


def _questions(
    candidates: list[str],
) -> dict[str, decisions.Question]:
    target_criteria: dict[str, str] = {
        code: LANGUAGES[code] for code in candidates
    }
    target_criteria["unknown"] = "not a known target language or not applicable"
    return {
        "subject": decisions.choice(
            "What kind of video is this?",
            {
                SUBJECT_LESSON: (
                    "explicitly teaches a language (grammar, conjugation, vocabulary lesson)"
                ),
                SUBJECT_IMMERSION: (
                    "native content in the target language (vlog, news, prose) a learner "
                    "would mine sentences from"
                ),
                SUBJECT_OTHER: (
                    "not a language-learning video, including academic lectures spoken in "
                    "another language"
                ),
            },
        ),
        "target_language": decisions.choice(
            "Which language is being taught or used natively in this video?",
            target_criteria,
        ),
        "lesson_type": decisions.score(
            "For a language lesson, how vocabulary-dense versus grammar-dense is it?",
            list(LESSON_TYPES),
        ),
    }


def _from_decision(
    heuristic: _Classification, answers: decisions.DecisionAnswers,
) -> _Classification | None:
    subject = answers.choice("subject")
    if subject not in (SUBJECT_LESSON, SUBJECT_IMMERSION, SUBJECT_OTHER):
        return None
    chosen_language = answers.choice("target_language")
    target = chosen_language if chosen_language in LANGUAGES else heuristic.target_language
    lesson_type = ""
    if subject == SUBJECT_LESSON:
        fraction = answers.fraction("lesson_type")
        if fraction < 0.3:
            lesson_type = "grammar_dense"
        elif fraction > 0.7:
            lesson_type = "vocab_dense"
        else:
            lesson_type = "balanced"
    probability = answers.probability("subject", subject)
    confidence = round(min(1.0, max(probability, 0.6)), 4) if probability > 0 else 0.8
    return _Classification(
        subject=subject,
        target_language=target,
        lesson_type=lesson_type,
        confidence=confidence,
    )


def _apply(meta: VideoMeta, result: _Classification, source: str) -> VideoMeta:
    meta.subject = result.subject
    meta.target_language = result.target_language
    meta.lesson_type = result.lesson_type
    meta.detection = Detection(
        subject=result.subject,
        target_language=result.target_language,
        lesson_type=result.lesson_type,
        confidence=result.confidence,
        source=source,
    )
    return meta


def detect_subject(
    meta: VideoMeta,
    *,
    client: decisions.DecisionClient | None = None,
    heuristic_only: bool = False,
) -> VideoMeta:
    if not isinstance(meta, VideoMeta):
        return VideoMeta()
    try:
        heuristic = _heuristic(meta)
    except Exception as error:
        logger.debug("language subject heuristic failed: %s", error, exc_info=True)
        return meta
    if heuristic is None:
        return meta
    if heuristic_only:
        return _apply(meta, heuristic, "heuristic")
    decision_client = client if client is not None else decisions.default_client()
    if decision_client is None or not decision_client.available:
        return _apply(meta, heuristic, "heuristic")
    try:
        text = _combined_text(meta)
        questions = _questions(_target_candidates(meta, text, heuristic.target_language))
        answers = decision_client.ask(_state_text(meta), questions)
        decided = _from_decision(heuristic, answers)
        if decided is None:
            return _apply(meta, heuristic, "heuristic")
        return _apply(meta, decided, "decision")
    except Exception as error:
        logger.debug("language subject decision fallback: %s", error, exc_info=True)
        return _apply(meta, heuristic, "heuristic")
