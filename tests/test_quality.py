from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import psycopg2.extras
import pytest

from agent import quality
from agent.video_meta import Chapter, Cue, Frame

VID = "kCc8FmEb1nY"

DEFAULT_CUES: list[Cue] = [
    {"start": 0.0, "end": 6.0, "text": "Welcome back to the lecture."},
    {"start": 8.0, "end": 18.0, "text": "This section explains the core concept step by step."},
    {"start": 22.0, "end": 38.0, "text": "We restate the idea clearly before building anything."},
]


def _spec(widget: str = "softmax", time: float = 60.0, title: str = "Widget",
          frame: str | None = None, explanation: str = "Explains the concept.",
          **params: Any) -> dict[str, Any]:
    defaults: dict[str, dict[str, Any]] = {
        "softmax": {"logits": [1.0, 2.0], "temperature": 1.0},
        "attention": {"q": [[1.0, 0.0]], "k": [[0.0, 1.0]]},
        "matrix_mul": {"a": [[1.0, 2.0]], "b": [[3.0], [4.0]]},
        "function_plot": {"expr": "a*x*x", "sliders": [
            {"name": "a", "min": -5.0, "max": 5.0, "value": 1.0}]},
        "notebook": {"cells": ["x = 1\nprint(x)"]},
        "spreadsheet": {"cells": [["A", "B"], ["1", "2"]]},
    }
    widget_params = dict(defaults.get(widget, {}))
    widget_params.update(params)
    return {
        "has_concept": True,
        "widget": widget,
        "title": title,
        "explanation": explanation,
        "params": widget_params,
        "time": time,
        "frame": frame if frame is not None else f"f_{int(time):06d}.jpg",
    }


def _artifacts(specs: list[dict[str, Any]], *, duration: float | None = 600.0,
               frames: list[Frame] | None = None,
               frame_bytes: dict[str, bytes] | None = None,
               transcript: list[Cue] | None = None,
               chapters: list[Chapter] | None = None) -> quality.Artifacts:
    frame_names: list[str] = []
    for spec in specs:
        frame = spec.get("frame")
        if isinstance(frame, str) and frame not in frame_names:
            frame_names.append(frame)
    if frames is None:
        frames = []
        for spec in specs:
            if isinstance(spec.get("frame"), str):
                frames.append({
                    "time": float(spec["time"]),
                    "file": spec["frame"],
                })
    if frame_bytes is None:
        frame_bytes = {name: b"\xff\xd8\xff" + name.encode() for name in frame_names}
    if transcript is None:
        transcript = list(DEFAULT_CUES)
    if chapters is None:
        chapters = [{"start": 0.0, "end": duration or 600.0, "title": "Lecture"}]
    return quality.Artifacts(
        video_id=VID,
        specs=specs,
        frames=frames,
        frame_bytes=frame_bytes,
        transcript=transcript,
        chapters=chapters,
        duration=duration,
    )


class FakeJudge:
    models = ["fake-judge"]

    def __init__(self, correctness: int = 80, usefulness: int = 70,
                 moments: list[quality.Moment] | None = None,
                 fail: str | None = None,
                 correctness_issues: list[str] | None = None,
                 usefulness_issues: list[str] | None = None,
                 per_widget: dict[str, dict[str, Any]] | None = None) -> None:
        self.correctness = correctness
        self.usefulness = usefulness
        self.moments = moments if moments is not None else [
            quality.Moment(start=0.0, end=3600.0, label="core", reason="important", weight=2)]
        self.fail = fail
        self.correctness_issues = list(correctness_issues or [])
        self.usefulness_issues = list(usefulness_issues or [])
        self.per_widget = per_widget or {}
        self.widget_calls: list[quality.WidgetPrompt] = []
        self.moment_calls: list[quality.MomentsPrompt] = []

    def widget_verdict(self, prompt: quality.WidgetPrompt, *, force: bool = False) -> quality.WidgetVerdict:
        self.widget_calls.append(prompt)
        if self.fail == "widget":
            raise quality.JudgeUnavailable("widget judge down")
        override = self.per_widget.get(str(prompt.spec.get("title")), {})
        return quality.WidgetVerdict(
            correctness=int(override.get("correctness", self.correctness)),
            usefulness=int(override.get("usefulness", self.usefulness)),
            correctness_issues=list(override.get("correctness_issues", self.correctness_issues)),
            usefulness_issues=list(override.get("usefulness_issues", self.usefulness_issues)),
            model=str(override.get("model", "fake-judge")),
            cached=False,
            usage={"prompt_tokens": 10, "completion_tokens": 5,
                   "total_tokens": 15, "cost_usd": 0.01},
            calls=1,
        )

    def moments_verdict(self, prompt: quality.MomentsPrompt, *,
                        force: bool = False) -> quality.MomentsVerdict:
        self.moment_calls.append(prompt)
        if self.fail == "moments":
            raise quality.JudgeUnavailable("moment judge down")
        return quality.MomentsVerdict(
            moments=list(self.moments),
            model="fake-judge",
            cached=False,
            usage={"prompt_tokens": 20, "completion_tokens": 10,
                   "total_tokens": 30, "cost_usd": 0.02},
            calls=1,
        )


class _FakeCompletions:
    def __init__(self, responses: list[Any]) -> None:
        self.responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        item = self.responses.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


class _FakeClient:
    def __init__(self, responses: list[Any]) -> None:
        self.completions = _FakeCompletions(responses)
        self.chat = SimpleNamespace(completions=self.completions)


def _response(content: str, model: str = "fake-model") -> Any:
    return SimpleNamespace(
        model=model,
        choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
        usage=SimpleNamespace(prompt_tokens=100, completion_tokens=20,
                              total_tokens=120, cost=0.003),
    )


def test_interactivity_scores_and_table() -> None:
    assert quality.INTERACTIVITY_SCORES["notebook"] == 75
    assert quality.INTERACTIVITY_SCORES["attention"] == 100
    assert quality.INTERACTIVITY_SCORES["softmax"] == 100
    assert quality.INTERACTIVITY_SCORES["matrix_mul"] == 75
    assert quality.interactivity_score(_spec("notebook")) == 30
    assert quality.interactivity_score(_spec(
        "notebook", cells=["print(x)"],
        sliders=[{"name": "x", "min": 1, "max": 2, "value": 1.5}])) == 65
    assert quality.interactivity_score(_spec(
        "notebook", cells=["print(x + y)"],
        sliders=[{"name": "x", "min": 1, "max": 2, "value": 1.5},
                 {"name": "y", "min": 1, "max": 2, "value": 1.5}])) == 75
    assert quality.interactivity_score(_spec(
        "notebook", cells=["display_html('<button>x</button>')"], sliders=[])) == 100
    assert quality.interactivity_score(_spec("function_plot")) == 75
    assert quality.interactivity_score(
        {"widget": "function_plot", "params": {"expr": "x*x"}}) == 25
    assert quality.interactivity_score(
        {"widget": "function_plot", "params": {"expr": "x*x", "sliders": []}}) == 25
    assert quality.interactivity_score(_spec("spreadsheet")) == 50
    assert quality.interactivity_score(
        {"widget": "spreadsheet", "params": {"cells": [["A", "=B1+1"]]}}) == 75
    assert quality.interactivity_score(
        {"widget": "spreadsheet", "params": {"cells": [["A"]], "features": ["wrap"]}}) == 75
    for kind in ("summary", "answer", "text", "static", "unknown"):
        assert quality.interactivity_score({"widget": kind, "params": {}}) == 0


@pytest.mark.parametrize("score,expected", [
    (100, "8K"), (80, "8K"), (79, "7K"), (70, "7K"),
    (69, "6K"), (60, "6K"), (59, "5K"), (50, "5K"),
    (49, "4K"), (40, "4K"), (39, "3K"), (30, "3K"),
    (29, "2K"), (20, "2K"), (19, "1K"), (0, "1K"),
])
def test_meter_mapping_boundaries(score: int, expected: str) -> None:
    assert quality.meter_for(score) == expected


def test_hard_fail_forces_1k() -> None:
    assert quality.meter_for(99, hard_fail=True) == "1K"


def test_evaluate_all_dimensions_and_output_shape() -> None:
    specs = [
        _spec("softmax", 60.0, "Softmax"),
        _spec("attention", 120.0, "Attention"),
        _spec("function_plot", 180.0, "Plot"),
        {"has_concept": True, "widget": "softmax", "title": "Broken",
         "explanation": "Bad params.", "params": {"logits": [1.0]},
         "time": 240.0, "frame": "f_000240.jpg"},
    ]
    judge = FakeJudge(correctness=81, usefulness=73,
                      correctness_issues=["off by one"],
                      usefulness_issues=["passive"])
    result = quality.evaluate_video(VID, _artifacts(specs), judge=judge)

    assert result["status"] == "ok"
    assert result["vid"] == VID
    assert result["rubric_version"] == quality.RUBRIC_VERSION
    assert result["subscores"] == {
        "correctness": 83, "interactivity": 92, "usefulness": 73, "coverage": 100}
    assert result["score"] == 85
    assert result["edu_meter"] == "8K"
    assert result["weights"] == {
        "correctness": 40, "interactivity": 20, "usefulness": 25, "coverage": 15}
    assert "widgets" not in result and "strengths" not in result
    assert result["judge_model"] == "fake-judge"
    assert result["judge_calls"] == 4
    assert result["usage"]["prompt_tokens"] == 50
    assert result["usage"]["completion_tokens"] == 25
    assert result["usage"]["total_tokens"] == 75
    assert result["usage"]["cost_usd"] == pytest.approx(0.05)
    assert len(result["input_hash"]) == 64
    assert result["important_moments"] == [
        {"start": 0.0, "end": 600.0, "label": "core", "reason": "important",
         "weight": 2, "covered": True}]
    assert result["evidence"]["structural"]["score"] == 90.0
    assert result["evidence"]["structural"]["red_flags"] == []
    assert len(result["evidence"]["judge"]["widgets"]) == 3
    assert result["evidence"]["judge"]["widgets"][0]["model"] == "fake-judge"
    assert result["evidence"]["judge"]["moments"]["frames_used"] == 4
    assert len(result["evidence"]["coverage"]["matches"]) == 3
    assert any("off by one" in issue for issue in result["issues"])
    assert any("structural" in issue for issue in result["issues"])
    assert result["runtime_ms"] >= 0
    assert result["created_at"]
    assert result["evidence"]["prompt_versions"] == {
        "judge": quality.JUDGE_PROMPT_VERSION,
        "key_moments": quality.KEY_MOMENT_PROMPT_VERSION}
    assert result["evidence"]["quality_checks"]["penalties"] == {}


def test_zero_valid_widgets_hard_fail_and_missing_concepts_error() -> None:
    invalid = [{"has_concept": True, "widget": "softmax", "title": "Broken",
                "explanation": "Bad params.", "params": {"logits": [1.0]},
                "time": 10.0, "frame": "f_000010.jpg"}]
    judge = FakeJudge()
    result = quality.evaluate_video(VID, _artifacts(invalid), judge=judge)
    assert result["status"] == "ok"
    assert result["edu_meter"] == "1K"
    assert result["subscores"]["interactivity"] == 0
    assert result["evidence"]["hard_fail"] is True
    assert "no valid widgets" in result["evidence"]["hard_fail_reasons"]
    assert "widgets" not in result and result["evidence"]["judge"]["widgets"] == []
    assert judge.widget_calls == [] and judge.moment_calls == []

    missing = quality.evaluate_video(VID, _artifacts([]), judge=judge)
    assert missing["status"] == "error"
    assert missing["score"] is None and missing["edu_meter"] is None
    assert missing["subscores"] == {
        "correctness": 0, "interactivity": 0, "usefulness": 0, "coverage": 0}
    assert "missing concepts" in missing["evidence"]["error"]


def test_evaluate_text_only_moments_and_sample_limit() -> None:
    specs = [_spec("softmax", float(index * 10), f"W{index}") for index in range(15)]
    artifacts = _artifacts(specs, frames=[], frame_bytes={})
    judge = FakeJudge(correctness=85, usefulness=80)
    result = quality.evaluate_video(VID, artifacts, judge=judge, sample_limit=5)
    assert result["status"] == "ok"
    judged_indices = [entry["index"] for entry in result["evidence"]["judge"]["widgets"]]
    assert judged_indices == [0, 3, 7, 10, 14]
    assert len(judge.widget_calls) == 5
    assert all(call.frame is None for call in judge.widget_calls)
    assert judge.moment_calls[0].frames == []
    assert result["evidence"]["judge"]["moments"]["frames_used"] == 0
    assert "key-moment judge ran without frame images (text-only)" in result["warnings"]
    assert result["evidence"]["artifacts"]["frames"] == 0


def test_majority_low_correctness_hard_fails() -> None:
    specs = [
        _spec("softmax", 60.0, "A"),
        _spec("attention", 120.0, "B"),
        _spec("matrix_mul", 180.0, "C"),
    ]
    result = quality.evaluate_video(
        VID, _artifacts(specs), judge=FakeJudge(correctness=40, usefulness=90))
    assert result["status"] == "ok"
    assert result["score"] > 50
    assert result["edu_meter"] == "1K"
    assert result["evidence"]["hard_fail"] is True
    assert any("majority" in reason for reason in result["evidence"]["hard_fail_reasons"])

    not_majority = quality.evaluate_video(
        VID, _artifacts(specs),
        judge=FakeJudge(correctness=80, usefulness=85,
                        per_widget={"A": {"correctness": 40}}))
    assert not_majority["evidence"]["hard_fail"] is False


def test_premature_widget_is_penalized_but_taught_timing_is_not() -> None:
    judge = FakeJudge(correctness=85, usefulness=80)
    early = quality.evaluate_video(
        VID,
        _artifacts([_spec("softmax", 0.0, "Opening"), _spec("attention", 120.0, "Later")]),
        judge=judge)
    checks = early["evidence"]["quality_checks"]
    assert [entry["index"] for entry in checks["premature"]] == [0]
    assert checks["premature"][0]["reason"] == "below_min_time"
    assert checks["penalties"] == {"correctness": 8, "usefulness": 5}
    assert any("premature widget" in issue for issue in early["issues"])

    taught = quality.evaluate_video(
        VID,
        _artifacts([_spec("softmax", 60.0, "Opening"), _spec("attention", 120.0, "Later")]),
        judge=judge)
    assert taught["evidence"]["quality_checks"]["penalties"] == {}
    assert taught["subscores"]["correctness"] == 89
    assert early["subscores"]["correctness"] == 81
    assert early["subscores"]["usefulness"] == 75
    assert early["score"] < taught["score"]


def test_premature_penalty_is_capped() -> None:
    specs = [
        _spec("softmax", 0.0, "Softmax", logits=[1.0, 2.0, 3.0]),
        _spec("attention", 1.0, "Attention"),
        _spec("matrix_mul", 2.0, "Matrix"),
        _spec("function_plot", 0.5, "Plot"),
        _spec("spreadsheet", 1.5, "Sheet"),
        _spec("softmax", 2.5, "Logits", logits=[4.0, 5.0]),
    ]
    result = quality.evaluate_video(
        VID, _artifacts(specs), judge=FakeJudge(correctness=85, usefulness=80))
    checks = result["evidence"]["quality_checks"]
    assert len(checks["premature"]) == 6
    assert checks["duplicates"] == [] and checks["dead_controls"] == []
    assert checks["penalties"] == {"correctness": 24, "usefulness": 15}


def test_duplicate_widget_is_penalized() -> None:
    specs = [
        _spec("softmax", 60.0, "Softmax"),
        _spec("attention", 120.0, "Attention"),
        _spec("softmax", 180.0, "Softmax"),
    ]
    result = quality.evaluate_video(
        VID, _artifacts(specs), judge=FakeJudge(correctness=85, usefulness=80))
    checks = result["evidence"]["quality_checks"]
    assert [(entry["index"], entry["duplicate_of"]) for entry in checks["duplicates"]] == [(2, 0)]
    assert checks["penalties"] == {"correctness": 8, "usefulness": 8}
    assert any("duplicate widget" in issue for issue in result["issues"])
    assert result["subscores"]["correctness"] == 81
    assert result["subscores"]["usefulness"] == 72


def test_dead_control_is_penalized() -> None:
    dead = _spec("function_plot", 60.0, "Plot", expr="x*x",
                 explanation="This section explains the core concept: the rate control sets the count.",
                 sliders=[{"name": "rate", "min": 1.0, "max": 4.0, "value": 2.0}])
    result = quality.evaluate_video(VID, _artifacts([dead]),
                                    judge=FakeJudge(correctness=85, usefulness=80))
    checks = result["evidence"]["quality_checks"]
    assert [(entry["code"], entry["control"]) for entry in checks["dead_controls"]] == [
        ("unbound_control", "rate")]
    assert checks["penalties"] == {"correctness": 10}
    assert any("dead control" in issue for issue in result["issues"])

    live = _spec("function_plot", 60.0, "Plot", expr="rate*x*x",
                 explanation="This section explains the core concept: the rate control scales the curve.",
                 sliders=[{"name": "rate", "min": 1.0, "max": 4.0, "value": 2.0}])
    healthy = quality.evaluate_video(VID, _artifacts([live]),
                                     judge=FakeJudge(correctness=85, usefulness=80))
    assert healthy["evidence"]["quality_checks"]["dead_controls"] == []
    assert healthy["evidence"]["quality_checks"]["penalties"] == {}


def test_untitled_multicell_notebook_is_penalized() -> None:
    untitled = _spec("notebook", 60.0, "Notebook",
                     cells=["n = 2\nprint(n)", "print(n * n)"])
    result = quality.evaluate_video(VID, _artifacts([untitled]),
                                    judge=FakeJudge(correctness=85, usefulness=80))
    checks = result["evidence"]["quality_checks"]
    assert [(entry["cells"], entry["cell_titles"]) for entry in checks["untitled_cells"]] == [
        (2, None)]
    assert checks["penalties"] == {"usefulness": 4}
    assert any("untitled cells" in issue for issue in result["issues"])

    titled = _spec("notebook", 60.0, "Notebook", cells=["n = 2\nprint(n)", "print(n * n)"],
                   cell_titles=["Set the input", "Print the square"])
    healthy = quality.evaluate_video(VID, _artifacts([titled]),
                                     judge=FakeJudge(correctness=85, usefulness=80))
    assert healthy["evidence"]["quality_checks"]["untitled_cells"] == []
    assert healthy["evidence"]["quality_checks"]["penalties"] == {}


def test_bby_style_video_drops_out_of_the_top_band() -> None:
    cells = ["n_dims = 2", "print('attention with', n_dims, 'dimensions')"]
    sliders = [{"name": "n_dims", "min": 1.0, "max": 4.0, "value": 2.0}]
    specs = [
        _spec("notebook", 0.0, "Attention intro", cells=cells, sliders=sliders),
        _spec("notebook", 10.0, "Attention intro", cells=cells, sliders=sliders),
        _spec("softmax", 60.0, "Softmax"),
    ]
    result = quality.evaluate_video(
        VID, _artifacts(specs), judge=FakeJudge(correctness=85, usefulness=80))
    checks = result["evidence"]["quality_checks"]
    assert len(checks["premature"]) == 2
    assert len(checks["duplicates"]) == 1
    assert len(checks["dead_controls"]) == 2
    assert len(checks["untitled_cells"]) == 2
    assert checks["penalties"]["correctness"] > 0 and checks["penalties"]["usefulness"] > 0
    assert result["score"] < 80
    assert result["edu_meter"] != "8K"
    assert result["evidence"]["hard_fail"] is False


def test_coverage_f1_tolerance_and_filler_precision() -> None:
    moments = [quality.Moment(start=0.0, end=90.0, label="m1", reason="r", weight=2)]
    coverage = quality.compute_coverage([(0, 100.0), (1, 500.0)], moments, 45.0)
    assert coverage["covered"] == [True]
    assert coverage["recall"] == pytest.approx(1.0)
    assert coverage["precision"] == pytest.approx(0.5)
    assert coverage["f1"] == pytest.approx(2 * 1.0 * 0.5 / 1.5)
    assert coverage["coverage"] == pytest.approx(100 * 2 * 1.0 * 0.5 / 1.5)
    assert coverage["matches"] == [{
        "moment": 0, "widget_index": 0, "widget_time": 100.0,
        "label": "m1", "start": 0.0, "end": 90.0}]

    narrow = quality.compute_coverage(
        [(0, 150.0)], [quality.Moment(start=0.0, end=100.0, label="m", reason="r", weight=1)], 45.0)
    assert narrow["coverage"] == 0.0
    wide = quality.compute_coverage(
        [(0, 150.0)], [quality.Moment(start=0.0, end=100.0, label="m", reason="r", weight=1)], 50.0)
    assert wide["coverage"] == 100.0
    assert quality.compute_coverage([(0, 10.0)], [], 45.0)["coverage"] == 0.0
    assert quality.compute_coverage([], moments, 45.0)["coverage"] == 0.0


def test_sampling_is_deterministic_and_evenly_spaced() -> None:
    specs = [_spec("softmax", float((i * 37) % 200), f"W{i}") for i in range(20)]
    first = quality.sample_widget_indices(specs, list(range(20)), 12)
    second = quality.sample_widget_indices(specs, list(range(20)), 12)
    assert first == second
    assert len(first) == 12
    times = [specs[index]["time"] for index in first]
    assert times == sorted(times)
    all_times = sorted(spec["time"] for spec in specs)
    assert times[0] == all_times[0] and times[-1] == all_times[-1]
    tiny = [_spec("softmax", 30.0, "C"), _spec("softmax", 10.0, "A"), _spec("softmax", 20.0, "B")]
    assert quality.sample_widget_indices(tiny, [0, 1, 2], 12) == [1, 2, 0]


def test_opencode_judge_cache_repeatability_and_force(tmp_path: Path) -> None:
    content = json.dumps({"correctness": 88, "usefulness": 77,
                          "correctness_issues": ["ok"], "usefulness_issues": []})
    client = _FakeClient([_response(content), _response(content)])
    judge = quality.OpenCodeJudge(model="m", fallbacks=[], cache_dir=tmp_path, client=client)
    prompt = quality.WidgetPrompt(
        spec={"widget": "softmax", "title": "t", "explanation": "e",
              "params": {"logits": [1, 2]}, "time": 1.0},
        transcript="hello", frame=b"\xff\xd8\xffabc")
    first = judge.widget_verdict(prompt)
    assert first.cached is False and first.calls == 1
    assert first.correctness == 88 and first.usefulness == 77
    assert first.model == "fake-model"
    assert len(client.completions.calls) == 1
    second = judge.widget_verdict(prompt)
    assert second.cached is True and second.calls == 0
    assert second.correctness == 88 and second.model == first.model
    assert len(client.completions.calls) == 1
    assert len(list(tmp_path.glob("*.json"))) == 1
    forced = judge.widget_verdict(prompt, force=True)
    assert forced.cached is False and forced.calls == 1
    assert len(client.completions.calls) == 2
    assert client.completions.calls[0]["response_format"] == {"type": "json_object"}
    assert client.completions.calls[0]["model"] == "m"


def test_evaluate_repeatable_with_cached_verdicts(tmp_path: Path) -> None:
    specs = [_spec("softmax", 60.0, "A"), _spec("attention", 120.0, "B")]
    artifacts = _artifacts(specs)
    widget_json = json.dumps({"correctness": 90, "usefulness": 85,
                              "correctness_issues": [], "usefulness_issues": []})
    moments_json = json.dumps({"important_moments": [
        {"start": 50.0, "end": 130.0, "label": "core", "reason": "key", "weight": 2}]})
    responses = [_response(widget_json), _response(widget_json), _response(moments_json)] * 2
    client = _FakeClient(responses)
    judge = quality.OpenCodeJudge(model="m", fallbacks=[], cache_dir=tmp_path, client=client)

    first = quality.evaluate_video(VID, artifacts, judge=judge)
    assert first["status"] == "ok"
    assert first["judge_calls"] == 3
    assert len(client.completions.calls) == 3

    second = quality.evaluate_video(VID, artifacts, judge=judge)
    assert second["status"] == "ok"
    assert second["score"] == first["score"]
    assert second["subscores"] == first["subscores"]
    assert second["input_hash"] == first["input_hash"]
    assert second["judge_calls"] == 0
    assert len(client.completions.calls) == 3
    assert all(entry["cached"] for entry in second["evidence"]["judge"]["widgets"])
    assert second["evidence"]["judge"]["moments"]["cached"] is True

    forced = quality.evaluate_video(VID, artifacts, judge=judge, force=True)
    assert forced["status"] == "ok"
    assert forced["judge_calls"] == 3
    assert len(client.completions.calls) == 6
    assert not any(entry["cached"] for entry in forced["evidence"]["judge"]["widgets"])


def test_opencode_judge_fallback_on_error_and_invalid_json(tmp_path: Path) -> None:
    good = _response(
        json.dumps({"correctness": 91, "usefulness": 82,
                    "correctness_issues": [], "usefulness_issues": []}),
        model="fallback-model")
    client = _FakeClient([RuntimeError("503"), _response("not json"), good])
    judge = quality.OpenCodeJudge(model="primary", fallbacks=["fallback-1", "fallback-2"],
                                  cache_dir=tmp_path, client=client)
    verdict = judge.widget_verdict(quality.WidgetPrompt(spec={"widget": "softmax"}))
    assert verdict.model == "fallback-model"
    assert verdict.correctness == 91 and verdict.usefulness == 82
    assert verdict.calls == 3 and verdict.cached is False
    assert [call["model"] for call in client.completions.calls] == [
        "primary", "fallback-1", "fallback-2"]


def test_opencode_judge_all_fail_raises_and_clamps_moments(tmp_path: Path) -> None:
    failing = _FakeClient([RuntimeError("boom"), _response('{"correctness": "high"}')])
    judge = quality.OpenCodeJudge(model="primary", fallbacks=["fallback"],
                                  cache_dir=tmp_path, client=failing)
    with pytest.raises(quality.JudgeUnavailable) as caught:
        judge.widget_verdict(quality.WidgetPrompt(spec={"widget": "softmax"}))
    assert "primary" in str(caught.value) or "fallback" in str(caught.value)
    assert len(failing.completions.calls) == 2

    moments_content = json.dumps({"important_moments": [
        {"start": -5, "end": 150, "label": "L", "reason": "R", "weight": 9},
        {"start": 20, "end": 25, "label": "L2", "reason": "R2", "weight": 1},
    ]})
    client = _FakeClient([_response(moments_content),
                          _response(json.dumps({"important_moments": []}))])
    moment_judge = quality.OpenCodeJudge(model="m", fallbacks=[], cache_dir=tmp_path, client=client)
    verdict = moment_judge.moments_verdict(quality.MomentsPrompt(duration=100.0, transcript="hello"))
    assert len(verdict.moments) == 2
    assert verdict.moments[0].start == 0.0
    assert verdict.moments[0].end == 100.0
    assert verdict.moments[0].weight == 3
    empty = moment_judge.moments_verdict(quality.MomentsPrompt(duration=50.0, transcript="other"))
    assert empty.moments == [] and empty.calls == 1


def test_judge_model_config_and_refuses_without_opencode_key(monkeypatch: pytest.MonkeyPatch,
                                                             tmp_path: Path) -> None:
    for name in ("EDU_METER_JUDGE_MODEL", "EDU_METER_FALLBACK_MODELS",
                 "OPENCODE_API_KEY", "OPENCODE_API_KEY_SHARED"):
        monkeypatch.delenv(name, raising=False)
    assert quality.judge_models() == ["deepseek-v4.1-flash", "glm-5.3-flash"]
    monkeypatch.setenv("EDU_METER_JUDGE_MODEL", "primary")
    monkeypatch.setenv("EDU_METER_FALLBACK_MODELS", "fb1, fb2")
    assert quality.judge_models() == ["primary", "fb1", "fb2"]
    monkeypatch.delenv("EDU_METER_JUDGE_MODEL")
    monkeypatch.delenv("EDU_METER_FALLBACK_MODELS")
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-paid")
    judge = quality.OpenCodeJudge(model="glm-5.3-flash", fallbacks=[], cache_dir=tmp_path)
    with pytest.raises(quality.JudgeUnavailable):
        judge.widget_verdict(quality.WidgetPrompt(spec={"widget": "softmax"}))


def test_judge_client_uses_opencode_go_config(monkeypatch: pytest.MonkeyPatch,
                                              tmp_path: Path) -> None:
    captured: dict[str, Any] = {}

    class FakeOpenAI:
        def __init__(self, **kwargs: Any) -> None:
            captured.update(kwargs)

    monkeypatch.setattr(quality, "OpenAI", FakeOpenAI)
    monkeypatch.setenv("OPENCODE_API_KEY_SHARED", "oc_sk_shared")
    monkeypatch.delenv("OPENCODE_API_KEY", raising=False)
    monkeypatch.delenv("EDU_METER_JUDGE_BASE_URL", raising=False)
    monkeypatch.delenv("EDU_METER_JUDGE_TIMEOUT_S", raising=False)
    judge = quality.OpenCodeJudge(model="glm-5.3-flash", fallbacks=[], cache_dir=tmp_path)
    client = judge._client()
    assert isinstance(client, FakeOpenAI)
    assert captured["base_url"] == "https://opencode.ai/inference/go/openai/v1"
    assert captured["api_key"] == "oc_sk_shared"
    assert captured["max_retries"] == 0
    assert captured["timeout"] == 90.0
    assert captured["default_headers"] == {"x-opencode-session": "8kedu-edu-meter"}


def test_load_artifacts_local_files_and_missing_warnings(tmp_path: Path) -> None:
    video_dir = tmp_path / VID
    (video_dir / "frames").mkdir(parents=True)
    specs = [_spec("softmax", 12.0, "Softmax", frame="f_000012.jpg")]
    (video_dir / "concepts.json").write_text(json.dumps(specs))
    (video_dir / "frames.json").write_text(json.dumps([
        {"time": 12.0, "file": "f_000012.jpg"},
        {"time": 24.0, "file": "f_000024.jpg"},
    ]))
    (video_dir / "frames" / "f_000012.jpg").write_bytes(b"jpeg-12")
    (video_dir / "transcript.json").write_text(json.dumps([
        {"start": 10.0, "end": 15.0, "text": "softmax explanation"}]))
    (video_dir / "chapters.json").write_text(json.dumps([
        {"start": 0.0, "end": 30.0, "title": "Intro"}]))
    (video_dir / "metadata.json").write_text(json.dumps({"duration": 300.0, "title": "Lecture"}))

    artifacts = quality.load_artifacts(VID, data_dir=tmp_path, allow_db=False, allow_remote=False)
    assert artifacts.concepts_source == "local"
    assert artifacts.specs[0]["title"] == "Softmax"
    assert artifacts.frames_source == "local" and len(artifacts.frames) == 2
    assert artifacts.frame_bytes == {"f_000012.jpg": b"jpeg-12"}
    assert artifacts.duration == 300.0 and artifacts.title == "Lecture"
    assert artifacts.transcript[0]["text"] == "softmax explanation"
    assert artifacts.chapters[0]["title"] == "Intro"
    assert any("1 frame image(s) unavailable" in warning for warning in artifacts.warnings)
    assert not any("transcript unavailable" in warning for warning in artifacts.warnings)

    missing = quality.load_artifacts(
        VID, data_dir=tmp_path / "empty", allow_db=False, allow_remote=False)
    assert missing.specs == [] and missing.frames == []
    assert missing.transcript == [] and missing.frame_bytes == {}
    assert missing.duration is None
    joined = " ".join(missing.warnings)
    for expected in ("concepts unavailable", "frames manifest unavailable",
                     "no frame images", "transcript unavailable", "duration unknown"):
        assert expected in joined
    with pytest.raises(ValueError):
        quality.load_artifacts("bad-id", data_dir=tmp_path, allow_db=False, allow_remote=False)


def test_load_artifacts_db_fallback_fills_missing_time_and_frame(
        monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    def fake_db_rows(query: str, params: tuple[Any, ...]) -> list[Any]:
        if "from concepts" in query:
            return [{"spec": {"has_concept": True, "widget": "softmax",
                              "title": "T", "explanation": "E",
                              "params": {"logits": [1.0, 2.0]}}, "t_s": 42.0}]
        if "from frames" in query:
            return [(42.0, f"{VID}/f_000042.jpg")]
        if "from transcripts" in query:
            return [{"cues": [{"start": 0.0, "end": 50.0, "text": "hello"}]}]
        if "from videos" in query:
            return [{"duration_s": 90.0, "title": "DB Title",
                     "chapters": [{"start": 0.0, "end": 50.0, "title": "C"}]}]
        return []

    monkeypatch.setattr(quality, "_db_rows", fake_db_rows)
    artifacts = quality.load_artifacts(VID, data_dir=tmp_path, allow_db=True, allow_remote=False)
    assert artifacts.concepts_source == "db" and artifacts.frames_source == "db"
    assert artifacts.specs[0]["time"] == 42.0
    assert artifacts.specs[0]["frame"] == "f_000042.jpg"
    assert artifacts.transcript_source == "db" and artifacts.chapters_source == "db"
    assert artifacts.duration == 50.0
    assert not any("transcript unavailable" in warning for warning in artifacts.warnings)


def test_evaluate_reports_judge_unavailable_without_grade() -> None:
    artifacts = _artifacts([_spec("softmax", 60.0, "A")])
    result = quality.evaluate_video(VID, artifacts, judge=FakeJudge(fail="widget"))
    assert result["status"] == "judge_unavailable"
    assert result["score"] is None and result["edu_meter"] is None
    assert result["subscores"] == {
        "correctness": 0, "interactivity": 0, "usefulness": 0, "coverage": 0}
    assert "widget judge down" in result["evidence"]["error"]
    assert any("judge unavailable" in issue for issue in result["issues"])

    moments_fail = quality.evaluate_video(VID, artifacts, judge=FakeJudge(fail="moments"))
    assert moments_fail["status"] == "judge_unavailable"
    assert moments_fail["edu_meter"] is None and moments_fail["judge_calls"] == 1


class _FakeCursor:
    def __init__(self, log: list[tuple[str, tuple[Any, ...]]]) -> None:
        self.log = log

    def __enter__(self) -> _FakeCursor:
        return self

    def __exit__(self, *exc: Any) -> bool:
        return False

    def execute(self, sql: str, params: tuple[Any, ...]) -> None:
        self.log.append((sql, params))


class _FakeConn:
    def __init__(self) -> None:
        self.log: list[tuple[str, tuple[Any, ...]]] = []
        self.commits = 0

    def __enter__(self) -> _FakeConn:
        return self

    def __exit__(self, *exc: Any) -> bool:
        return False

    def cursor(self) -> _FakeCursor:
        return _FakeCursor(self.log)

    def commit(self) -> None:
        self.commits += 1


def test_save_eval_db_upserts_columns_and_skips_without_url(
        monkeypatch: pytest.MonkeyPatch) -> None:
    result = {
        "vid": VID, "rubric_version": quality.RUBRIC_VERSION, "status": "ok",
        "score": 85, "edu_meter": "8K",
        "subscores": {"correctness": 83, "interactivity": 92,
                      "usefulness": 73, "coverage": 100},
        "important_moments": [], "widgets": {"total": 1, "valid": 1},
        "evidence": {"ok": True}, "strengths": ["good"], "issues": ["minor"],
        "input_hash": "abc", "judge_model": "m", "runtime_ms": 12,
        "created_at": "2026-01-01T00:00:00+00:00",
    }
    monkeypatch.delenv("SUPABASE_DB_URL", raising=False)
    monkeypatch.setattr(quality.db, "load_env", lambda: None)

    def refuse() -> Any:
        raise AssertionError("should not connect without SUPABASE_DB_URL")

    monkeypatch.setattr(quality.db, "conn", refuse)
    assert quality.save_eval_db(result) is False

    conn = _FakeConn()
    assert quality.save_eval_db(result, conn=conn) is True
    assert conn.commits == 1
    sql, params = conn.log[0]
    assert "insert into public.video_evals" in sql
    assert "on conflict (vid, rubric_version) do update" in sql
    for column in ("vid", "rubric_version", "status", "score", "edu_meter",
                   "subscores", "evidence", "input_hash", "judge_model",
                   "runtime_ms", "created_at"):
        assert column in sql
    for removed in ("important_moments", "widgets", "strengths", "issues"):
        assert removed not in sql
    assert len(params) == 11
    assert params[0] == VID and params[2] == "ok"
    assert isinstance(params[5], psycopg2.extras.Json)
    assert isinstance(params[6], psycopg2.extras.Json)
    assert params[6].adapted == {"ok": True}

    db_conn = _FakeConn()
    monkeypatch.setenv("SUPABASE_DB_URL", "postgresql://user:pass@localhost/db")
    monkeypatch.setattr(quality.db, "conn", lambda: db_conn)
    assert quality.save_eval_db(result) is True
    assert db_conn.commits == 1


def test_cli_score_and_run_with_fake_judge(monkeypatch: pytest.MonkeyPatch,
                                           tmp_path: Path,
                                           capsys: pytest.CaptureFixture[str]) -> None:
    specs = [_spec("softmax", 60.0, "A"), _spec("attention", 120.0, "B")]
    artifacts = _artifacts(specs)
    monkeypatch.setattr(quality, "load_artifacts", lambda video_id, **kwargs: artifacts)
    monkeypatch.setattr(quality, "default_judge",
                        lambda cache_dir=None: FakeJudge(correctness=90, usefulness=85))
    monkeypatch.setattr(quality.db, "load_env", lambda: None)
    monkeypatch.setattr(quality, "RUNS_DIR", tmp_path / "runs")
    monkeypatch.setattr(quality, "CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(quality, "EVALS_DIR", tmp_path / "evals")
    monkeypatch.setattr(quality, "DEV_SET_PATH", tmp_path / "evals" / "dev-set.json")
    monkeypatch.setattr(quality, "DATA_DIR", tmp_path / "data")
    events: list[dict[str, Any]] = []
    monkeypatch.setattr(quality.db, "log_usage_event", lambda payload: events.append(payload))

    assert quality.main(["score", "--video", VID]) == 0
    score_payload = json.loads(capsys.readouterr().out)
    assert score_payload["vid"] == VID and score_payload["status"] == "ok"
    assert json.loads((tmp_path / "data" / VID / "eval.json").read_text()) == score_payload

    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps([VID]))
    out = tmp_path / "out.json"
    report = tmp_path / "report.md"
    assert quality.main(["run", "--manifest", str(manifest),
                         "--out", str(out), "--report", str(report)]) == 0
    printed = capsys.readouterr().out
    assert VID in printed and "histogram" in printed
    aggregate = json.loads(out.read_text())
    assert aggregate["summary"]["count"] == 1
    assert aggregate["results"][0]["status"] == "ok"
    run_events = [event for event in events if event["kind"] == "eval_run"]
    assert len(run_events) >= 2
    assert run_events[-1]["video_id"] == VID
    assert VID in report.read_text()
    run_file = tmp_path / "runs" / quality.RUBRIC_VERSION / f"{VID}.json"
    assert run_file.is_file()

    def skip_load(video_id: str, **kwargs: Any) -> quality.Artifacts:
        raise AssertionError("resume should skip existing ok run")

    monkeypatch.setattr(quality, "load_artifacts", skip_load)
    assert quality.main(["run", "--manifest", str(manifest), "--resume",
                         "--out", str(out), "--report", str(report)]) == 0
    resumed = json.loads(out.read_text())
    assert resumed["results"][0]["score"] == aggregate["results"][0]["score"]


def _local_video(root: Path, vid: str = VID,
                 specs: list[dict[str, Any]] | None = None) -> Path:
    directory = root / vid
    directory.mkdir(parents=True, exist_ok=True)
    items = specs if specs is not None else [
        _spec("softmax", 60.0, "A"), _spec("attention", 120.0, "B")]
    (directory / "concepts.json").write_text(json.dumps(items))
    frames = [{"time": float(spec["time"]), "file": spec["frame"]}
              for spec in items if isinstance(spec.get("frame"), str)]
    (directory / "frames.json").write_text(json.dumps(frames))
    (directory / "frames").mkdir(exist_ok=True)
    for frame in frames:
        (directory / "frames" / str(frame["file"])).write_bytes(b"\xff\xd8jpeg")
    (directory / "transcript.json").write_text(json.dumps([
        dict(cue) for cue in DEFAULT_CUES]))
    (directory / "metadata.json").write_text(json.dumps({
        "duration": 600.0, "title": "Lecture"}))
    return directory


def test_score_video_writes_eval_db_row_and_usage_event(
        monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    data = tmp_path / "data"
    _local_video(data)
    saved: list[dict[str, Any]] = []
    events: list[dict[str, Any]] = []
    monkeypatch.setattr(
        quality, "default_judge",
        lambda cache_dir=None: FakeJudge(correctness=90, usefulness=85))
    monkeypatch.setattr(quality, "save_eval_db", lambda result: saved.append(result) or True)
    monkeypatch.setattr(quality.db, "log_usage_event", lambda payload: events.append(payload))

    result = quality.score_video(
        VID, data_dir=data, cache_dir=tmp_path / "cache",
        allow_db=False, allow_remote=False)
    assert result["status"] == "ok" and result["score"] is not None
    stored = json.loads((data / VID / "eval.json").read_text())
    assert stored == result
    assert saved == [result]

    event = events[-1]
    assert event["kind"] == "eval_run" and event["video_id"] == VID
    assert event["status"] == "ok" and event["model"] == "fake-judge"
    assert event["provider"] and event["cost_usd"] > 0
    metadata = event["metadata"]
    assert metadata["rubric_version"] == quality.RUBRIC_VERSION
    assert metadata["score"] == result["score"]
    assert metadata["edu_meter"] == result["edu_meter"]
    assert metadata["judge_calls"] == result["judge_calls"]
    assert metadata["usage"]["total_tokens"] > 0
    assert isinstance(metadata["warnings"], list)


def test_score_video_judge_unavailable_writes_explicit_status_and_logs(
        monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    data = tmp_path / "data"
    _local_video(data)
    saved: list[dict[str, Any]] = []
    events: list[dict[str, Any]] = []
    monkeypatch.setattr(
        quality, "default_judge", lambda cache_dir=None: FakeJudge(fail="widget"))
    monkeypatch.setattr(quality, "save_eval_db", lambda result: saved.append(result) or True)
    monkeypatch.setattr(quality.db, "log_usage_event", lambda payload: events.append(payload))

    result = quality.score_video(
        VID, data_dir=data, allow_db=False, allow_remote=False)
    assert result["status"] == "judge_unavailable"
    assert result["score"] is None and result["edu_meter"] is None
    stored = json.loads((data / VID / "eval.json").read_text())
    assert stored["status"] == "judge_unavailable" and stored["score"] is None
    assert saved and saved[0]["status"] == "judge_unavailable"
    assert events[-1]["status"] == "judge_unavailable"
    assert events[-1]["metadata"]["score"] is None
    assert not quality.is_fresh_eval(VID, data_dir=data)


def test_score_video_survives_db_and_usage_failures(
        monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    data = tmp_path / "data"
    _local_video(data)
    monkeypatch.setattr(
        quality, "default_judge",
        lambda cache_dir=None: FakeJudge(correctness=90, usefulness=85))

    def boom(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("db down")

    monkeypatch.setattr(quality, "save_eval_db", boom)
    monkeypatch.setattr(quality.db, "log_usage_event", boom)
    result = quality.score_video(
        VID, data_dir=data, allow_db=False, allow_remote=False)
    assert result["status"] == "ok"
    assert (data / VID / "eval.json").is_file()
    assert any("db save failed" in warning for warning in result["warnings"])


def test_is_fresh_eval_checks_rubric_status_and_score(tmp_path: Path) -> None:
    directory = tmp_path / VID
    directory.mkdir()
    path = directory / "eval.json"

    def put(**overrides: Any) -> None:
        payload: dict[str, Any] = {
            "vid": VID, "rubric_version": quality.RUBRIC_VERSION,
            "status": "ok", "score": 80,
        }
        payload.update(overrides)
        path.write_text(json.dumps(payload))

    put()
    assert quality.is_fresh_eval(VID, data_dir=tmp_path)
    put(rubric_version="old")
    assert not quality.is_fresh_eval(VID, data_dir=tmp_path)
    put(status="judge_unavailable", score=None)
    assert not quality.is_fresh_eval(VID, data_dir=tmp_path)
    put(score=None)
    assert not quality.is_fresh_eval(VID, data_dir=tmp_path)
    path.unlink()
    assert not quality.is_fresh_eval(VID, data_dir=tmp_path)


def test_write_eval_is_atomic_and_cleans_temp(
        monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    path = quality.write_eval(VID, {"vid": VID, "score": 1}, data_dir=tmp_path)
    quality.write_eval(VID, {"vid": VID, "score": 2}, data_dir=tmp_path)
    assert json.loads(path.read_text()) == {"vid": VID, "score": 2}
    assert [item.name for item in path.parent.iterdir()] == ["eval.json"]
    original = path.read_text()

    def fail_replace(*args: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(quality.os, "replace", fail_replace)
    with pytest.raises(OSError):
        quality.write_eval(VID, {"vid": VID, "score": 3}, data_dir=tmp_path)
    assert path.read_text() == original
    assert [item.name for item in path.parent.iterdir()] == ["eval.json"]


def test_slider_only_control_monotony_is_penalized() -> None:
    def slide_spec(time: float, title: str) -> dict[str, Any]:
        return _spec("notebook", time, title, cells=["print(rate * 2)"],
                     sliders=[{"name": "rate", "min": 1.0, "max": 5.0, "value": 2.0}])
    specs = [
        slide_spec(60.0, "Rate one"),
        slide_spec(120.0, "Rate two"),
        slide_spec(180.0, "Rate three"),
    ]
    result = quality.evaluate_video(VID, _artifacts(specs),
                                    judge=FakeJudge(correctness=85, usefulness=80))
    checks = result["evidence"]["quality_checks"]
    assert [entry["index"] for entry in checks["control_monotony"]] == [1, 2]
    assert checks["penalties"].get("usefulness", 0) >= 6
    assert any("control monotony" in issue for issue in result["issues"])


def test_html_slider_notebooks_count_as_slider_monotony() -> None:
    def html_slider(time: float, title: str) -> dict[str, Any]:
        return _spec(
            "notebook", time, title,
            cells=["display_html('<input type=\"range\"><button onclick=\"this.textContent=1\">go</button>')"],
            sliders=[])
    specs = [html_slider(60.0, "A"), html_slider(120.0, "B")]
    result = quality.evaluate_video(VID, _artifacts(specs),
                                    judge=FakeJudge(correctness=85, usefulness=80))
    checks = result["evidence"]["quality_checks"]
    assert [entry["index"] for entry in checks["control_monotony"]] == [1]
    assert quality.interactivity_score(specs[0]) == 80
