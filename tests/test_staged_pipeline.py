import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from agent import analysis_pipeline, decisions, staged_pipeline

VID = "vidSTAGE123"

STAGED_ENV = (
    "KEDU_STAGED_PLANNER_MODEL",
    "KEDU_STAGED_VISION_MODEL",
    "KEDU_STAGED_DESIGNER_MODEL",
    "KEDU_STAGED_AUTHOR_MODEL",
    "KEDU_STAGED_AUTHOR_FALLBACKS",
    "KEDU_STAGED_REASONING_EFFORT",
    "KEDU_STAGED_MAX_PX",
    "KEDU_STAGED_CANDIDATE_MOMENTS",
    "KEDU_STAGED_MAX_MOMENTS",
    "KEDU_STAGED_FRAMES_PER_MOMENT",
    "KEDU_STAGED_PROPOSAL_ATTEMPTS",
    "KEDU_STAGED_VERIFICATION_REPAIRS",
    "KEDU_STAGED_DEADLINE_S",
)

VERIFIER_SYSTEM_MARK = "You verify an interactive learning widget"


class FakeDecision:
    available = True
    model = "gemini-decision-2"
    usage: list[dict[str, Any]] = []

    def __init__(
        self, overrides: list[dict[str, dict[str, Any]]] | None = None,
        log: list[str] | None = None,
    ) -> None:
        self.overrides = list(overrides or [])
        self.calls: list[dict[str, Any]] = []
        self.log = log

    def ask(
        self, state: str | Sequence[Mapping[str, Any]],
        questions: Mapping[str, decisions.Question], **kwargs: Any,
    ):
        self.calls.append({"state": state, "questions": dict(questions)})
        if self.log is not None:
            self.log.append("decision")
        overrides = self.overrides.pop(0) if self.overrides else {}
        answers: dict[str, decisions.DecisionAnswer] = {}
        for name, question in questions.items():
            if name in overrides:
                raw = overrides[name]
            elif question["type"] == "noul":
                raw = {"type": "noul", "noul": 0.85}
            elif question["type"] == "score":
                last = len(question["criteria"]) - 1
                raw = {"type": "score", "probabilities": {
                    str(i): (1.0 if i == last else 0.0) for i in range(last + 1)}}
            else:
                key = next(iter(question["criteria"]))
                raw = {"type": "choice", "choice": key, "probabilities": {key: 0.9}}
            answers[name] = decisions.DecisionAnswer(
                kind=str(raw.get("type") or question["type"]), raw=raw)
        return decisions.DecisionAnswers(questions, answers)


class PlannerBackend:
    def __init__(self, plan: dict[str, Any], log: list[str] | None = None) -> None:
        self.plan = plan
        self.prompts: list[str] = []
        self.log = log

    def complete_json(self, prompt: str, system: str | None = None, **kwargs: Any) -> str:
        self.prompts.append(prompt)
        if self.log is not None:
            self.log.append("plan")
        return json.dumps(self.plan)


class VisionBackend:
    def __init__(self, briefs: list[dict[str, Any]], log: list[str] | None = None) -> None:
        self.briefs = list(briefs)
        self.calls: list[list[str]] = []
        self.prompts: list[str] = []
        self.log = log

    def ask_images_json(self, frames: Sequence[Path], prompt: str, system: str | None = None,
                        max_px: int | None = None, **kwargs: Any) -> str:
        self.calls.append([Path(frame).name for frame in frames])
        self.prompts.append(prompt)
        if self.log is not None:
            self.log.append("vision")
        return json.dumps(self.briefs.pop(0))


class ProposalBackend:
    def __init__(self, proposals: list[dict[str, Any]], log: list[str] | None = None) -> None:
        self.proposals = list(proposals)
        self.prompts: list[str] = []
        self.log = log

    def complete_json(self, prompt: str, system: str | None = None, **kwargs: Any) -> str:
        self.prompts.append(prompt)
        if self.log is not None:
            self.log.append("proposal")
        return json.dumps(self.proposals.pop(0))


class AuthorBackend:
    """Serves author/repair specs and, for the verifier, queued audit payloads."""

    def __init__(self, specs: list[dict[str, Any]], audits: list[dict[str, Any]] | None = None,
                 log: list[str] | None = None) -> None:
        self.specs = list(specs)
        self.audits = list(audits or [])
        self.prompts: list[str] = []
        self.log = log

    def complete_json(self, prompt: str, system: str | None = None, **kwargs: Any) -> str:
        self.prompts.append(prompt)
        if system is not None and VERIFIER_SYSTEM_MARK in system:
            if self.log is not None:
                self.log.append("verify")
            return json.dumps(self.audits.pop(0) if self.audits else {"issues": []})
        if self.log is not None:
            self.log.append("author")
        return json.dumps(self.specs.pop(0))


def _context(tmp_path: Path) -> analysis_pipeline.VideoContext:
    video = tmp_path / VID
    (video / "frames").mkdir(parents=True)
    cues = [
        {"start": 0.0, "end": 5.0, "text": "Welcome to rates."},
        {"start": 10.0, "end": 20.0, "text": "The rate doubles the growth."},
        {"start": 25.0, "end": 35.0, "text": "Growth depends on the rate."},
        {"start": 60.0, "end": 75.0, "text": "The matrix product combines rows and columns."},
        {"start": 90.0, "end": 110.0, "text": "Softmax turns logits into probabilities."},
    ]
    (video / "transcript.json").write_text(json.dumps(cues))
    (video / "metadata.json").write_text(json.dumps({"duration": 300.0}))
    frames = []
    for time_value in [15.0, 45.0, 80.0, 120.0]:
        name = f"f_{int(time_value):06d}.jpg"
        (video / "frames" / name).write_bytes(b"\xff\xd8\xff\xd9")
        frames.append({"time": time_value, "file": name})
    (video / "frames.json").write_text(json.dumps(frames))
    return analysis_pipeline.load_video_context(VID, tmp_path)


def _spec(title: str = "Growth rate", cells: str = "print(rate * 2)") -> dict[str, Any]:
    return {
        "has_concept": True,
        "widget": "notebook",
        "title": title,
        "explanation": "The rate doubles the growth.",
        "params": {
            "cells": [cells],
            "cell_titles": ["Show growth"],
            "sliders": [{"name": "rate", "min": 1.0, "max": 5.0, "value": 2.0}],
        },
    }


def _plan_payload() -> dict[str, Any]:
    return {"moments": [
        {"start": 20.0, "end": 40.0, "title": "growth",
         "key_idea": "The rate doubles growth.", "importance": 3, "teaching_time": 34.0,
         "key_terms": ["rate"], "suggested_pattern": "parameter_sweep"},
        {"start": 85.0, "end": 115.0, "title": "softmax",
         "key_idea": "Softmax turns logits into probabilities.", "importance": 2,
         "teaching_time": 105.0, "key_terms": ["softmax", "logits"],
         "suggested_pattern": "compare_cases"},
    ]}


def _single_moment_plan() -> dict[str, Any]:
    return {"moments": [{
        "start": 20.0, "end": 40.0, "title": "growth",
        "key_idea": "The rate doubles growth.", "importance": 2, "teaching_time": 34.0,
        "key_terms": ["rate"], "suggested_pattern": "parameter_sweep"}]}


def _brief(primary: str = "f_000045.jpg", claim: str = "The rate doubles growth.") -> dict[str, Any]:
    return {
        "claim": claim,
        "observations": [{"file": primary, "description": "a growth curve", "relevant": True}],
        "primary_frame": primary,
        "frame_visual": "a growth curve with a rate label",
        "on_screen_text": "growth = rate x time",
        "numbers": ["2"],
        "bounds": [],
        "terms_introduced": ["rate"],
        "what_not_to_invent": ["a curve that was never drawn"],
        "best_interaction": "move the rate and watch the growth",
        "manipulable": True,
    }


def _proposal(
    pattern: str = "parameter_sweep",
    idea: str = "Move the rate and watch the growth change",
) -> dict[str, Any]:
    return {
        "teaching_idea": idea,
        "message": "Doubling the rate doubles the growth.",
        "pattern": pattern,
        "interaction": "A rate slider drives a printed growth value.",
        "learner_action": "Move the rate slider.",
        "what_changes": "The printed growth doubles as the rate doubles.",
        "why_valuable": "You see the linear dependence instead of reading it.",
    }


def _audit_error(message: str = "the widget prints rate*2 but the claim is rate*3") -> dict[str, Any]:
    return {"issues": [{
        "code": "wrong_math", "severity": "error", "message": message, "scenario": None,
    }], "assertions": []}


def _backends(
    plan: dict[str, Any], briefs: list[dict[str, Any]], proposals: list[dict[str, Any]],
    specs: list[dict[str, Any]], decision: FakeDecision | None, *,
    audits: list[dict[str, Any]] | None = None, log: list[str] | None = None,
) -> staged_pipeline.StageBackends:
    return staged_pipeline.StageBackends(
        planner=PlannerBackend(plan, log),
        vision=VisionBackend(briefs, log),
        designer=ProposalBackend(proposals, log),
        author=AuthorBackend(specs, audits, log),
        decision=decision,
    )


def _config(**overrides: Any) -> staged_pipeline.StagedConfig:
    base: dict[str, Any] = {
        "min_widgets": 1,
        "candidate_moments": 2,
        "use_decision_ranking": False,
        "use_decision_review": False,
        "max_repairs": 0,
        "proposal_attempts": 1,
    }
    base.update(overrides)
    return staged_pipeline.StagedConfig(**base)


def _clear_staged_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in STAGED_ENV:
        monkeypatch.delenv(name, raising=False)


class FakeClock:
    def __init__(self, step: float = 30.0) -> None:
        self.now = 0.0
        self.step = step

    def perf_counter(self) -> float:
        self.now += self.step
        return self.now


def test_script_planning_and_ranking_never_read_frames(monkeypatch, tmp_path):
    log: list[str] = []
    context = _context(tmp_path)
    decision = FakeDecision(log=log)
    backends = _backends(
        _plan_payload(),
        [_brief(), _brief("f_000120.jpg", "Softmax turns logits into probabilities.")],
        [_proposal(), _proposal("compare_cases", "Compare two logit vectors")],
        [_spec("Softmax play")],
        decision,
        log=log,
    )
    config = _config(use_decision_ranking=True)

    result = staged_pipeline.generate_staged_candidates(context, backends, config)

    planner = backends.planner
    assert isinstance(planner, PlannerBackend)
    assert "The rate doubles the growth." in planner.prompts[0]
    assert "Softmax turns logits into probabilities." in planner.prompts[0]
    assert log.index("plan") < log.index("vision") < log.index("proposal")
    for call in decision.calls:
        assert '"image_url"' not in json.dumps(call["state"], default=str)
    assert not hasattr(staged_pipeline, "_frame_for")
    assert not hasattr(staged_pipeline, "Moment")
    assert not hasattr(staged_pipeline, "Approach")
    assert result.metadata["moments"][0]["title"] == "growth"
    assert result.metadata["moments"][0]["decision"]["score"] > 0
    assert result.metadata["counts"]["planned"] == 2
    assert len(result.candidates) == 1
    assert json.dumps(result.metadata)


def test_frames_per_moment_one_versus_three(tmp_path):
    counts: dict[int, int] = {}
    for frames_per_moment in (1, 3):
        context = _context(tmp_path / f"f{frames_per_moment}")
        backends = _backends(
            _single_moment_plan(), [_brief()], [_proposal()], [_spec()], None)
        config = _config(frames_per_moment=frames_per_moment)
        result = staged_pipeline.generate_staged_candidates(context, backends, config)
        vision = backends.vision
        assert isinstance(vision, VisionBackend)
        counts[frames_per_moment] = len(vision.calls[0])
        assert len(vision.calls[0]) == frames_per_moment
        assert result.metadata["budget"]["frames_per_moment"] == frames_per_moment
        assert len(result.metadata["stage_log"][0]["frames"]) == frames_per_moment
        assert len(result.candidates) == 1
    assert counts == {1: 1, 3: 3}


def test_rejected_proposal_skips_the_moment_and_falls_to_the_next(tmp_path):
    context = _context(tmp_path)
    reject = {"verdict": {
        "type": "choice", "choice": "reject", "probabilities": {"reject": 0.95}}}
    decision = FakeDecision([reject, {}])
    backends = _backends(
        _plan_payload(),
        [_brief(), _brief("f_000120.jpg", "Softmax turns logits into probabilities.")],
        [_proposal(), _proposal("compare_cases", "Compare two logit vectors")],
        [_spec("Softmax play")],
        decision,
    )
    result = staged_pipeline.generate_staged_candidates(
        context, backends, _config())

    assert len(result.candidates) == 1
    assert result.candidates[0].spec["title"] == "Softmax play"
    first = result.metadata["stage_log"][0]
    assert first["accepted"] is False
    assert first["skip"] == "no accepted proposal"
    assert first["proposal"]["history"][0]["verdict"] == "reject"
    assert result.metadata["counts"]["proposal_rejected"] == 1
    assert any("no proposal accepted" in warning
               for warning in result.metadata["warnings"])
    designer = backends.designer
    assert isinstance(designer, ProposalBackend)
    assert "Softmax turns logits into probabilities." in designer.prompts[1]


def test_accepted_proposal_drives_the_author_prompt_and_pattern_is_recorded(tmp_path):
    context = _context(tmp_path)
    proposal = _proposal("counterexample_boundary", "Hunt for a rate that breaks doubling")
    backends = _backends(
        _single_moment_plan(), [_brief()], [proposal], [_spec()], FakeDecision())
    result = staged_pipeline.generate_staged_candidates(context, backends, _config())

    author = backends.author
    assert isinstance(author, AuthorBackend)
    author_prompt = author.prompts[0]
    for field in ("teaching_idea", "message", "pattern", "interaction",
                  "learner_action", "what_changes"):
        assert field in author_prompt
    assert "Hunt for a rate that breaks doubling" in author_prompt
    assert "counterexample_boundary" in author_prompt
    entry = result.metadata["stage_log"][0]
    assert entry["pattern"] == "counterexample_boundary"
    assert entry["proposal_fields"]["teaching_idea"] == "Hunt for a rate that breaks doubling"
    assert entry["proposal"]["history"][0]["accept_probability"] >= 0.5
    assert entry["accepted"] is True
    assert result.candidates[0].spec["title"] == "Growth rate"


def test_verification_error_repairs_the_spec_and_accepts(tmp_path):
    context = _context(tmp_path)
    issue = "the widget prints rate*2 but the claim is rate*3"
    backends = _backends(
        _single_moment_plan(), [_brief()], [_proposal()],
        [_spec(), _spec("Growth rate", "print(rate * 3)")],
        FakeDecision(), audits=[_audit_error(issue)],
    )
    result = staged_pipeline.generate_staged_candidates(
        context, backends, _config(verification_repairs=1))

    assert len(result.candidates) == 1
    entry = result.metadata["stage_log"][0]
    assert entry["accepted"] is True
    verification = entry["verification"]
    assert verification["passed"] is True
    assert len(verification["rounds"]) == 2
    assert verification["rounds"][0]["passed"] is False
    assert verification["repairs"][0]["accepted"] is True
    author = backends.author
    assert isinstance(author, AuthorBackend)
    assert any("Strict verification found defects" in prompt for prompt in author.prompts)
    repair_prompt = next(prompt for prompt in author.prompts
                         if "Strict verification found defects" in prompt)
    assert "wrong_math" in repair_prompt
    assert issue in repair_prompt


def test_verification_that_still_fails_rejects_the_candidate(tmp_path):
    context = _context(tmp_path)
    backends = _backends(
        _single_moment_plan(), [_brief()], [_proposal()],
        [_spec(), _spec("Growth rate", "print(rate * 3)")],
        FakeDecision(), audits=[_audit_error(), _audit_error()],
    )
    result = staged_pipeline.generate_staged_candidates(
        context, backends, _config(verification_repairs=1))

    assert result.candidates == []
    entry = result.metadata["stage_log"][0]
    assert entry["accepted"] is False
    assert entry["skip"] == "rejected by verification"
    assert entry["verification"]["passed"] is False
    assert result.metadata["counts"]["verification_rejected"] == 1
    assert any("rejected by verification" in warning
               for warning in result.metadata["warnings"])


def test_clean_verification_accepts_without_repairs(tmp_path):
    context = _context(tmp_path)
    backends = _backends(
        _single_moment_plan(), [_brief()], [_proposal()], [_spec()], FakeDecision())
    result = staged_pipeline.generate_staged_candidates(
        context, backends, _config(verification_repairs=1))

    assert len(result.candidates) == 1
    entry = result.metadata["stage_log"][0]
    verification = entry["verification"]
    assert verification["passed"] is True
    assert verification["model_checked"] is True
    assert len(verification["rounds"]) == 1
    assert verification["repairs"] == []
    author = backends.author
    assert isinstance(author, AuthorBackend)
    assert not any("Strict verification found defects" in prompt for prompt in author.prompts)


def test_staged_config_from_env_keeps_defaults_and_applies_overrides(monkeypatch):
    _clear_staged_env(monkeypatch)
    default = staged_pipeline.StagedConfig()
    assert staged_pipeline.StagedConfig.from_env() == default
    assert default.frames_per_moment == 3
    assert default.proposal_attempts == 3
    assert default.verification_repairs == 1

    monkeypatch.setenv("KEDU_STAGED_PLANNER_MODEL", "planner-x")
    monkeypatch.setenv("KEDU_STAGED_AUTHOR_MODEL", "author-x")
    monkeypatch.setenv("KEDU_STAGED_AUTHOR_FALLBACKS", "a-model, b-model ,")
    monkeypatch.setenv("KEDU_STAGED_MAX_PX", "0")
    monkeypatch.setenv("KEDU_STAGED_CANDIDATE_MOMENTS", "4")
    monkeypatch.setenv("KEDU_STAGED_MAX_MOMENTS", "6")
    monkeypatch.setenv("KEDU_STAGED_FRAMES_PER_MOMENT", "9")
    monkeypatch.setenv("KEDU_STAGED_PROPOSAL_ATTEMPTS", "0")
    monkeypatch.setenv("KEDU_STAGED_VERIFICATION_REPAIRS", "7")
    monkeypatch.setenv("KEDU_STAGED_DEADLINE_S", "120")
    config = staged_pipeline.StagedConfig.from_env()
    assert config.planner_model == "planner-x"
    assert config.author_model == "author-x"
    assert config.author_fallbacks == ("a-model", "b-model")
    assert config.max_px is None
    assert config.candidate_moments == 4
    assert config.moment_limit == 6
    assert config.frames_per_moment == staged_pipeline.MAX_FRAMES_PER_MOMENT
    assert config.proposal_attempts == 1
    assert config.verification_repairs == staged_pipeline.MAX_VERIFICATION_REPAIRS
    assert config.deadline_s == 120.0
    assert config.vision_model == default.vision_model
    assert config.max_repairs == default.max_repairs


def test_staged_config_clamps_direct_construction():
    config = staged_pipeline.StagedConfig(
        frames_per_moment=9, proposal_attempts=0, verification_repairs=99)
    assert config.frames_per_moment == 5
    assert config.proposal_attempts == 1
    assert config.verification_repairs == 3
    assert staged_pipeline.StagedConfig(frames_per_moment=0).frames_per_moment == 1


def test_resolve_staged_config_bounds_moments_by_pipeline_limit(monkeypatch):
    _clear_staged_env(monkeypatch)
    limited = staged_pipeline.resolve_staged_config(
        analysis_pipeline.PipelineConfig(video_id=VID, data_dir=Path("data"), limit=4))
    assert limited.candidate_moments == 4
    assert limited.moment_limit == 4
    unlimited = staged_pipeline.resolve_staged_config(
        analysis_pipeline.PipelineConfig(video_id=VID, data_dir=Path("data"),
                                         min_widgets=3))
    assert unlimited.candidate_moments == 12
    assert unlimited.moment_limit == 6


def test_deadline_stops_moment_loop_and_records_why(monkeypatch, tmp_path):
    monkeypatch.setattr(
        staged_pipeline, "time",
        SimpleNamespace(perf_counter=FakeClock(step=30.0).perf_counter))
    context = _context(tmp_path)
    backends = _backends(
        _plan_payload(),
        [_brief(), _brief("f_000120.jpg", "Softmax turns logits into probabilities.")],
        [_proposal(), _proposal("compare_cases", "Compare two logit vectors")],
        [_spec()],
        None,
    )
    config = _config(min_widgets=2, deadline_s=10.0)
    result = staged_pipeline.generate_staged_candidates(context, backends, config)

    assert len(result.candidates) == 1
    assert result.metadata["counts"]["processed"] == 1
    assert result.metadata["counts"]["stop_reason"] == "deadline"
    assert any("deadline" in warning for warning in result.metadata["warnings"])


def test_primary_frame_and_chapter_drive_placement_and_review(tmp_path):
    context = _context(tmp_path)
    decision = FakeDecision()
    backends = _backends(
        _single_moment_plan(), [_brief()], [_proposal()], [_spec()], decision)
    result = staged_pipeline.generate_staged_candidates(
        context, backends, _config(use_decision_review=True))

    candidate = result.candidates[0]
    assert candidate.frame["file"] == "f_000045.jpg"
    assert "Growth depends on the rate." in candidate.context
    assert result.metadata["stage_log"][0]["frame"] == "f_000045.jpg"
    vision = backends.vision
    assert isinstance(vision, VisionBackend)
    assert "The rate doubles growth." in vision.prompts[0]
    review_states = [call["state"] for call in decision.calls
                     if "correct" in call["questions"]]
    assert len(review_states) == 1
    assert "Growth depends on the rate." in json.dumps(review_states[0], default=str)


def test_missing_sampled_frames_skip_the_moment_without_crashing(tmp_path):
    context = _context(tmp_path)
    (tmp_path / VID / "frames" / "f_000045.jpg").unlink()
    backends = _backends(
        _single_moment_plan(), [_brief()], [_proposal()], [_spec()], None)
    result = staged_pipeline.generate_staged_candidates(
        context, backends, _config(frames_per_moment=1))

    assert result.candidates == []
    entry = result.metadata["stage_log"][0]
    assert entry["skip"] == "no sampled frames"
    assert result.metadata["counts"]["frames_missing"] == 1
    assert any("not on disk" in warning for warning in result.metadata["warnings"])
    vision = backends.vision
    assert isinstance(vision, VisionBackend)
    assert vision.calls == []
