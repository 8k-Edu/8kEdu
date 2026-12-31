import json
from pathlib import Path
from typing import Any, cast

from agent import analysis_pipeline, decisions, staged_pipeline

VID = "vidSTAGE123"
FRAME_TIME = 45.0


class FakeDecision:
    available = True
    model = "gemini-decision-2"
    usage: list[dict[str, Any]] = []

    def __init__(self, overrides: dict[str, dict[str, Any]] | None = None) -> None:
        self.overrides = overrides or {}
        self.calls: list[dict[str, Any]] = []

    def ask(self, state: Any, questions: dict[str, dict[str, Any]], **kwargs: Any):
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
        return answers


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


def _backends(tmp_path: Path, planner: dict[str, Any], vision: dict[str, Any],
              designer: dict[str, Any], author: list[dict[str, Any]],
              decision: FakeDecision | None) -> staged_pipeline.StageBackends:
    return staged_pipeline.StageBackends(
        planner=ScriptedBackend([planner]),
        vision=ScriptedBackend([vision]),
        designer=ScriptedBackend([designer]),
        author=ScriptedBackend(author),
        decision=cast(Any, decision),
    )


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
        tmp_path, _planner_payload(),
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


def test_staged_pipeline_without_decisions_uses_planner_order_and_recommended(
    monkeypatch, tmp_path,
):
    monkeypatch.setattr(decisions, "image_block", lambda frame, max_px=768: {
        "type": "text", "text": "frame"})
    context = _context(tmp_path)
    decision = FakeDecision({"pick": {"type": "choice", "choice": "a1"}})
    backends = _backends(
        tmp_path, _planner_payload(),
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
        tmp_path, _planner_payload(),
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
