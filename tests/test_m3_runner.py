import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "run_m3_candidates.py"
_spec = importlib.util.spec_from_file_location("run_m3_candidates", SCRIPT)
assert _spec is not None and _spec.loader is not None
runner: Any = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = runner
_spec.loader.exec_module(runner)


def candidate(vid: str = "CfW845LNObM", **extra: Any) -> dict[str, Any]:
    entry = {
        "vid": vid,
        "title": "The other way to visualize derivatives",
        "channel": "3Blue1Brown",
        "category": "math",
        "url": f"https://www.youtube.com/watch?v={vid}",
        "duration_s": 865.781,
        "transcript_cues": 213,
        "frame_count": 87,
        "frame_bytes_available": 87,
    }
    entry.update(extra)
    return entry


@pytest.fixture(autouse=True)
def no_analyzer_override(monkeypatch):
    monkeypatch.delenv(runner.ANALYZER_ENV, raising=False)


def test_parse_candidates_rejects_missing_field():
    manifest = {"candidates": [candidate()]}
    del manifest["candidates"][0]["frame_count"]
    with pytest.raises(ValueError, match="frame_count"):
        runner.parse_candidates(manifest)


def test_parse_candidates_rejects_duplicate_videos():
    manifest = {"candidates": [candidate(), candidate()]}
    with pytest.raises(ValueError, match="unique"):
        runner.parse_candidates(manifest)


def test_build_command_falls_back_to_analyze_script(tmp_path):
    command = runner.build_command("CfW845LNObM", "openai", "data", root=tmp_path)
    assert command.source == "analyze"
    assert command.argv == (
        "uv", "run", "analyze.py",
        "--backend", "openai", "--video", "CfW845LNObM", "--data", "data",
    )


def test_build_command_prefers_analysis_pipeline_module(tmp_path):
    pipeline = tmp_path / "agent" / "analysis_pipeline.py"
    pipeline.parent.mkdir()
    pipeline.write_text("")
    command = runner.build_command("CfW845LNObM", "vllm", "data", root=tmp_path)
    assert command.source == "analysis_pipeline"
    assert command.argv[:5] == ("uv", "run", "python", "-m", "agent.analysis_pipeline")


def test_analyzer_override_beats_module_detection(monkeypatch, tmp_path):
    pipeline = tmp_path / "agent" / "analysis_pipeline.py"
    pipeline.parent.mkdir()
    pipeline.write_text("")
    monkeypatch.setenv(runner.ANALYZER_ENV, "my-analyzer {backend} {video} --root {data}")
    command = runner.build_command("CfW845LNObM", "openai", "data", root=tmp_path)
    assert command.source == runner.ANALYZER_ENV
    assert command.argv == ("my-analyzer", "openai", "CfW845LNObM", "--root", "data")

    explicit = runner.build_command(
        "CfW845LNObM", "openai", "data", analyzer="other {video}", root=tmp_path)
    assert explicit.argv == ("other", "CfW845LNObM")


def test_dry_run_builds_commands_without_executing(tmp_path):
    calls: list[Any] = []

    def fake_execute(argv, timeout):
        calls.append(argv)
        return 0, "", ""

    parsed = runner.parse_candidates({"candidates": [candidate()]})[0]
    result = runner.run_candidate(
        parsed, backend="openai", data=tmp_path, dry_run=True,
        root=tmp_path, execute_fn=fake_execute)
    assert calls == []
    assert result["status"] == "dry_run"
    assert result["returncode"] is None
    assert result["analyzer"][:3] == ["uv", "run", "analyze.py"]


def test_run_candidate_reads_eval_and_maps_scores(tmp_path):
    parsed = runner.parse_candidates({"candidates": [candidate()]})[0]
    eval_path = tmp_path / parsed.vid / "eval.json"
    eval_path.parent.mkdir()
    eval_path.write_text(json.dumps({
        "status": "ok",
        "score": 83,
        "edu_meter": "7K",
        "tier": "A",
        "subscores": {"correctness": 90, "interactivity": 90,
                      "usefulness": 67, "coverage": 83},
        "runtime_ms": 12345,
        "warnings": [],
    }))
    result = runner.run_candidate(
        parsed, backend="openai", data=tmp_path, root=tmp_path,
        execute_fn=lambda argv, timeout: (0, "", ""))
    assert result["status"] == "ok"
    assert (result["score"], result["edu_meter"], result["tier"]) == (83, "7K", "A")
    assert result["runtime_s"] == 12.35
    assert result["errors"] == []
    assert result["returncode"] == 0


def test_run_candidate_reports_missing_eval_as_error(tmp_path):
    parsed = runner.parse_candidates({"candidates": [candidate()]})[0]
    result = runner.run_candidate(
        parsed, backend="openai", data=tmp_path, root=tmp_path,
        execute_fn=lambda argv, timeout: (1, "", "boom: model unreachable\n"))
    assert result["status"] == "error"
    assert result["score"] is None
    assert "boom: model unreachable" in result["errors"]
    assert result["returncode"] == 1


def test_run_candidate_keeps_eval_errors_even_on_zero_exit(tmp_path):
    parsed = runner.parse_candidates({"candidates": [candidate()]})[0]
    eval_path = tmp_path / parsed.vid / "eval.json"
    eval_path.parent.mkdir()
    eval_path.write_text(json.dumps({
        "status": "error",
        "issues": ["error: no widget specs"],
        "evidence": {"error": "no widget specs"},
        "runtime_ms": 500,
    }))
    result = runner.run_candidate(
        parsed, backend="openai", data=tmp_path, root=tmp_path,
        execute_fn=lambda argv, timeout: (0, "", ""))
    assert result["status"] == "error"
    assert result["errors"] == ["error: no widget specs", "no widget specs"]


def test_aggregate_summarizes_scores_and_histogram(tmp_path):
    results = [
        {"vid": "a", "status": "ok", "score": 80, "edu_meter": "7K"},
        {"vid": "b", "status": "ok", "score": 60, "edu_meter": "5K"},
        {"vid": "c", "status": "error", "score": None, "edu_meter": None},
    ]
    output = runner.aggregate(results, 9.5, backend="openai", manifest=tmp_path / "m.json")
    assert output["summary"]["count"] == 3
    assert output["summary"]["ok"] == 2
    assert output["summary"]["status_counts"] == {"ok": 2, "error": 1}
    assert output["summary"]["avg_score"] == 70.0
    assert output["histogram"] == {"7K": 1, "5K": 1}
    assert [item["vid"] for item in output["results"]] == ["a", "b", "c"]


def test_main_dry_run_writes_results_without_running_analyzer(tmp_path, monkeypatch):
    manifest = tmp_path / "m3.json"
    manifest.write_text(json.dumps({
        "cohort_version": 1,
        "candidates": [candidate(), candidate(vid="QL4_4GAWvPs")],
        "training_set_ids": [],
    }))
    out = tmp_path / "results.json"
    executed: list[Any] = []

    def fake_execute(argv, timeout):
        executed.append(argv)
        return 0, "", ""

    monkeypatch.setattr(runner, "execute", fake_execute)

    code = runner.main([
        "--manifest", str(manifest), "--out", str(out),
        "--data", str(tmp_path / "data"), "--dry-run", "--jobs", "2",
    ])
    assert code == 0
    assert executed == []
    payload = json.loads(out.read_text())
    assert payload["summary"]["count"] == 2
    assert payload["summary"]["status_counts"] == {"dry_run": 2}
    assert [item["vid"] for item in payload["results"]] == ["CfW845LNObM", "QL4_4GAWvPs"]


def test_main_rejects_unknown_video_filter(tmp_path):
    manifest = tmp_path / "m3.json"
    manifest.write_text(json.dumps({"candidates": [candidate()]}))
    out = tmp_path / "results.json"
    code = runner.main([
        "--manifest", str(manifest), "--out", str(out),
        "--data", str(tmp_path / "data"), "--dry-run", "--video", "nope",
    ])
    assert code == 2
    assert not out.exists()
