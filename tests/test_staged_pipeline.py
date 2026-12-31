import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from agent import analysis_pipeline, decisions, staged_pipeline

VID = "vidSTAGE123"
FRAME_TIME = 45.0

STAGED_ENV = (
    "KEDU_STAGED_PLANNER_MODEL",
    "KEDU_STAGED_VISION_MODEL",
    "KEDU_STAGED_DESIGNER_MODEL",
    "KEDU_STAGED_AUTHOR_MODEL",
    "KEDU_STAGED_ALT_AUTHOR_MODEL",
    "KEDU_STAGED_AUTHOR_FALLBACKS",
    "KEDU_STAGED_REASONING_EFFORT",
    "KEDU_STAGED_MAX_PX",
    "KEDU_STAGED_CANDIDATE_MOMENTS",
    "KEDU_STAGED_MAX_MOMENTS",
    "KEDU_STAGED_DEADLINE_S",
)


class FakeDecision:
    available = True
    model = "gemini-decision-2"
    usage: list[dict[str, Any]] = []

    def __init__(self, overrides: dict[str, dict[str, Any]] | None = None) -> None:
        self.overrides = overrides or {}
        self.calls: list[dict[str, Any]] = []

    def ask(self, state: Any, questions: dict[str, decisions.Question], **kwargs: Any):
        self.calls.append({"state": state, "questions": dict(questions)})
        answers: dict[str, decisions.DecisionAnswer] = {}
        for name, question in questions.items():
            if name in self.overrides:
                raw = self.overrides[name]
            elif question["type"] == "noul":
                raw = {"type": "noul", "noul": 0.85}
            elif question["type"] == "score":
                raw = {"type": "score", "probabilities": {
                    str(i): (1.0 if i == 3 else 0.0)
                    for i in range(len(question["criteria"]))}}
            else:
                key = next(iter(question["criteria"]))
                raw = {"type": "choice", "choice": key}
            answers[name] = decisions.DecisionAnswer(
                kind=str(raw.get("type") or question["type"]), raw=raw)
        return decisions.DecisionAnswers(questions, answers)


class ScriptedBackend:
    def __init__(self, responses: list[dict[str, Any]]) -> None:
        self.responses = list(responses)
        self.prompts: list[str] = []

    def complete_json(self, prompt: str, system: str | None = None, **kwargs: Any) -> str:
        self.prompts.append(prompt)
        return json.dumps(self.responses.pop(0))

    def ask_vision_json(self, frame: Path, prompt: str, system: str | None = None,
                        max_px: int | None = None, **kwargs: Any) -> str:
        self.prompts.append(prompt)
        return json.dumps(self.responses.pop(0))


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


def _planner_payload() -> dict[str, Any]:
    return {"moments": [
        {"start": 20.0, "end": 30.0, "label": "growth", "claim": "The rate doubles growth.",
         "why_interactive": "rate changes output", "suggested_interaction": "slider"},
        {"start": 95.0, "end": 110.0, "label": "softmax", "claim": "Softmax turns logits into probabilities.",
         "why_interactive": "temperature changes probabilities", "suggested_interaction": "dial"},
    ]}


def _approaches_payload() -> dict[str, Any]:
    return {"approaches": [
        {"widget_kind": "notebook", "mechanic": "slider", "student_action": "drag",
         "what_changes": "output", "why_better_than_reading": "see dependence",
         "grounding": "rate", "recommended": True},
        {"widget_kind": "notebook", "mechanic": "clickable predictions",
         "student_action": "click", "what_changes": "error bar",
         "why_better_than_reading": "explore", "grounding": "growth"},
    ]}


def _backends(
    planner: dict[str, Any], vision: dict[str, Any], designer: dict[str, Any],
    author: list[dict[str, Any]], decision: FakeDecision | None, *,
    alt_author: list[dict[str, Any]] | None = None,
) -> staged_pipeline.StageBackends:
    return staged_pipeline.StageBackends(
        planner=ScriptedBackend([planner]),
        vision=ScriptedBackend([vision]),
        designer=ScriptedBackend([designer]),
        author=ScriptedBackend(author),
        alt_author=(ScriptedBackend(alt_author) if alt_author is not None else None),
        decision=cast(Any, decision),
    )


def _text_image_block(frame: Path | str, max_px: int | None = 768) -> dict[str, Any]:
    return {"type": "text", "text": "frame"}


def _image_block_needing_bytes(frame: Path | str, max_px: int | None = 768) -> dict[str, Any]:
    path = Path(frame)
    if not path.exists():
        raise FileNotFoundError(str(path))
    return {"type": "text", "text": "frame"}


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


def test_staged_pipeline_ranks_moments_and_uses_decision_choice(monkeypatch, tmp_path):
    monkeypatch.setattr(decisions, "image_block", lambda frame, max_px=768: {
        "type": "text", "text": "frame"})
    context = _context(tmp_path)
    decision = FakeDecision({
        "m0_teach": {"type": "noul", "noul": 0.1},
        "m0_importance": {"type": "score", "probabilities": {"0": 1.0}},
        "m1_teach": {"type": "noul", "noul": 0.95},
        "m1_importance": {"type": "score", "probabilities": {"3": 1.0}},
        "pick": {"type": "choice", "choice": "a1"},
        "a0_useful": {"type": "score", "probabilities": {"0": 1.0}},
        "a1_useful": {"type": "score", "probabilities": {"4": 1.0}},
    })
    author_spec = _spec("Softmax play", "print(rate * 2)")
    backends = _backends(
        _planner_payload(),
        {"claim": "Softmax turns logits into probabilities.", "frame_visual": "logit table",
         "numbers": ["2"], "bounds": [], "terms_introduced": ["softmax"],
         "what_not_to_invent": [], "best_interaction": "temperature dial"},
        _approaches_payload(),
        [author_spec],
        decision,
    )
    config = staged_pipeline.StagedConfig(
        min_widgets=1, candidate_moments=2, use_decision_ranking=True,
        use_decision_approach=True, use_decision_review=False, max_repairs=0)
    result = staged_pipeline.generate_staged_candidates(context, backends, config)
    assert len(result.candidates) == 1
    spec = result.candidates[0].spec
    assert spec is not None
    assert spec["title"] == "Softmax play"
    assert result.metadata["moments"][0]["label"] == "softmax"
    assert result.metadata["moments"][0]["decision"]["score"] > 0.5
    selection = result.metadata["stage_log"][0]["approach_selection"]
    assert selection["chosen"] == 1
    assert selection["decision"]["a1"]["composite"] > selection["decision"]["a0"]["composite"]
    assert any("m1_teach" in call["questions"] for call in decision.calls)
    assert any("pick" in call["questions"] for call in decision.calls)
    assert json.dumps(result.metadata)


def test_staged_pipeline_without_decisions_uses_planner_order_and_recommended(
    monkeypatch, tmp_path,
):
    monkeypatch.setattr(decisions, "image_block", lambda frame, max_px=768: {
        "type": "text", "text": "frame"})
    context = _context(tmp_path)
    decision = FakeDecision({"pick": {"type": "choice", "choice": "a1"}})
    backends = _backends(
        _planner_payload(),
        {"claim": "The rate doubles growth.", "frame_visual": "graph",
         "numbers": [], "bounds": [], "terms_introduced": [], "what_not_to_invent": [],
         "best_interaction": "slider"},
        _approaches_payload(),
        [_spec()],
        decision,
    )
    config = staged_pipeline.StagedConfig(
        min_widgets=1, candidate_moments=2, use_decision_ranking=False,
        use_decision_approach=False, use_decision_review=False, max_repairs=0)
    result = staged_pipeline.generate_staged_candidates(context, backends, config)
    assert len(result.candidates) == 1
    assert result.metadata["moments"][0]["label"] == "growth"
    selection = result.metadata["stage_log"][0]["approach_selection"]
    assert selection["chosen"] == selection["recommended"] == 0
    assert decision.calls == []


def test_staged_author_repairs_invalid_spec_and_review_can_reject_without_crash(
    monkeypatch, tmp_path,
):
    monkeypatch.setattr(decisions, "image_block", lambda frame, max_px=768: {
        "type": "text", "text": "frame"})
    context = _context(tmp_path)
    decision = FakeDecision({
        "grounded": {"type": "noul", "noul": 0.2},
        "useful": {"type": "score", "probabilities": {"1": 1.0}},
    })
    bad = _spec("Bad", "print(rate * 0)")
    good = _spec("Good", "print(rate * 2)")
    backends = _backends(
        _planner_payload(),
        {"claim": "The rate doubles growth.", "frame_visual": "graph",
         "numbers": [], "bounds": [], "terms_introduced": [], "what_not_to_invent": [],
         "best_interaction": "slider"},
        _approaches_payload(),
        [bad, good, _spec("Still bad", "print(rate * 0)")],
        decision,
    )
    config = staged_pipeline.StagedConfig(
        min_widgets=1, candidate_moments=2, use_decision_ranking=False,
        use_decision_approach=False, use_decision_review=True, max_repairs=1,
        max_review_repairs=1)
    result = staged_pipeline.generate_staged_candidates(context, backends, config)
    assert len(result.candidates) == 1
    assert result.candidates[0].spec is not None
    assert result.candidates[0].spec["title"] == "Good"
    entry = result.metadata["stage_log"][0]
    assert entry["author"]["accepted"] is True
    assert entry["author"]["attempts"][0]["accepted"] is True
    assert entry["review"]["score"] < 0.68


def test_ranking_skips_unreadable_frame_and_keeps_ranking(monkeypatch, tmp_path):
    monkeypatch.setattr(decisions, "image_block", _image_block_needing_bytes)
    context = _context(tmp_path)
    (tmp_path / VID / "frames" / "f_000015.jpg").unlink()
    decision = FakeDecision({
        "m0_teach": {"type": "noul", "noul": 0.1},
        "m0_importance": {"type": "score", "probabilities": {"0": 1.0}},
        "m1_teach": {"type": "noul", "noul": 0.95},
        "m1_importance": {"type": "score", "probabilities": {"3": 1.0}},
    })
    backends = _backends(
        _planner_payload(),
        {"claim": "Softmax turns logits into probabilities.", "frame_visual": "logit table",
         "numbers": [], "bounds": [], "terms_introduced": [], "what_not_to_invent": [],
         "best_interaction": "temperature dial"},
        _approaches_payload(),
        [_spec("Softmax play", "print(rate * 2)")],
        decision,
    )
    config = staged_pipeline.StagedConfig(
        min_widgets=1, candidate_moments=2, use_decision_ranking=True,
        use_decision_approach=False, use_decision_review=False, max_repairs=0)
    result = staged_pipeline.generate_staged_candidates(context, backends, config)
    assert len(result.metadata["moments"]) == 2
    assert any("frame unavailable for ranking" in warning
               for warning in result.metadata["warnings"])
    assert result.metadata["moments"][0]["label"] == "softmax"
    assert len(result.candidates) == 1


def test_staged_config_from_env_keeps_defaults_and_applies_overrides(monkeypatch):
    _clear_staged_env(monkeypatch)
    default = staged_pipeline.StagedConfig()
    assert staged_pipeline.StagedConfig.from_env() == default

    monkeypatch.setenv("KEDU_STAGED_PLANNER_MODEL", "planner-x")
    monkeypatch.setenv("KEDU_STAGED_AUTHOR_MODEL", "author-x")
    monkeypatch.setenv("KEDU_STAGED_AUTHOR_FALLBACKS", "a-model, b-model ,")
    monkeypatch.setenv("KEDU_STAGED_MAX_PX", "0")
    monkeypatch.setenv("KEDU_STAGED_CANDIDATE_MOMENTS", "4")
    monkeypatch.setenv("KEDU_STAGED_MAX_MOMENTS", "6")
    monkeypatch.setenv("KEDU_STAGED_DEADLINE_S", "120")
    config = staged_pipeline.StagedConfig.from_env()
    assert config.planner_model == "planner-x"
    assert config.author_model == "author-x"
    assert config.author_fallbacks == ("a-model", "b-model")
    assert config.max_px is None
    assert config.candidate_moments == 4
    assert config.moment_limit == 6
    assert config.deadline_s == 120.0
    assert config.vision_model == default.vision_model
    assert config.max_repairs == default.max_repairs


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
    monkeypatch.setattr(decisions, "image_block", _text_image_block)
    monkeypatch.setattr(
        staged_pipeline, "time",
        SimpleNamespace(perf_counter=FakeClock(step=30.0).perf_counter))
    context = _context(tmp_path)
    backends = _backends(
        _planner_payload(),
        {"claim": "The rate doubles growth.", "frame_visual": "graph",
         "numbers": [], "bounds": [], "terms_introduced": [], "what_not_to_invent": [],
         "best_interaction": "slider"},
        _approaches_payload(),
        [_spec()],
        None,
    )
    config = staged_pipeline.StagedConfig(
        min_widgets=2, candidate_moments=2, deadline_s=10.0, use_decision_ranking=False,
        use_decision_approach=False, use_decision_review=False, max_repairs=0)
    result = staged_pipeline.generate_staged_candidates(context, backends, config)
    assert len(result.candidates) == 1
    assert result.metadata["counts"]["processed"] == 1
    assert result.metadata["counts"]["stop_reason"] == "deadline"
    assert any("deadline" in warning for warning in result.metadata["warnings"])


def test_placement_moves_frame_and_reviews_against_the_new_window(monkeypatch, tmp_path):
    monkeypatch.setattr(decisions, "image_block", _text_image_block)
    context = _context(tmp_path)
    decision = FakeDecision()
    planner = {"moments": [{
        "start": 10.0, "end": 20.0, "label": "growth",
        "claim": "The rate doubles growth.", "why_interactive": "rate changes output",
        "suggested_interaction": "slider"}]}
    backends = _backends(
        planner,
        {"claim": "The rate doubles growth.", "frame_visual": "graph",
         "numbers": [], "bounds": [], "terms_introduced": [], "what_not_to_invent": [],
         "best_interaction": "slider"},
        _approaches_payload(),
        [_spec()],
        decision,
    )
    config = staged_pipeline.StagedConfig(
        min_widgets=1, candidate_moments=1, use_decision_ranking=False,
        use_decision_approach=False, use_decision_review=True, max_repairs=0)
    result = staged_pipeline.generate_staged_candidates(context, backends, config)
    candidate = result.candidates[0]
    assert candidate.frame["time"] == FRAME_TIME
    assert "Growth depends on the rate." in candidate.context
    assert result.metadata["stage_log"][0]["frame"] == "f_000045.jpg"
    review_states = [call["state"] for call in decision.calls
                     if "correct" in call["questions"]]
    assert len(review_states) == 1
    assert "Growth depends on the rate." in json.dumps(review_states[0], default=str)


def test_frame_reuse_is_skipped_only_while_other_moments_cover_the_widgets(
    monkeypatch, tmp_path,
):
    monkeypatch.setattr(decisions, "image_block", _text_image_block)
    context = _context(tmp_path)
    planner = {"moments": [
        {"start": 40.0, "end": 50.0, "label": "rates", "claim": "The rate doubles growth.",
         "why_interactive": "rate changes output", "suggested_interaction": "slider"},
        {"start": 55.0, "end": 60.0, "label": "softmax again",
         "claim": "Softmax turns logits into probabilities.",
         "why_interactive": "temperature changes probabilities",
         "suggested_interaction": "dial"},
        {"start": 95.0, "end": 110.0, "label": "softmax",
         "claim": "Softmax turns logits into probabilities.",
         "why_interactive": "temperature changes probabilities",
         "suggested_interaction": "dial"},
    ]}
    softmax = {
        "has_concept": True, "widget": "softmax", "title": "Softmax",
        "explanation": "Softmax turns logits into probabilities.",
        "params": {"logits": [1.0, 2.0], "temperature": 1.0},
    }
    backends = _backends(
        planner,
        {"claim": "The rate doubles growth.", "frame_visual": "graph",
         "numbers": [], "bounds": [], "terms_introduced": [], "what_not_to_invent": [],
         "best_interaction": "slider"},
        _approaches_payload(),
        [_spec("Growth rate"), softmax],
        None,
    )
    config = staged_pipeline.StagedConfig(
        min_widgets=2, candidate_moments=3, max_moments=2, use_decision_ranking=False,
        use_decision_approach=False, use_decision_review=False, max_repairs=0)
    result = staged_pipeline.generate_staged_candidates(context, backends, config)
    assert [candidate.frame["file"] for candidate in result.candidates] == [
        "f_000045.jpg", "f_000120.jpg"]


def test_duel_questions_name_widget_a_and_widget_b(monkeypatch, tmp_path):
    monkeypatch.setattr(decisions, "image_block", _text_image_block)
    context = _context(tmp_path)
    decision = FakeDecision({"pick": {"type": "choice", "choice": "b"}})
    planner = {"moments": [{
        "start": 20.0, "end": 30.0, "label": "growth",
        "claim": "The rate doubles growth.", "why_interactive": "rate changes output",
        "suggested_interaction": "slider"}]}
    backends = _backends(
        planner,
        {"claim": "The rate doubles growth.", "frame_visual": "graph",
         "numbers": [], "bounds": [], "terms_introduced": [], "what_not_to_invent": [],
         "best_interaction": "slider"},
        _approaches_payload(),
        [_spec("Growth rate")],
        decision,
        alt_author=[_spec("Growth tripled", "print(rate * 3)")],
    )
    config = staged_pipeline.StagedConfig(
        min_widgets=1, candidate_moments=1, use_decision_ranking=False,
        use_decision_approach=False, use_decision_review=False, use_decision_duel=True,
        max_repairs=0)
    result = staged_pipeline.generate_staged_candidates(context, backends, config)
    assert result.candidates[0].spec is not None
    assert result.candidates[0].spec["title"] == "Growth tripled"
    duel_questions = next(call["questions"] for call in decision.calls
                          if "pick" in call["questions"])
    instructions = " ".join(str(question["instructions"])
                            for name, question in duel_questions.items() if name != "pick")
    assert "Widget A" in instructions
    assert "Widget B" in instructions

