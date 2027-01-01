import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import pytest
from pydantic import ValidationError

from agent import decisions
from agent.widget_proposals import (
    CRITERIA,
    GATE_THRESHOLD,
    PATTERN_CATALOG,
    CriterionSpec,
    GateCriterion,
    PatternSpec,
    ProposalGate,
    ProposalLoop,
    ProposalWriteError,
    ProposalWriter,
    TeachingPattern,
    Verdict,
    WidgetProposal,
)

CHAPTER = "The growth rate doubles the value every ten years."
VISUAL_BRIEF = "A curve labelled growth against time, with a rate readout."


def _proposal_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "teaching_idea": "See the growth rate as a multiplier",
        "message": "Doubling the rate doubles the growth over the same window",
        "pattern": TeachingPattern.PARAMETER_SWEEP.value,
        "interaction": "Drag the rate and watch the curve steepen",
        "learner_action": "Move the rate from 1 to 5",
        "what_changes": "The curve steepens and the value at ten years grows",
        "why_valuable": "The learner feels the rate as a cause rather than reading a formula",
    }
    payload.update(overrides)
    return payload


def _proposal() -> WidgetProposal:
    return WidgetProposal.model_validate(_proposal_payload())


class _FakeTextBackend:
    def __init__(self, responses: Sequence[str]) -> None:
        self.responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def complete_json(
        self,
        prompt: str,
        system: str | None = None,
        *,
        schema: dict[str, Any] | None = None,
        max_tokens: int | None = None,
        temperature: float = 0.1,
    ) -> str:
        self.calls.append({"prompt": prompt, "system": system, "schema": schema,
                           "max_tokens": max_tokens, "temperature": temperature})
        return self.responses.pop(0)


@dataclass(frozen=True)
class _Reply:
    verdict: str
    accept: float
    scores: Mapping[GateCriterion, float] = field(default_factory=dict)


class _FakeDecisionClient:
    def __init__(self, replies: Sequence[_Reply]) -> None:
        self.replies = list(replies)
        self.asked: list[dict[str, decisions.Question]] = []
        self.states: list[str | Sequence[Mapping[str, Any]]] = []

    def ask(
        self,
        state: str | Sequence[Mapping[str, Any]],
        questions: Mapping[str, decisions.Question],
        *,
        assets: Mapping[str, Any] | None = None,
    ) -> decisions.DecisionAnswers:
        self.states.append(state)
        self.asked.append(dict(questions))
        reply = self.replies.pop(0)
        answers: dict[str, decisions.DecisionAnswer] = {}
        for name, question in questions.items():
            body = question.body
            if isinstance(body, decisions.ChoiceQuestion):
                answers[name] = decisions.DecisionAnswer(
                    kind="choice",
                    raw=decisions.ChoiceAnswer(
                        type="choice",
                        choice=reply.verdict,
                        probabilities={
                            label: (reply.accept if label == reply.verdict
                                    else 1.0 - reply.accept)
                            for label in body.criteria
                        },
                        confidence=reply.accept,
                    ),
                )
            elif isinstance(body, decisions.NoulQuestion):
                score = reply.scores.get(GateCriterion(name), 0.9)
                answers[name] = decisions.DecisionAnswer(
                    kind="noul",
                    raw=decisions.NoulAnswer(type="noul", noul=score, confidence=score),
                )
            else:
                raise AssertionError(f"unexpected question {name!r} of type {body.type!r}")
        return decisions.DecisionAnswers(questions, answers)


def _state_text(state: str | Sequence[Mapping[str, Any]]) -> str:
    if isinstance(state, str):
        return state
    return "\n".join(str(block.get("text", "")) for block in state)


def test_pattern_catalog_is_complete_and_reaches_the_writer_prompt() -> None:
    assert set(PATTERN_CATALOG) == set(TeachingPattern)
    for spec in PATTERN_CATALOG.values():
        assert isinstance(spec, PatternSpec)
        assert spec.summary.strip() and spec.when_to_use.strip()
        assert spec.why_it_teaches.strip()

    writer = ProposalWriter(_FakeTextBackend(["{}"]))
    system = writer.system()
    for pattern in TeachingPattern:
        assert pattern.value in system
        assert PATTERN_CATALOG[pattern].when_to_use in system


def test_writer_returns_validated_proposal_from_fenced_json() -> None:
    backend = _FakeTextBackend(["```json\n" + json.dumps(_proposal_payload()) + "\n```"])
    proposal = ProposalWriter(backend).write(
        chapter=CHAPTER, visual_brief=VISUAL_BRIEF,
        existing=["Softmax temperature dial", "Matrix product rows"])

    assert proposal.pattern is TeachingPattern.PARAMETER_SWEEP
    assert proposal.message == "Doubling the rate doubles the growth over the same window"
    assert proposal.teaching_idea == "See the growth rate as a multiplier"

    call = backend.calls[0]
    assert call["schema"] is not None
    assert set(call["schema"]["properties"]) == set(WidgetProposal.model_fields)
    assert CHAPTER in call["prompt"]
    assert VISUAL_BRIEF in call["prompt"]
    assert "Softmax temperature dial" in call["prompt"]
    assert "rejected" not in call["prompt"]
    assert call["system"] is not None and CHAPTER not in call["system"]


def test_writer_rejects_payloads_that_are_not_valid_proposals() -> None:
    writer = ProposalWriter(_FakeTextBackend(["no json here"]))
    with pytest.raises(ProposalWriteError, match="did not return a JSON object"):
        writer.write(chapter=CHAPTER, visual_brief=VISUAL_BRIEF)

    missing_field = _proposal_payload()
    missing_field.pop("message")
    with pytest.raises(ProposalWriteError, match="invalid widget proposal"):
        ProposalWriter(_FakeTextBackend([json.dumps(missing_field)])).write(
            chapter=CHAPTER, visual_brief=VISUAL_BRIEF)

    unknown_pattern = _proposal_payload(pattern="magic_trick")
    with pytest.raises(ProposalWriteError, match="invalid widget proposal"):
        ProposalWriter(_FakeTextBackend([json.dumps(unknown_pattern)])).write(
            chapter=CHAPTER, visual_brief=VISUAL_BRIEF)


@pytest.mark.parametrize(
    ("field_name", "value"),
    [
        ("teaching_idea", "   "),
        ("message", ""),
        ("interaction", "x" * 401),
        ("why_valuable", "y" * 601),
    ],
)
def test_widget_proposal_rejects_blank_and_overlong_fields(
    field_name: str, value: str,
) -> None:
    with pytest.raises(ValidationError):
        WidgetProposal.model_validate(_proposal_payload(**{field_name: value}))


def test_gate_accepts_a_strong_proposal_with_typed_criteria() -> None:
    client = _FakeDecisionClient([_Reply(verdict=Verdict.ACCEPT.value, accept=0.9)])
    gate = ProposalGate(client)
    proposal = _proposal()

    decision = gate.evaluate(proposal, chapter=CHAPTER, visual_brief=VISUAL_BRIEF)

    assert decision.accepted
    assert decision.verdict is Verdict.ACCEPT
    assert decision.accept_probability == pytest.approx(0.9)
    assert decision.failed == ()
    assert set(decision.scores) == set(GateCriterion)
    assert decision.scores[GateCriterion.CLARITY] == pytest.approx(0.9)
    assert decision.revision(proposal) is None

    asked = client.asked[0]
    kinds = {name: question.body.type for name, question in asked.items()}
    assert kinds == {**{criterion.value: "noul" for criterion in GateCriterion},
                     "verdict": "choice"}
    assert _state_text(client.states[0]).count(CHAPTER) == 1
    assert proposal.message in _state_text(client.states[0])


def test_gate_questions_are_built_from_the_criterion_catalog() -> None:
    gate = ProposalGate(_FakeDecisionClient([]))
    asked = gate.questions()

    for criterion, spec in CRITERIA.items():
        assert isinstance(spec, CriterionSpec)
        question = asked[criterion.value]
        assert question["instructions"] == spec.question
        assert question["criteria"] == {"true": spec.true_case, "false": spec.false_case}


@pytest.mark.parametrize(
    ("reply", "expected_failed"),
    [
        (_Reply(verdict=Verdict.REJECT.value, accept=0.2), ()),
        (_Reply(verdict=Verdict.ACCEPT.value, accept=0.4), ()),
        (_Reply(verdict=Verdict.ACCEPT.value, accept=0.9,
                scores={GateCriterion.CLARITY: 0.2}), (GateCriterion.CLARITY,)),
    ],
)
def test_gate_rejects_and_reports_failed_criteria(
    reply: _Reply, expected_failed: tuple[GateCriterion, ...],
) -> None:
    gate = ProposalGate(_FakeDecisionClient([reply]))
    proposal = _proposal()

    decision = gate.evaluate(proposal, chapter=CHAPTER, visual_brief=VISUAL_BRIEF)

    assert not decision.accepted
    assert decision.verdict is Verdict.REJECT
    assert decision.failed == expected_failed
    revision = decision.revision(proposal)
    assert revision is not None
    assert revision.proposal is proposal
    assert revision.instructions.strip()
    if expected_failed:
        assert CRITERIA[expected_failed[0]].question in revision.instructions


def test_gate_threshold_is_the_only_acceptance_boundary() -> None:
    proposal = _proposal()
    boundary = ProposalGate(
        _FakeDecisionClient([_Reply(verdict=Verdict.ACCEPT.value, accept=GATE_THRESHOLD)]))
    below = ProposalGate(
        _FakeDecisionClient([_Reply(verdict=Verdict.ACCEPT.value,
                                    accept=GATE_THRESHOLD - 0.01)]))

    assert boundary.evaluate(proposal, chapter=CHAPTER, visual_brief=VISUAL_BRIEF).accepted
    assert not below.evaluate(proposal, chapter=CHAPTER, visual_brief=VISUAL_BRIEF).accepted

    with pytest.raises(ValueError, match="threshold"):
        ProposalGate(_FakeDecisionClient([]), threshold=1.5)


def test_loop_revises_a_rejected_proposal_with_the_failed_criterion() -> None:
    revised = _proposal_payload(
        teaching_idea="See the rate as a multiplier",
        message="Doubling the rate doubles the ten-year value",
    )
    backend = _FakeTextBackend([json.dumps(_proposal_payload()), json.dumps(revised)])
    client = _FakeDecisionClient([
        _Reply(verdict=Verdict.ACCEPT.value, accept=0.9,
               scores={GateCriterion.CLARITY: 0.2}),
        _Reply(verdict=Verdict.ACCEPT.value, accept=0.9),
    ])
    loop = ProposalLoop(ProposalWriter(backend), ProposalGate(client))

    outcome = loop.propose(chapter=CHAPTER, visual_brief=VISUAL_BRIEF)

    assert outcome.accepted
    assert outcome.proposal is not None
    assert outcome.proposal.message == revised["message"]
    assert len(outcome.history) == 2
    assert not outcome.history[0].decision.accepted
    assert outcome.history[1].decision.accepted
    assert len(backend.calls) == 2
    assert len(client.asked) == 2

    revision_prompt = backend.calls[1]["prompt"]
    assert "rejected" in revision_prompt
    assert outcome.history[0].proposal.message in revision_prompt
    assert CRITERIA[GateCriterion.CLARITY].question in revision_prompt


def test_loop_returns_no_proposal_when_attempts_are_exhausted() -> None:
    backend = _FakeTextBackend([json.dumps(_proposal_payload()) for _ in range(2)])
    client = _FakeDecisionClient([
        _Reply(verdict=Verdict.REJECT.value, accept=0.1),
        _Reply(verdict=Verdict.ACCEPT.value, accept=0.9,
               scores={GateCriterion.PURPOSE: 0.1}),
    ])
    loop = ProposalLoop(ProposalWriter(backend), ProposalGate(client), max_attempts=2)

    outcome = loop.propose(chapter=CHAPTER, visual_brief=VISUAL_BRIEF)

    assert not outcome.accepted
    assert outcome.proposal is None
    assert len(outcome.history) == 2
    assert all(not attempt.decision.accepted for attempt in outcome.history)
    assert len(backend.calls) == 2
    assert backend.responses == []

    with pytest.raises(ValueError, match="max_attempts"):
        ProposalLoop(ProposalWriter(backend), ProposalGate(client), max_attempts=0)
