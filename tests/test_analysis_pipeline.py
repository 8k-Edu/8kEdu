import json
import sys
from pathlib import Path
from typing import Any

import pytest

import analyze

from agent import analysis_pipeline as pipeline
from agent import quality, widget_checks
from agent.contracts import FRAME_TIME_TOLERANCE_S


VID = "vidTEST1234"

CUE_WELCOME = {"start": 0.0, "end": 4.0, "text": "Welcome to the lecture on rates."}
CUE_GROWTH = {"start": 8.0, "end": 18.0, "text": "We watch how the numbers grow over time."}
CUE_RATE = {"start": 22.0, "end": 35.0, "text": "The formula multiplies the rate by two."}
CUE_SOFTMAX = {
    "start": 120.0, "end": 135.0,
    "text": "Next softmax turns the logits into a probability."}
CUE_MATRIX = {
    "start": 220.0, "end": 235.0,
    "text": "The matrix product combines rows and columns."}

RATE_CLAIM = "The lecture formula multiplies the rate by two."
RATE_COMPLETION_S = 35.0
DEFAULT_TRANSCRIPT = [CUE_WELCOME, CUE_GROWTH, CUE_RATE, CUE_SOFTMAX, CUE_MATRIX]
DEFAULT_FRAME_TIME = 45.0


def _video(base: Path, *, transcript: bool = True, frame_times: list[float] | None = None,
           vid: str = VID, cues: list[dict[str, Any]] | None = None) -> Path:
    directory = base / vid
    (directory / "frames").mkdir(parents=True)
    if transcript:
        (directory / "transcript.json").write_text(
            json.dumps(cues if cues is not None else DEFAULT_TRANSCRIPT))
    (directory / "metadata.json").write_text(json.dumps({"duration": 400.0}))
    times = frame_times if frame_times is not None else [DEFAULT_FRAME_TIME]
    frames: list[dict[str, Any]] = []
    for index, time_value in enumerate(times):
        name = f"f_{int(time_value):06d}.jpg"
        (directory / "frames" / name).write_bytes(b"\xff\xd8\xff\xd9")
        frames.append({"time": time_value, "file": name})
    (directory / "frames.json").write_text(json.dumps(frames))
    return directory


def _notebook_spec(title: str = "Rate", cells: str | None = None,
                   sliders: list[dict[str, Any]] | None = None,
                   explanation: str = RATE_CLAIM) -> dict[str, Any]:
    return {
        "has_concept": True,
        "widget": "notebook",
        "title": title,
        "explanation": explanation,
        "params": {
            "cells": [cells if cells is not None else "print(rate * 2)"],
            "sliders": sliders if sliders is not None else [
                {"name": "rate", "min": 1.0, "max": 5.0, "value": 2.0}],
        },
    }


def _function_spec(title: str = "Matrix plot") -> dict[str, Any]:
    return {
        "has_concept": True,
        "widget": "function_plot",
        "title": title,
        "explanation": "The matrix product combines rows and columns.",
        "params": {
            "expr": "rate * x + 1",
            "sliders": [{"name": "rate", "min": 1.0, "max": 5.0, "value": 2.0}],
        },
    }


def _softmax_spec(title: str = "Softmax") -> dict[str, Any]:
    return {
        "has_concept": True,
        "widget": "softmax",
        "title": title,
        "explanation": "The lecture softmax turns logits into a probability.",
        "params": {"logits": [1.0, 2.0], "temperature": 1.0},
    }


def _matrix_spec(title: str = "Matrix rate") -> dict[str, Any]:
    return {
        "has_concept": True,
        "widget": "matrix_mul",
        "title": title,
        "explanation": "The matrix product combines rows and columns.",
        "params": {"a": [[1.0, 2.0]], "b": [[2.0], [1.0]]},
    }


def _no_concept(frame: str) -> dict[str, Any]:
    return {"has_concept": False, "widget": "none", "title": "", "explanation": "",
            "params": {}, "time": 0, "frame": frame}


class FakeBackend:
    def __init__(self, responder: Any) -> None:
        self.responder = responder
        self.calls: list[dict[str, Any]] = []
        self.call_count = 0
        self.model_name = "fake"

    def ask(self, frame: Path, context: str, max_px: int | None = None,
            system: str | None = None) -> str:
        self.call_count += 1
        call = {
            "frame": Path(frame).name,
            "context": context,
            "system": system or "",
            "number": self.call_count,
        }
        self.calls.append(call)
        result = self.responder(call)
        if isinstance(result, str):
            return result
        return json.dumps(result)


class FakeJudge:
    models = ["fake-judge"]

    def __init__(self, *, correctness: int = 90, usefulness: int = 85,
                 moments: list[quality.Moment] | None = None,
                 fail: bool = False,
                 title_scores: dict[str, tuple[int, int]] | None = None) -> None:
        self.correctness = correctness
        self.usefulness = usefulness
        self.moments = moments if moments is not None else [
            quality.Moment(start=0.0, end=400.0, label="core", reason="main", weight=2)]
        self.fail = fail
        self.title_scores = title_scores or {}
        self.widget_calls = 0
        self.moment_calls = 0

    def widget_verdict(self, prompt: quality.WidgetPrompt, *,
                        force: bool = False) -> quality.WidgetVerdict:
        self.widget_calls += 1
        if self.fail:
            raise quality.JudgeUnavailable("judge down")
        scores = self.title_scores.get(str(prompt.spec.get("title")))
        if scores is not None:
            correctness, usefulness = scores
        else:
            correctness, usefulness = self.correctness, self.usefulness
        issues = [] if correctness >= 70 else ["formula does not match the lecture"]
        return quality.WidgetVerdict(
            correctness=correctness, usefulness=usefulness,
            correctness_issues=issues, usefulness_issues=[],
            model="fake-judge", usage={"total_tokens": 5}, calls=1)

    def moments_verdict(self, prompt: quality.MomentsPrompt, *,
                        force: bool = False) -> quality.MomentsVerdict:
        self.moment_calls += 1
        if self.fail:
            raise quality.JudgeUnavailable("judge down")
        return quality.MomentsVerdict(
            moments=list(self.moments), model="fake-judge",
            usage={"total_tokens": 5}, calls=1)


@pytest.fixture
def pipeline_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KEDU_ANALYSIS_MIN_WIDGETS", "1")
    monkeypatch.setenv("KEDU_ANALYSIS_REPAIR_ROUNDS", "2")
    monkeypatch.setenv("KEDU_ANALYSIS_JUDGE_REPAIR_ROUNDS", "0")
    monkeypatch.setenv("KEDU_ANALYSIS_TARGET_SCORE", "70")


def test_inputs_invalid_missing_transcript_is_visible(
    pipeline_env: None, tmp_path: Path) -> None:
    _video(tmp_path, transcript=False)
    backend = FakeBackend(lambda call: _softmax_spec())
    result = pipeline.run_analysis_pipeline(
        VID, data_dir=tmp_path, backend=backend, judge=FakeJudge())
    assert result["ok"] is False
    assert result["status"] == "inputs_invalid"
    assert "missing_transcript" in result["report"]["input_readiness"]["error_codes"]
    assert backend.call_count == 0
    report_path = tmp_path / VID / "analysis_report.json"
    assert report_path.is_file()
    assert json.loads(report_path.read_text())["status"] == "inputs_invalid"


def test_deterministic_repair_to_valid_persists_report_and_schema(
    pipeline_env: None, tmp_path: Path) -> None:
    directory = _video(tmp_path)
    bad = _notebook_spec(cells="print(rate * 0)")
    good = _notebook_spec(cells="print(rate * 2)")

    def respond(call: dict[str, Any]) -> dict[str, Any] | str:
        if "unbound_control" in call["context"]:
            return good
        return bad

    backend = FakeBackend(respond)
    judge = FakeJudge()
    result = pipeline.run_analysis_pipeline(
        VID, data_dir=tmp_path, backend=backend, judge=judge)
    assert result["ok"] is True
    assert result["status"] == "ok"
    assert len(result["specs"]) == 1
    assert result["specs"][0]["schema_version"] == pipeline.SCHEMA_VERSION
    assert result["specs"][0]["time"] == 37.0
    assert result["specs"][0]["frame"] == "f_000045.jpg"
    assert any(item["stage"] == "deterministic" and item["accepted"]
               for item in result["repair_attempts"])
    report = json.loads((directory / "analysis_report.json").read_text())
    assert report["contract_version"] == pipeline.SCHEMA_VERSION
    assert report["prompt_version"] == analyze.PROMPT_VERSION
    assert len(report["prompt_hash"]) == 12
    assert report["input_readiness"]["ok"] is True
    assert report["counts"]["repaired"] == 1
    assert report["judge"]["status"] == "ok"
    assert "system_prompt" not in report
    assert "You turn lecture stills" not in json.dumps(report)
    concepts = json.loads((directory / "concepts.json").read_text())
    assert concepts == result["specs"]
    eval_payload = json.loads((directory / "eval.json").read_text())
    assert eval_payload["status"] == "ok"


def test_exhausted_deterministic_retries_drop_invalid_spec(
    monkeypatch: pytest.MonkeyPatch, pipeline_env: None, tmp_path: Path) -> None:
    monkeypatch.setenv("KEDU_ANALYSIS_MIN_WIDGETS", "1")
    monkeypatch.setenv("KEDU_ANALYSIS_REPAIR_ROUNDS", "2")
    directory = _video(tmp_path)
    backend = FakeBackend(lambda call: _notebook_spec(cells="print(rate * 0)"))
    result = pipeline.run_analysis_pipeline(
        VID, data_dir=tmp_path, backend=backend, judge=FakeJudge())
    assert result["ok"] is False
    assert result["status"] == "below_minimum"
    assert result["specs"] == []
    assert backend.call_count == 3
    assert len(result["repair_attempts"]) == 2
    assert result["report"]["dropped"]
    dropped_codes = {
        item["code"] for item in result["report"]["dropped"][0]["diagnostics"]}
    assert "unbound_control" in dropped_codes
    assert json.loads((directory / "concepts.json").read_text()) == []


def test_minimum_widgets_expansion_pass_reaches_minimum(
    monkeypatch: pytest.MonkeyPatch, pipeline_env: None, tmp_path: Path) -> None:
    monkeypatch.setenv("KEDU_ANALYSIS_MIN_WIDGETS", "3")
    _video(tmp_path, frame_times=[45.0, 145.0, 245.0, 345.0])

    def respond(call: dict[str, Any]) -> dict[str, Any]:
        if "EXPANSION REQUEST" in call["context"]:
            if call["frame"] == "f_000145.jpg":
                return _softmax_spec("Softmax logits")
            if call["frame"] == "f_000245.jpg":
                return _matrix_spec("Matrix product")
            return _no_concept(call["frame"])
        if call["frame"] == "f_000045.jpg":
            return _notebook_spec()
        return _no_concept(call["frame"])

    result = pipeline.run_analysis_pipeline(
        VID, data_dir=tmp_path, backend=FakeBackend(respond), judge=FakeJudge())
    assert result["ok"] is True
    assert len(result["specs"]) == 3
    assert result["minimum_widgets"] == {"required": 3, "found": 3, "met": True}
    accepted = [item for item in result["repair_attempts"]
                if item["stage"] == "expansion" and item["accepted"]]
    assert len(accepted) == 2
    assert result["report"]["counts"]["expanded"] == 2


def test_judge_repair_round_sends_feedback_and_rescores(
    monkeypatch: pytest.MonkeyPatch, pipeline_env: None, tmp_path: Path) -> None:
    monkeypatch.setenv("KEDU_ANALYSIS_JUDGE_REPAIR_ROUNDS", "2")
    _video(tmp_path)

    def respond(call: dict[str, Any]) -> dict[str, Any]:
        if "judge_feedback" in call["context"] or "JUDGE REPAIR MODE" in call["system"]:
            return _notebook_spec(title="Good", cells="print(rate * 2)")
        return _notebook_spec(title="Bad", cells="print(rate * 2)")

    backend = FakeBackend(respond)
    judge = FakeJudge(title_scores={"Bad": (40, 40), "Good": (90, 85)})
    result = pipeline.run_analysis_pipeline(
        VID, data_dir=tmp_path, backend=backend, judge=judge)
    assert result["ok"] is True
    assert result["specs"][0]["title"] == "Good"
    assert result["report"]["judge"]["score"] >= 80
    assert len(result["judge_attempts"]) == 2
    assert result["judge_attempts"][0]["repair_changed"] is True
    assert any(item["stage"] == "judge" and item["accepted"]
               for item in result["repair_attempts"])
    feedback_calls = [call for call in backend.calls
                      if "judge_feedback" in call["context"]]
    assert feedback_calls
    assert "formula does not match the lecture" in feedback_calls[0]["context"]


def test_judge_repair_is_bounded_when_score_stays_low(
    monkeypatch: pytest.MonkeyPatch, pipeline_env: None, tmp_path: Path) -> None:
    monkeypatch.setenv("KEDU_ANALYSIS_JUDGE_REPAIR_ROUNDS", "1")
    _video(tmp_path, frame_times=[145.0])
    counter = {"n": 0}

    def respond(call: dict[str, Any]) -> dict[str, Any]:
        counter["n"] += 1
        return _softmax_spec(f"Attempt {counter['n']}")

    judge = FakeJudge(correctness=40, usefulness=30)
    result = pipeline.run_analysis_pipeline(
        VID, data_dir=tmp_path, backend=FakeBackend(respond), judge=judge)
    assert len(result["judge_attempts"]) == 2
    assert result["judge_attempts"][0]["repair_changed"] is True
    assert result["judge_attempts"][1]["score"] < 70
    assert result["report"]["final_score"] == result["judge_attempts"][1]["score"]


def test_judge_unavailable_is_explicit_and_visible(
    pipeline_env: None, tmp_path: Path) -> None:
    directory = _video(tmp_path)
    backend = FakeBackend(lambda call: _notebook_spec())
    result = pipeline.run_analysis_pipeline(
        VID, data_dir=tmp_path, backend=backend, judge=FakeJudge(fail=True))
    assert result["ok"] is False
    assert result["status"] == "judge_unavailable"
    assert result["report"]["judge"]["status"] == "judge_unavailable"
    eval_payload = json.loads((directory / "eval.json").read_text())
    assert eval_payload["status"] == "judge_unavailable"
    assert backend.call_count == 1


def test_missed_important_moment_triggers_repair_widget(
    monkeypatch: pytest.MonkeyPatch, pipeline_env: None, tmp_path: Path) -> None:
    monkeypatch.setenv("KEDU_ANALYSIS_JUDGE_REPAIR_ROUNDS", "1")
    _video(tmp_path, frame_times=[45.0, 245.0])

    def respond(call: dict[str, Any]) -> dict[str, Any]:
        if call["frame"] == "f_000045.jpg" and "missed_moment" not in call["context"]:
            return _notebook_spec()
        if call["frame"] == "f_000245.jpg" and "missed_moment" in call["context"]:
            return _function_spec("Closing plot")
        return _no_concept(call["frame"])

    judge = FakeJudge(
        moments=[quality.Moment(start=245.0, end=260.0, label="closing",
                                reason="core closing example", weight=3)])
    result = pipeline.run_analysis_pipeline(
        VID, data_dir=tmp_path, backend=FakeBackend(respond), judge=judge)
    assert result["ok"] is True
    assert len(result["specs"]) == 2
    assert any(item["stage"] == "judge_moment" and item["accepted"]
               for item in result["repair_attempts"])
    assert result["judge_attempts"][0]["repair_changed"] is True


def test_batch_runner_returns_structured_results(
    monkeypatch: pytest.MonkeyPatch, pipeline_env: None, tmp_path: Path) -> None:
    _video(tmp_path, vid="vidGOOD1234", frame_times=[145.0])
    _video(tmp_path, vid="vidBAD12345", transcript=False)
    factory_calls: list[str] = []

    def factory(video_id: str) -> FakeBackend:
        factory_calls.append(video_id)
        return FakeBackend(lambda call: _softmax_spec())

    result = pipeline.run_batch(
        ["vidGOOD1234", "vidBAD12345"], data_dir=tmp_path,
        backend_factory=factory, judge=FakeJudge())
    assert result["summary"]["total"] == 2
    assert result["summary"]["ok"] == 1
    assert result["summary"]["failed"] == 1
    assert result["summary"]["statuses"] == {"inputs_invalid": 1, "ok": 1}
    assert result["results"][0]["status"] == "ok"
    assert result["results"][1]["status"] == "inputs_invalid"
    assert factory_calls == ["vidGOOD1234", "vidBAD12345"]


def test_analyze_main_refuses_inputs_without_transcript(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _video(tmp_path, transcript=False)
    monkeypatch.setattr(sys, "argv", [
        "analyze.py", "--backend", "mlx", "--data", str(tmp_path),
        "--video", VID, "--genre", "general"])
    with pytest.raises(SystemExit):
        analyze.main()
    report = json.loads((tmp_path / VID / "analysis_report.json").read_text())
    assert report["status"] == "inputs_invalid"


def test_analyze_main_repairs_invalid_spec_and_keeps_schema(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _video(tmp_path)
    monkeypatch.setenv("KEDU_ANALYSIS_MIN_WIDGETS", "1")
    monkeypatch.setenv("KEDU_ANALYSIS_REPAIR_ROUNDS", "1")
    bad = _notebook_spec(cells="print(rate * 0)")
    good = _notebook_spec(cells="print(rate * 2)")
    backend = FakeBackend(
        lambda call: good if "unbound_control" in call["context"] else bad)
    monkeypatch.setattr(analyze, "make_backend", lambda name: backend)
    monkeypatch.setattr(analyze, "SYSTEM", analyze.SYSTEM)
    calls: list[tuple[str, Path | None]] = []

    def fake_score(video_id: str, *, data_dir: Path | None = None,
                   **kwargs: Any) -> dict[str, Any]:
        calls.append((video_id, data_dir))
        return {"status": "ok", "score": 85, "edu_meter": "8K",
                "rubric_version": quality.RUBRIC_VERSION}

    monkeypatch.setattr(quality, "score_video", fake_score)
    monkeypatch.setattr(sys, "argv", [
        "analyze.py", "--backend", "mlx", "--data", str(tmp_path),
        "--video", VID, "--genre", "general"])
    analyze.main()
    concepts = json.loads((tmp_path / VID / "concepts.json").read_text())
    assert len(concepts) == 1
    assert concepts[0]["schema_version"] == pipeline.SCHEMA_VERSION
    assert concepts[0]["params"]["cells"] == ["print(rate * 2)"]
    assert calls == [(VID, tmp_path)]
    report = json.loads((tmp_path / VID / "analysis_report.json").read_text())
    assert report["counts"]["repaired"] == 1


def test_analysis_mode_auto_selects_staged_only_for_opencode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENCODE_API_KEY", "oc_sk_test")
    monkeypatch.delenv("OPENCODE_API_KEY_SHARED", raising=False)
    cfg = pipeline.PipelineConfig(video_id=VID, data_dir=Path("data"),
                                  backend_name="openrouter")
    assert pipeline.resolve_analysis_mode(cfg) == "staged"
    assert pipeline.resolve_analysis_mode(
        pipeline.PipelineConfig(video_id=VID, data_dir=Path("data"),
                                mode="one_shot")) == "one_shot"
    assert pipeline.resolve_analysis_mode(
        pipeline.PipelineConfig(video_id=VID, data_dir=Path("data"),
                                backend_name="vllm")) == "one_shot"


def test_run_analysis_pipeline_routes_staged_mode(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    from agent import staged_pipeline

    captured: dict[str, Any] = {}

    def fake_staged(video_id: str, **kwargs: Any) -> dict[str, Any]:
        captured["video_id"] = video_id
        captured["kwargs"] = kwargs
        return {"ok": True, "status": "ok", "specs": []}

    monkeypatch.setattr(staged_pipeline, "run_staged_pipeline", fake_staged)
    cfg = pipeline.PipelineConfig(
        video_id=VID, data_dir=tmp_path, backend_name="openrouter",
        mode="staged", min_widgets=3)
    result = pipeline.run_analysis_pipeline(VID, data_dir=tmp_path, config=cfg)
    assert result["status"] == "ok"
    assert captured["video_id"] == VID
    assert captured["kwargs"]["pipeline_config"] is cfg


def test_analyze_main_routes_opencode_backend_to_staged(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    from agent import staged_pipeline

    monkeypatch.setenv("OPENCODE_API_KEY", "oc_sk_test")
    monkeypatch.delenv("OPENCODE_API_KEY_SHARED", raising=False)
    monkeypatch.delenv("KEDU_ANALYSIS_MODE", raising=False)
    monkeypatch.setenv("KEDU_ALLOW_CLOUD", "1")
    captured: dict[str, Any] = {}

    def fake_staged(video_id: str, **kwargs: Any) -> dict[str, Any]:
        captured["video_id"] = video_id
        captured["kwargs"] = kwargs
        return {"ok": True, "status": "ok", "specs": [{"widget": "notebook"}]}

    monkeypatch.setattr(staged_pipeline, "run_staged_pipeline", fake_staged)
    monkeypatch.setattr(sys, "argv", [
        "analyze.py", "--backend", "openrouter", "--data", str(tmp_path),
        "--video", VID, "--genre", "general"])
    analyze.main()
    assert captured["video_id"] == VID
    assert captured["kwargs"]["pipeline_config"].backend_name == "openrouter"
    assert captured["kwargs"]["pipeline_config"].score is True


def test_cloud_guard_blocks_and_permits_the_staged_route(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    from agent import staged_pipeline

    monkeypatch.setenv("OPENCODE_API_KEY", "oc_sk_test")
    monkeypatch.delenv("OPENCODE_API_KEY_SHARED", raising=False)
    monkeypatch.delenv("KEDU_ANALYSIS_MODE", raising=False)
    monkeypatch.delenv("KEDU_ALLOW_CLOUD", raising=False)
    monkeypatch.setattr(analyze, "load_dotenv", lambda: None)

    # The guard lives in the library entry, so calling it directly is enough to block.
    with pytest.raises(SystemExit, match="cost guard"):
        staged_pipeline.run_staged_pipeline(VID, tmp_path)
    with pytest.raises(SystemExit, match="cost guard"):
        analyze.make_backend("gemini")

    monkeypatch.setenv("KEDU_ALLOW_CLOUD", "1")
    monkeypatch.setattr(staged_pipeline, "run_staged_pipeline",
                        lambda video_id, **kwargs: {"ok": True, "status": "ok", "specs": []})
    monkeypatch.setattr(sys, "argv", [
        "analyze.py", "--backend", "openrouter", "--data", str(tmp_path),
        "--video", VID, "--genre", "general"])
    analyze.main()


def test_recursive_flags_keep_auto_off_the_staged_route(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    from agent import staged_pipeline

    monkeypatch.setenv("OPENCODE_API_KEY", "oc_sk_test")
    monkeypatch.delenv("OPENCODE_API_KEY_SHARED", raising=False)
    monkeypatch.delenv("KEDU_ANALYSIS_MODE", raising=False)
    monkeypatch.setenv("KEDU_ALLOW_CLOUD", "1")
    _video(tmp_path, transcript=False)
    calls: list[str] = []

    def fake_staged(video_id: str, **kwargs: Any) -> dict[str, Any]:
        calls.append(video_id)
        return {"ok": True, "status": "ok", "specs": []}

    monkeypatch.setattr(staged_pipeline, "run_staged_pipeline", fake_staged)
    argv = ["analyze.py", "--backend", "openrouter", "--data", str(tmp_path),
            "--video", VID, "--genre", "general",
            "--recursive-topic", "ai_stem", "--recursive-mode", "warm"]

    monkeypatch.setattr(sys, "argv", [*argv, "--mode", "staged"])
    analyze.main()
    assert calls == [VID]

    monkeypatch.setattr(sys, "argv", argv)
    with pytest.raises(SystemExit) as gated:
        analyze.main()
    assert gated.value.code == 2
    assert calls == [VID]


def test_provided_config_backend_name_drives_staged_routing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    from agent import staged_pipeline

    monkeypatch.setenv("OPENCODE_API_KEY", "oc_sk_test")
    captured: dict[str, Any] = {}

    def fake_staged(video_id: str, **kwargs: Any) -> dict[str, Any]:
        captured["video_id"] = video_id
        return {"ok": True, "status": "ok", "specs": []}

    monkeypatch.setattr(staged_pipeline, "run_staged_pipeline", fake_staged)
    cfg = pipeline.PipelineConfig(video_id=VID, data_dir=tmp_path,
                                  backend_name="openrouter")
    result = pipeline.run_analysis_pipeline(
        VID, data_dir=tmp_path, backend_name="mlx", config=cfg)
    assert result["status"] == "ok"
    assert captured["video_id"] == VID


def test_batch_staged_routing_never_builds_the_legacy_backend(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    from agent import staged_pipeline

    monkeypatch.setenv("OPENCODE_API_KEY", "oc_sk_test")
    monkeypatch.delenv("KEDU_ANALYSIS_MODE", raising=False)
    monkeypatch.delenv("KEDU_ALLOW_CLOUD", raising=False)
    calls: list[str] = []

    def refuse(name: str) -> Any:
        raise AssertionError(f"staged batch built the legacy '{name}' backend")

    def fake_staged(video_id: str, **kwargs: Any) -> dict[str, Any]:
        calls.append(video_id)
        return {"ok": True, "status": "ok", "video_id": video_id, "specs": []}

    monkeypatch.setattr(analyze, "make_backend", refuse)
    monkeypatch.setattr(staged_pipeline, "run_staged_pipeline", fake_staged)
    result = pipeline.run_batch([VID], data_dir=tmp_path, backend_name="openrouter")
    assert calls == [VID]
    assert result["ok"] is True


def test_cli_manifest_reader_accepts_json_and_lines(tmp_path: Path) -> None:
    json_manifest = tmp_path / "manifest.json"
    json_manifest.write_text(json.dumps({"videos": [{"video_id": "aaaaaaaaaaa"},
                                                    "bbbbbbbbbbb"]}))
    assert pipeline.read_manifest_ids(json_manifest) == ["aaaaaaaaaaa", "bbbbbbbbbbb"]
    text_manifest = tmp_path / "manifest.txt"
    text_manifest.write_text("# comment\naaaaaaaaaaa\nbbbbbbbbbbb\n")
    assert pipeline.read_manifest_ids(text_manifest) == ["aaaaaaaaaaa", "bbbbbbbbbbb"]


def test_limit_samples_frames_evenly_across_the_video(tmp_path: Path) -> None:
    directory = _video(tmp_path / "data", frame_times=[float(i * 10) for i in range(12)])

    class Backend:
        def __init__(self) -> None:
            self.frames: list[str] = []
            self.call_count = 0
            self.model_name = "fake"

        def ask(self, frame: Path, context: str, max_px: int | None = None,
                system: str | None = None) -> str:
            self.call_count += 1
            self.frames.append(Path(frame).name)
            return json.dumps(_softmax_spec())

    backend = Backend()
    pipeline.run_analysis_pipeline(
        VID, data_dir=tmp_path / "data", backend=backend,
        config=pipeline.PipelineConfig(
            video_id=VID, data_dir=tmp_path / "data", limit=4,
            min_widgets=0, repair_rounds=0, skip_readiness=True, score=False))
    assert backend.frames == ["f_000030.jpg", "f_000070.jpg", "f_000110.jpg"]
    assert directory.name == VID


def test_expansion_samples_unused_frames_across_timeline(tmp_path: Path) -> None:
    data = tmp_path / "data"
    cues = [
        {"start": 0.0, "end": 4.0, "text": "The lecture rate formula multiplies by two."},
        {"start": 45.0, "end": 55.0, "text": "The rate formula times two computes the result."},
    ]
    directory = _video(data, frame_times=[float(i * 10) for i in range(12)], cues=cues)

    class Backend:
        def __init__(self) -> None:
            self.calls = 0
            self.frames: list[str] = []

        def ask(self, frame: Path, context: str, max_px: int | None = None,
                system: str | None = None) -> str:
            self.calls += 1
            name = Path(frame).name
            self.frames.append(name)
            if self.calls == 1:
                return json.dumps(_notebook_spec("Only widget", "print(rate * 2)"))
            if self.calls == 2:
                return json.dumps({"has_concept": False, "widget": "none"})
            return json.dumps(_notebook_spec(
                f"Expansion {self.calls}", "total = rate * 2\nprint(total)",
                explanation="The rate formula times two computes the result."))

    backend = Backend()
    outcome = pipeline.run_analysis_pipeline(
        VID, data_dir=data, backend=backend,
        config=pipeline.PipelineConfig(
            video_id=VID, data_dir=data, limit=1, min_widgets=2,
            skip_readiness=True, score=False))
    assert outcome["ok"]
    assert len(outcome["specs"]) == 2
    assert len(backend.frames) == 3
    assert int(Path(backend.frames[2]).stem.split("_")[-1]) >= 50
    assert directory.name == VID


def test_widget_on_opening_frame_is_never_accepted(
    pipeline_env: None, tmp_path: Path) -> None:
    _video(tmp_path, frame_times=[0.0])
    backend = FakeBackend(lambda call: _notebook_spec())
    result = pipeline.run_analysis_pipeline(
        VID, data_dir=tmp_path, backend=backend, judge=FakeJudge())
    assert result["specs"] == []
    assert result["status"] == "below_minimum"
    assert result["report"]["dropped"] == []
    assert backend.call_count == 0


def test_widget_time_lands_right_after_teach_completion(
    pipeline_env: None, tmp_path: Path) -> None:
    _video(tmp_path, frame_times=[40.0])
    backend = FakeBackend(lambda call: _notebook_spec())
    result = pipeline.run_analysis_pipeline(
        VID, data_dir=tmp_path, backend=backend, judge=FakeJudge())
    spec = result["specs"][0]
    completion = widget_checks.teach_completion_time(spec, DEFAULT_TRANSCRIPT)
    assert completion == RATE_COMPLETION_S
    assert isinstance(completion, float)
    assert spec["time"] == completion + widget_checks.TEACH_SETTLE_S
    assert spec["time"] == 37.0
    assert spec["frame"] == "f_000040.jpg"
    assert abs(spec["time"] - 40.0) <= FRAME_TIME_TOLERANCE_S


def test_dead_slider_is_repaired_out_of_the_widget(
    pipeline_env: None, tmp_path: Path) -> None:
    _video(tmp_path)
    dead = _notebook_spec(
        cells="formula_out = rate * 2\nunused = formula * 2\nprint(formula_out)",
        sliders=[
            {"name": "rate", "min": 1.0, "max": 4.0, "value": 2.0},
            {"name": "formula", "min": 1.0, "max": 5.0, "value": 3.0},
        ])
    good = _notebook_spec(
        cells="print(rate * 2)",
        sliders=[{"name": "rate", "min": 1.0, "max": 4.0, "value": 2.0}])
    backend = FakeBackend(
        lambda call: good if "unbound_control" in call["context"] else dead)
    result = pipeline.run_analysis_pipeline(
        VID, data_dir=tmp_path, backend=backend, judge=FakeJudge())
    assert len(result["specs"]) == 1
    assert [slider["name"] for slider in result["specs"][0]["params"]["sliders"]] == ["rate"]
    assert result["report"]["counts"]["repaired"] == 1
    assert result["report"]["dropped"] == []
    assert any("unbound_control" in call["context"] for call in backend.calls)
    assert any(item["stage"] == "deterministic" and item["accepted"]
               for item in result["repair_attempts"])


def test_semantic_duplicates_are_deduped_across_the_lecture(
    pipeline_env: None, tmp_path: Path) -> None:
    _video(
        tmp_path, frame_times=[45.0, 305.0],
        cues=[
            CUE_WELCOME, CUE_GROWTH, CUE_RATE,
            {"start": 260.0, "end": 295.0,
             "text": "The tax bracket rate multiplies income by two."},
        ])

    def respond(call: dict[str, Any]) -> dict[str, Any]:
        if call["frame"] == "f_000305.jpg":
            return _notebook_spec(
                title="Tax bracket",
                explanation="The tax bracket rate multiplies income by two.")
        return _notebook_spec()

    result = pipeline.run_analysis_pipeline(
        VID, data_dir=tmp_path, backend=FakeBackend(respond), judge=FakeJudge())
    assert [spec["title"] for spec in result["specs"]] == ["Rate"]
    assert result["specs"][0]["time"] == 37.0
    duplicates = [
        entry for entry in result["report"]["dropped"]
        if any(item["code"] == "duplicate_widget" for item in entry["diagnostics"])]
    assert len(duplicates) == 1
    evidence = duplicates[0]["diagnostics"][0]["evidence"]
    assert evidence["duplicate_of"] == 0
    assert evidence["duplicate_title"] == "Rate"
    assert evidence["similarity"] > 0.5


def test_judge_repair_cannot_introduce_a_duplicate(
    monkeypatch: pytest.MonkeyPatch, pipeline_env: None, tmp_path: Path) -> None:
    monkeypatch.setenv("KEDU_ANALYSIS_JUDGE_REPAIR_ROUNDS", "1")
    monkeypatch.setenv("KEDU_ANALYSIS_TARGET_SCORE", "95")
    _video(tmp_path, frame_times=[45.0, 145.0])

    def respond(call: dict[str, Any]) -> dict[str, Any]:
        if "JUDGE REPAIR MODE" in call["system"]:
            return _notebook_spec(
                title="Softmax rate", cells="print(rate * 2)",
                explanation="The lecture softmax turns logits into a probability.")
        if call["frame"] == "f_000145.jpg":
            return _softmax_spec()
        return _notebook_spec()

    result = pipeline.run_analysis_pipeline(
        VID, data_dir=tmp_path, backend=FakeBackend(respond),
        judge=FakeJudge(title_scores={"Softmax": (40, 40)}))
    assert [spec["widget"] for spec in result["specs"]] == ["notebook", "softmax"]
    assert result["specs"][1]["title"] == "Softmax"
    assert len(result["judge_attempts"]) == 1
    assert result["judge_attempts"][0]["repair_changed"] is False
    repairs = [item for item in result["repair_attempts"] if item["stage"] == "judge"]
    assert len(repairs) == 1
    assert repairs[0]["widget_index"] == 1
    assert repairs[0]["accepted"] is False
    assert repairs[0]["duplicate"] is True


def test_existing_widgets_describes_the_interaction_and_skips_the_excluded() -> None:
    first = pipeline.Candidate(
        frame={"time": 1.0, "file": "f.jpg"}, context="", source="generated",
        spec={"widget": "notebook", "title": "Rate", "explanation": "e", "time": 5.0,
              "params": {"cells": ["print(1)"], "sliders": [{"name": "r"}]}})
    second = pipeline.Candidate(
        frame={"time": 2.0, "file": "g.jpg"}, context="", source="generated",
        spec={"widget": "softmax", "title": "Softmax", "explanation": "p", "time": 9.0})
    described = pipeline.existing_widgets([first, second])
    assert [item["title"] for item in described] == ["Rate", "Softmax"]
    assert described[0]["interaction"] == "sliders"
    assert described[1]["interaction"] == "softmax"
    assert pipeline.existing_widgets([first, second], exclude=first) == [described[1]]
