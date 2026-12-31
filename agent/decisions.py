"""Typed decision calls to OpenCode Go's System One endpoint (gemini-decision-2)."""
from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Annotated, Any, Literal, TypeVar, cast

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    TypeAdapter,
    ValidationError,
    model_validator,
)

import analyze

DEFAULT_DECISION_MODEL = "gemini-decision-2"
DEFAULT_DECISION_BASE_URL = "https://opencode.ai/inference/go/systemone/v1/systemone"
DEFAULT_DECISION_TIMEOUT_S = 60.0
_SESSION_HEADER = "x-opencode-session"
_ATTEMPTS = 3
_RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})


class DecisionUnavailable(RuntimeError):
    """The decision endpoint is not configured or did not return usable answers."""


class _Strict(BaseModel):
    """Request-side contract: an unknown field is a bug, never passthrough."""

    model_config = ConfigDict(extra="forbid")


class NoulCriteria(_Strict):
    true: str
    false: str


class NoulQuestion(_Strict):
    type: Literal["noul"] = "noul"
    instructions: str
    criteria: NoulCriteria


class ScoreQuestion(_Strict):
    type: Literal["score"] = "score"
    instructions: str
    criteria: list[str] = Field(min_length=1)

    @property
    def span(self) -> int:
        """Highest level index: the denominator that turns a level into a fraction."""
        return max(1, len(self.criteria) - 1)


class ChoiceQuestion(_Strict):
    type: Literal["choice"] = "choice"
    instructions: str
    criteria: dict[str, str] = Field(min_length=1)


type QuestionBody = NoulQuestion | ScoreQuestion | ChoiceQuestion
type TypedQuestion = Annotated[QuestionBody, Field(discriminator="type")]

_QUESTIONS: TypeAdapter[dict[str, TypedQuestion]] = TypeAdapter(dict[str, TypedQuestion])


class Question(dict[str, Any]):
    """A question's wire body; `body` is the validated contract behind the mapping."""

    body: QuestionBody

    def __init__(self, body: QuestionBody) -> None:
        super().__init__(body.model_dump(mode="json"))
        self.body = body


def noul(instructions: str, true_description: str, false_description: str) -> Question:
    return Question(NoulQuestion(
        instructions=instructions,
        criteria=NoulCriteria(true=true_description, false=false_description)))


def score(instructions: str, criteria: Sequence[str]) -> Question:
    return Question(ScoreQuestion(instructions=instructions, criteria=list(criteria)))


def choice(instructions: str, criteria: Mapping[str, str]) -> Question:
    return Question(ChoiceQuestion(instructions=instructions, criteria=dict(criteria)))


class TextBlock(_Strict):
    type: Literal["text"] = "text"
    text: str


class ImageUrl(_Strict):
    url: str


class ImageBlock(_Strict):
    type: Literal["image_url"] = "image_url"
    image_url: ImageUrl


type StateBlock = TextBlock | ImageBlock

_STATE: TypeAdapter[str | list[StateBlock]] = TypeAdapter(str | list[StateBlock])


def image_block(frame: Path | str, max_px: int | None = 768) -> dict[str, Any]:
    return analyze.image_block(Path(frame), max_px)


class SystemOneRequest(_Strict):
    model: str
    state: str | list[StateBlock]
    questions: dict[str, TypedQuestion]
    assets: dict[str, Any] | None = None


class DecisionUsage(BaseModel):
    model_config = ConfigDict(extra="allow")

    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None
    cost: float | None = None


type Probability = Annotated[float, Field(ge=0.0, le=1.0)]


class _Answer(BaseModel):
    model_config = ConfigDict(extra="allow")

    confidence: Probability | None = None


class NoulAnswer(_Answer):
    type: Literal["noul"]
    noul: Probability


class ChoiceAnswer(_Answer):
    type: Literal["choice"]
    choice: str
    probabilities: dict[str, Probability] = Field(default_factory=dict)


class ScoreAnswer(_Answer):
    type: Literal["score"]
    score: float | None = None
    probabilities: dict[int, Probability] = Field(default_factory=dict)


type AnswerPayload = Annotated[
    NoulAnswer | ChoiceAnswer | ScoreAnswer, Field(discriminator="type")]

_ANSWER: TypeAdapter[AnswerPayload] = TypeAdapter(AnswerPayload)


def _level_index(label: str) -> int | None:
    try:
        return int(label)
    except ValueError:
        return None


class DecisionAnswer(BaseModel):
    """One validated answer, with the accessors the staged pipeline reads."""

    model_config = ConfigDict(frozen=True)

    kind: str
    raw: AnswerPayload

    @model_validator(mode="before")
    @classmethod
    def _align_kind(cls, data: Any) -> Any:
        if not isinstance(data, Mapping):
            raise ValueError("decision answer must be an object")
        payload = _ANSWER.validate_python(data.get("raw"))
        declared = data.get("kind")
        if declared != payload.type:
            raise ValueError(
                f"answer kind {declared!r} does not match payload type {payload.type!r}")
        return {"kind": payload.type, "raw": payload}

    @property
    def noul(self) -> float:
        raw = self.raw
        return raw.noul if isinstance(raw, NoulAnswer) else 0.0

    @property
    def confidence(self) -> float:
        value = self.raw.confidence
        return value if value is not None else 0.0

    def probability(self, label: str) -> float:
        raw = self.raw
        if isinstance(raw, ChoiceAnswer):
            if label in raw.probabilities:
                return raw.probabilities[label]
            return (raw.confidence or 0.0) if raw.choice == label else 0.0
        if isinstance(raw, ScoreAnswer):
            level = _level_index(label)
            return raw.probabilities.get(level, 0.0) if level is not None else 0.0
        return 0.0

    def choice(self) -> str:
        raw = self.raw
        return raw.choice if isinstance(raw, ChoiceAnswer) else ""

    def expected_level(self) -> float:
        raw = self.raw
        if not isinstance(raw, ScoreAnswer):
            return 0.0
        weighted = 0.0
        measured = 0.0
        for level, probability in raw.probabilities.items():
            weighted += level * probability
            measured += probability
        if measured > 0:
            return weighted / measured
        return raw.score if raw.score is not None else 0.0


class DecisionAnswers:
    """One request's answers, validated against the questions that asked for them.

    The container is the only way to read an answer, so a missing, extra, or
    wrong-kind answer fails here instead of silently defaulting downstream.
    """

    def __init__(self, questions: Mapping[str, Question],
                 answers: Mapping[str, DecisionAnswer]) -> None:
        missing = sorted(set(questions) - set(answers))
        extra = sorted(set(answers) - set(questions))
        if missing or extra:
            raise DecisionUnavailable(
                "decision answers do not match the request: "
                f"missing={missing or 'none'} extra={extra or 'none'}")
        for name, answer in answers.items():
            asked = questions[name].body.type
            if answer.kind != asked:
                raise DecisionUnavailable(
                    f"answer {name!r} is {answer.kind!r} but the question asks for "
                    f"{asked!r}")
        self._questions = dict(questions)
        self._answers = dict(answers)

    def __len__(self) -> int:
        return len(self._answers)

    def __contains__(self, name: object) -> bool:
        return name in self._answers

    def names(self) -> tuple[str, ...]:
        return tuple(self._answers)

    def noul(self, name: str) -> float:
        return self._typed(name, "noul").noul

    def level(self, name: str) -> float:
        return self._typed(name, "score").expected_level()

    def fraction(self, name: str) -> float:
        """The score level as 0..1 of its own question scale."""
        level = self.level(name)
        body = self._questions[name].body
        if not isinstance(body, ScoreQuestion):
            raise TypeError(f"question {name!r} is not a score question")
        return level / body.span

    def choice(self, name: str) -> str:
        return self._typed(name, "choice").choice()

    def probability(self, name: str, label: str) -> float:
        return self._answer(name).probability(label)

    def _answer(self, name: str) -> DecisionAnswer:
        try:
            return self._answers[name]
        except KeyError:
            raise KeyError(f"no decision answer for {name!r}") from None

    def _typed(self, name: str, kind: str) -> DecisionAnswer:
        answer = self._answer(name)
        if answer.kind != kind:
            raise TypeError(f"question {name!r} is {answer.kind!r}, not {kind!r}")
        return answer


class DecisionResponse(BaseModel):
    answers: dict[str, AnswerPayload]
    usage: DecisionUsage | None = None


_T = TypeVar("_T")


def _validated(adapter: TypeAdapter[_T], value: object, what: str) -> _T:
    try:
        return adapter.validate_python(value)
    except ValidationError as error:
        raise DecisionUnavailable(f"invalid decision {what}: {error}") from error


def _decision_key() -> str:
    return (os.environ.get("OPENCODE_API_KEY", "").strip()
            or os.environ.get("OPENCODE_API_KEY_SHARED", "").strip())


class DecisionClient:
    """Small client for the OpenAI-Go System One decision endpoint."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str | None = None,
        base_url: str | None = None,
        timeout: float | None = None,
        session: str | None = None,
    ) -> None:
        self.api_key = api_key if api_key is not None else _decision_key()
        self.model = model or (os.environ.get("KEDU_DECISION_MODEL", "").strip()
                               or DEFAULT_DECISION_MODEL)
        self.base_url = (base_url
                         or os.environ.get("KEDU_DECISION_BASE_URL", "").strip()
                         or DEFAULT_DECISION_BASE_URL)
        self.timeout = float(timeout if timeout is not None
                             else os.environ.get("KEDU_DECISION_TIMEOUT_S",
                                                 str(DEFAULT_DECISION_TIMEOUT_S)))
        self.session = session or os.environ.get("OPENCODE_SESSION_ID", "8kedu-analysis")
        self._lock = threading.Lock()
        self.calls = 0
        self.usage: list[dict[str, Any]] = []

    @property
    def available(self) -> bool:
        return bool(self.api_key)

    def ask(
        self,
        state: str | Sequence[Mapping[str, Any]],
        questions: Mapping[str, Question],
        *,
        assets: Mapping[str, Any] | None = None,
    ) -> DecisionAnswers:
        if not self.api_key:
            raise DecisionUnavailable(
                "decision model needs OPENCODE_API_KEY_SHARED or OPENCODE_API_KEY")
        if not questions:
            raise DecisionUnavailable("decision request has no questions")
        typed = {name: Question(body) for name, body in
                 _validated(_QUESTIONS, dict(questions), "questions").items()}
        body = SystemOneRequest(
            model=self.model,
            state=_validated(_STATE, state, "state"),
            questions={name: question.body for name, question in typed.items()},
            assets=dict(assets) if assets is not None else None,
        )
        payload = json.dumps(body.model_dump(mode="json", exclude_none=True),
                             ensure_ascii=False, default=str).encode()
        return self._parse(self._post(payload), typed)

    def _post(self, payload: bytes) -> str:
        request = urllib.request.Request(
            self.base_url,
            data=payload,
            method="POST",
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
                "User-Agent": "8kEdu-analysis/1.0",
                _SESSION_HEADER: self.session,
            },
        )
        attempt = 0
        while True:
            try:
                with self._lock:
                    self.calls += 1
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    return cast(bytes, response.read()).decode()
            except urllib.error.HTTPError as error:
                detail = error.read().decode(errors="replace")[:300]
                if error.code not in _RETRYABLE_STATUS or attempt >= _ATTEMPTS - 1:
                    raise DecisionUnavailable(f"HTTP {error.code}: {detail}") from error
            except (urllib.error.URLError, TimeoutError, OSError) as error:
                if attempt >= _ATTEMPTS - 1:
                    raise DecisionUnavailable(f"decision request failed: {error}") from error
            time.sleep(0.5 * 2 ** attempt)
            attempt += 1

    def _parse(self, raw: str, questions: Mapping[str, Question]) -> DecisionAnswers:
        try:
            response = DecisionResponse.model_validate_json(raw)
        except ValidationError as error:
            raise DecisionUnavailable(
                f"decision response failed validation: {error}") from error
        if not response.answers:
            raise DecisionUnavailable("decision response has no answers")
        if response.usage is not None:
            with self._lock:
                self.usage.append(response.usage.model_dump(exclude_none=True))
        answers = {name: DecisionAnswer(kind=answer.type, raw=answer)
                   for name, answer in response.answers.items()}
        return DecisionAnswers(questions, answers)


def default_client() -> DecisionClient | None:
    client = DecisionClient()
    return client if client.available else None
