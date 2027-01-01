"""Typed widget proposals: teaching patterns, authoring, and decision gating.

A proposal states the teaching idea before any spec is authored. The writer asks a text
backend for one `WidgetProposal`, the gate asks the decision model whether it is worth
building, and the loop revises a rejected proposal with the failed criteria instead of
authoring several candidates and picking one.
"""
from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from enum import StrEnum
from types import MappingProxyType
from typing import Annotated, Any, Protocol

import analyze
from agent import decisions
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
)

__all__ = [
    "CRITERIA",
    "CRITERION_SPECS",
    "DEFAULT_MAX_ATTEMPTS",
    "GATE_THRESHOLD",
    "PATTERN_CATALOG",
    "PATTERN_SPECS",
    "CriterionSpec",
    "DecisionAsker",
    "GateCriterion",
    "PatternSpec",
    "ProposalAttempt",
    "ProposalDecision",
    "ProposalGate",
    "ProposalLoop",
    "ProposalOutcome",
    "ProposalWriteError",
    "ProposalWriter",
    "Revision",
    "TeachingPattern",
    "TextBackend",
    "Verdict",
    "WidgetProposal",
    "pattern_catalog_prompt",
]

MAX_CHAPTER_CHARS = 6000
MAX_VISUAL_BRIEF_CHARS = 2000
MAX_EXISTING_SUMMARIES = 8
MAX_EXISTING_SUMMARY_CHARS = 240
GATE_THRESHOLD = 0.5
DEFAULT_MAX_ATTEMPTS = 3


class TeachingPattern(StrEnum):
    """How the widget makes the idea visible; the writer picks exactly one."""

    PREDICT_THEN_REVEAL = "predict_then_reveal"
    COUNTEREXAMPLE_BOUNDARY = "counterexample_boundary"
    INVARIANT_PRESERVATION = "invariant_preservation"
    PARAMETER_SWEEP = "parameter_sweep"
    TRANSFORM_AND_OBSERVE = "transform_and_observe"
    BUILD_UP = "build_up"
    COMPARE_CASES = "compare_cases"


class PatternSpec(BaseModel):
    """When a pattern fits and why it teaches; the writer prompt is built from these."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    pattern: TeachingPattern
    summary: str
    when_to_use: str
    why_it_teaches: str

    def prompt_line(self) -> str:
        return (
            f"- {self.pattern.value}: {self.summary} "
            f"Use it when {self.when_to_use} "
            f"It teaches because {self.why_it_teaches}"
        )


PATTERN_SPECS: tuple[PatternSpec, ...] = (
    PatternSpec(
        pattern=TeachingPattern.PREDICT_THEN_REVEAL,
        summary="the learner commits to a prediction, then the widget shows the real outcome.",
        when_to_use="the chapter states a result a learner would plausibly guess wrong.",
        why_it_teaches="the gap between the guess and the outcome makes the learner notice the "
        "mechanism instead of reading past it.",
    ),
    PatternSpec(
        pattern=TeachingPattern.COUNTEREXAMPLE_BOUNDARY,
        summary="the learner hunts for inputs that break a stated rule or definition.",
        when_to_use="a rule, definition, or theorem has conditions learners tend to ignore.",
        why_it_teaches="searching for the failure case forces the learner to use the condition "
        "rather than memorize the statement.",
    ),
    PatternSpec(
        pattern=TeachingPattern.INVARIANT_PRESERVATION,
        summary="the learner manipulates a quantity and checks what stays fixed.",
        when_to_use="the chapter claims something is preserved: a sum, rank, probability mass, "
        "or derivative.",
        why_it_teaches="watching the invariant survive manipulation separates the invariant from "
        "the representation that carries it.",
    ),
    PatternSpec(
        pattern=TeachingPattern.PARAMETER_SWEEP,
        summary="the learner moves one parameter across its range and watches the consequence.",
        when_to_use="a single quantity drives the behavior: a rate, temperature, slope, or "
        "threshold.",
        why_it_teaches="the learner builds a causal feel for the parameter instead of a snapshot "
        "of one formula.",
    ),
    PatternSpec(
        pattern=TeachingPattern.TRANSFORM_AND_OBSERVE,
        summary="the learner applies one operation to an object and inspects the result.",
        when_to_use="the chapter's core move is an operation: a matrix product, derivative, "
        "rotation, or normalization.",
        why_it_teaches="running the operation on an object the learner chose makes the mechanism "
        "concrete and traceable.",
    ),
    PatternSpec(
        pattern=TeachingPattern.BUILD_UP,
        summary="the learner assembles the result from parts and sees it come together.",
        when_to_use="the idea is a composition or construction with several contributing pieces.",
        why_it_teaches="assembling it exposes which piece contributes what, which a finished "
        "result hides.",
    ),
    PatternSpec(
        pattern=TeachingPattern.COMPARE_CASES,
        summary="the learner puts two configurations side by side and contrasts them.",
        when_to_use="the chapter contrasts cases, such as linear versus nonlinear or with and "
        "without regularization.",
        why_it_teaches="the contrast isolates the feature responsible for the difference.",
    ),
)

PATTERN_CATALOG: Mapping[TeachingPattern, PatternSpec] = MappingProxyType(
    {spec.pattern: spec for spec in PATTERN_SPECS})


def pattern_catalog_prompt() -> str:
    return "\n".join(spec.prompt_line() for spec in PATTERN_SPECS)


class WidgetProposal(BaseModel):
    """One teaching idea, stated well enough to author a widget from it."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    teaching_idea: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=400)
    ] = Field(description="The incisive idea or purpose this widget serves.")
    message: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)
    ] = Field(description="The insight the learner should take away, in one or two sentences.")
    pattern: TeachingPattern = Field(
        description="Exactly one teaching pattern from the catalog.")
    interaction: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=400)
    ] = Field(description="What the widget is and how it behaves.")
    learner_action: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)
    ] = Field(description="What the learner does with the widget.")
    what_changes: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=400)
    ] = Field(description="What visibly changes as the learner acts.")
    why_valuable: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=600)
    ] = Field(description="Why interacting teaches this idea better than reading the chapter.")

    def summary(self) -> str:
        return f"{self.pattern.value}: {self.teaching_idea} ({self.message})"

    def prompt_payload(self) -> str:
        return json.dumps(self.model_dump(mode="json"), ensure_ascii=False)


class GateCriterion(StrEnum):
    """Reviewer criteria; every criterion must clear the gate threshold."""

    PURPOSE = "purpose"
    CLARITY = "clarity"
    MOMENT_FIT = "moment_fit"
    INTERACTION_FIT = "interaction_fit"


class CriterionSpec(BaseModel):
    """The question asked to the decision model, reused verbatim as revision feedback."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    criterion: GateCriterion
    question: str
    true_case: str
    false_case: str


CRITERION_SPECS: tuple[CriterionSpec, ...] = (
    CriterionSpec(
        criterion=GateCriterion.PURPOSE,
        question="Does the proposal name a concrete teaching purpose: an idea it restates, "
        "reinforces, or elucidates?",
        true_case="a concrete idea or misconception the widget targets",
        false_case="a vague, decorative, or generic interaction with no teaching target",
    ),
    CriterionSpec(
        criterion=GateCriterion.CLARITY,
        question="Is the message, the insight the learner should take away, stated clearly and "
        "specifically?",
        true_case="a specific, checkable insight in one or two sentences",
        false_case="a slogan, restated title, or vague claim",
    ),
    CriterionSpec(
        criterion=GateCriterion.MOMENT_FIT,
        question="Does the proposal stay faithful to the chapter transcript and the grounded "
        "visual brief?",
        true_case="uses only grounded material, or plainly defined additions",
        false_case="invents numbers, visuals, or terms the lecture never states",
    ),
    CriterionSpec(
        criterion=GateCriterion.INTERACTION_FIT,
        question="Does the learner action cause the change that reveals the message?",
        true_case="acting on the widget makes the insight visible",
        false_case="the control is cosmetic or unrelated to the idea",
    ),
)

CRITERIA: Mapping[GateCriterion, CriterionSpec] = MappingProxyType(
    {spec.criterion: spec for spec in CRITERION_SPECS})


def _check_catalogs() -> None:
    missing_patterns = set(TeachingPattern) - set(PATTERN_CATALOG)
    missing_criteria = set(GateCriterion) - set(CRITERIA)
    if missing_patterns or missing_criteria:
        raise RuntimeError(
            f"incomplete catalogs: patterns={sorted(missing_patterns)} "
            f"criteria={sorted(missing_criteria)}")


_check_catalogs()


class Verdict(StrEnum):
    ACCEPT = "accept"
    REJECT = "reject"


_VERDICT_QUESTION = "verdict"
_VERDICT_INSTRUCTIONS = "Overall: should this proposal be authored into a widget now?"
_VERDICT_LABELS: Mapping[Verdict, str] = MappingProxyType({
    Verdict.ACCEPT: "clear, valuable, and fits this chapter; author it now",
    Verdict.REJECT: "needs a different idea or a sharper message; revise before authoring",
})


def _clip(text: str, limit: int) -> str:
    stripped = text.strip()
    return stripped if len(stripped) <= limit else stripped[:limit].rstrip() + "…"


class Revision(BaseModel):
    """A rejected proposal plus the criteria it failed; drives the next write."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    proposal: WidgetProposal
    failed: tuple[GateCriterion, ...]

    @property
    def instructions(self) -> str:
        if not self.failed:
            return ("The reviewer was not convinced overall. Sharpen the teaching purpose and "
                    "message, or choose a pattern that fits this chapter better.")
        return "\n".join(f"- {CRITERIA[criterion].question}" for criterion in self.failed)


class ProposalDecision(BaseModel):
    """The gate's typed verdict, per-criterion scores, and failed criteria."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    verdict: Verdict
    accept_probability: float = Field(ge=0.0, le=1.0)
    scores: Mapping[GateCriterion, float]
    failed: tuple[GateCriterion, ...]

    @property
    def accepted(self) -> bool:
        return self.verdict is Verdict.ACCEPT

    def revision(self, proposal: WidgetProposal) -> Revision | None:
        return None if self.accepted else Revision(proposal=proposal, failed=self.failed)


class ProposalAttempt(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    proposal: WidgetProposal
    decision: ProposalDecision


class ProposalOutcome(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    proposal: WidgetProposal | None
    history: tuple[ProposalAttempt, ...]

    @property
    def accepted(self) -> bool:
        return self.proposal is not None


class TextBackend(Protocol):
    def complete_json(
        self,
        prompt: str,
        system: str | None = None,
        *,
        schema: dict[str, Any] | None = None,
        max_tokens: int | None = None,
        temperature: float = 0.1,
    ) -> str: ...


class DecisionAsker(Protocol):
    def ask(
        self,
        state: str | Sequence[Mapping[str, Any]],
        questions: Mapping[str, decisions.Question],
        *,
        assets: Mapping[str, Any] | None = None,
    ) -> decisions.DecisionAnswers: ...


class ProposalWriteError(RuntimeError):
    """The backend returned something that is not a valid widget proposal."""


PROPOSAL_SYSTEM = (
    "You propose one interactive widget for a single lecture chapter. You get the chapter "
    "transcript, a grounded visual brief, the widgets that already exist in the lecture, and "
    "the teaching pattern catalog. Choose exactly one pattern from the catalog and state one "
    "incisive idea the widget makes visible. The widget may restate, reinforce, or elucidate "
    "an idea the chapter already states; it does not need to be novel. Stay faithful to the "
    "transcript and brief: invent no numbers, visuals, or terms. Every field is required; the "
    "JSON schema descriptions define each field. Return JSON only."
)


class ProposalWriter:
    """Writes one validated `WidgetProposal`; payload failures raise `ProposalWriteError`."""

    def __init__(
        self,
        backend: TextBackend,
        *,
        max_tokens: int = 1400,
        temperature: float = 0.2,
    ) -> None:
        self.backend = backend
        self.max_tokens = max_tokens
        self.temperature = temperature

    def schema(self) -> dict[str, Any]:
        return WidgetProposal.model_json_schema()

    def system(self) -> str:
        return PROPOSAL_SYSTEM + "\n\nTeaching pattern catalog:\n" + pattern_catalog_prompt()

    def prompt(
        self,
        *,
        chapter: str,
        visual_brief: str,
        existing: Sequence[str] = (),
        revision: Revision | None = None,
    ) -> str:
        parts = [
            "Chapter transcript:\n" + _clip(chapter, MAX_CHAPTER_CHARS),
            "Grounded visual brief:\n" + _clip(visual_brief, MAX_VISUAL_BRIEF_CHARS),
        ]
        summaries = [_clip(item, MAX_EXISTING_SUMMARY_CHARS)
                     for item in existing[:MAX_EXISTING_SUMMARIES]]
        if summaries:
            parts.append(
                "Widgets that already exist in this lecture:\n"
                + "\n".join(f"- {summary}" for summary in summaries))
        if revision is not None:
            parts.append(
                "Your previous proposal was rejected by the reviewer.\n"
                "Previous proposal:\n" + revision.proposal.prompt_payload()
                + "\nFix these criteria:\n" + revision.instructions)
        parts.append("Return one widget proposal as JSON.")
        return "\n\n".join(parts)

    def parse(self, raw: str) -> WidgetProposal:
        payload = analyze.extract_json(raw)
        if payload is None:
            raise ProposalWriteError("proposal backend did not return a JSON object")
        try:
            return WidgetProposal.model_validate(payload)
        except ValidationError as error:
            raise ProposalWriteError(f"invalid widget proposal: {error}") from error

    def write(
        self,
        *,
        chapter: str,
        visual_brief: str,
        existing: Sequence[str] = (),
        revision: Revision | None = None,
    ) -> WidgetProposal:
        raw = self.backend.complete_json(
            self.prompt(chapter=chapter, visual_brief=visual_brief, existing=existing,
                        revision=revision),
            self.system(),
            schema=self.schema(),
            max_tokens=self.max_tokens,
            temperature=self.temperature,
        )
        return self.parse(raw)


class ProposalGate:
    """Asks the decision model whether a proposal is worth authoring."""

    def __init__(self, client: DecisionAsker, *, threshold: float = GATE_THRESHOLD) -> None:
        if not 0.0 <= threshold <= 1.0:
            raise ValueError("gate threshold must be between 0 and 1")
        self.client = client
        self.threshold = threshold

    def questions(self) -> dict[str, decisions.Question]:
        asked: dict[str, decisions.Question] = {
            spec.criterion.value: decisions.noul(
                spec.question, spec.true_case, spec.false_case)
            for spec in CRITERION_SPECS
        }
        asked[_VERDICT_QUESTION] = decisions.choice(
            _VERDICT_INSTRUCTIONS,
            {verdict.value: label for verdict, label in _VERDICT_LABELS.items()})
        return asked

    def state(
        self,
        proposal: WidgetProposal,
        *,
        chapter: str,
        visual_brief: str,
    ) -> list[dict[str, Any]]:
        text = "\n\n".join([
            "Review one widget proposal for this lecture chapter before authoring.",
            "Chapter transcript:\n" + _clip(chapter, MAX_CHAPTER_CHARS),
            "Grounded visual brief:\n" + _clip(visual_brief, MAX_VISUAL_BRIEF_CHARS),
            "Proposal:\n" + proposal.prompt_payload(),
        ])
        return [{"type": "text", "text": text}]

    def evaluate(
        self,
        proposal: WidgetProposal,
        *,
        chapter: str,
        visual_brief: str,
    ) -> ProposalDecision:
        answers = self.client.ask(
            self.state(proposal, chapter=chapter, visual_brief=visual_brief),
            self.questions())
        return self.decide(answers)

    def decide(self, answers: decisions.DecisionAnswers) -> ProposalDecision:
        scores = {criterion: answers.noul(criterion.value) for criterion in GateCriterion}
        failed = tuple(criterion for criterion in GateCriterion
                       if scores[criterion] < self.threshold)
        accept_probability = answers.probability(_VERDICT_QUESTION, Verdict.ACCEPT.value)
        accepted = (
            answers.choice(_VERDICT_QUESTION) == Verdict.ACCEPT.value
            and accept_probability >= self.threshold
            and not failed
        )
        return ProposalDecision(
            verdict=Verdict.ACCEPT if accepted else Verdict.REJECT,
            accept_probability=accept_probability,
            scores=scores,
            failed=failed,
        )


class ProposalLoop:
    """Write, gate, and revise a rejected proposal up to `max_attempts` times."""

    def __init__(
        self,
        writer: ProposalWriter,
        gate: ProposalGate,
        *,
        max_attempts: int = DEFAULT_MAX_ATTEMPTS,
    ) -> None:
        if max_attempts < 1:
            raise ValueError("max_attempts must be at least 1")
        self.writer = writer
        self.gate = gate
        self.max_attempts = max_attempts

    def propose(
        self,
        *,
        chapter: str,
        visual_brief: str,
        existing: Sequence[str] = (),
    ) -> ProposalOutcome:
        history: list[ProposalAttempt] = []
        revision: Revision | None = None
        for _ in range(self.max_attempts):
            proposal = self.writer.write(
                chapter=chapter, visual_brief=visual_brief, existing=existing,
                revision=revision)
            decision = self.gate.evaluate(
                proposal, chapter=chapter, visual_brief=visual_brief)
            history.append(ProposalAttempt(proposal=proposal, decision=decision))
            if decision.accepted:
                return ProposalOutcome(proposal=proposal, history=tuple(history))
            revision = decision.revision(proposal)
        return ProposalOutcome(proposal=None, history=tuple(history))
