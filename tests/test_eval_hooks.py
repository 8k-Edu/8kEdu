import json
import sys
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

import analyze
from agent import api, curator, quality, tools

VID = "kCc8FmEb1nY"


def _concepts_only(data: Path) -> Path:
    directory = data / VID
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "concepts.json").write_text("[]")
    return directory


def test_tools_process_video_auto_scores_local_concepts(
        monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    data = tmp_path / "data"
    _concepts_only(data)
    monkeypatch.setattr(tools, "DATA", data)
    monkeypatch.setattr(tools, "_cache_count", lambda video_id: 0)
    monkeypatch.setattr(tools, "_upsert_from_disk", lambda video_id: 7)
    calls: list[tuple[str, Path | None]] = []

    def fake_score(video_id: str, *, data_dir: Path | None = None,
                   **kwargs: Any) -> dict[str, Any]:
        calls.append((video_id, data_dir))
        return {"status": "ok", "score": 83, "edu_meter": "7K", "tier": "A",
                "rubric_version": quality.RUBRIC_VERSION}

    monkeypatch.setattr(quality, "score_video", fake_score)
    out = tools.process_video(VID)
    assert out["source"] == "disk→cache" and out["concepts"] == 7
    assert calls == [(VID, data)]
    assert out["eval"]["status"] == "ok" and out["edu_meter"] == "7K"


def test_tools_process_video_survives_scoring_failure(
        monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
        capsys: pytest.CaptureFixture[str]) -> None:
    data = tmp_path / "data"
    _concepts_only(data)
    monkeypatch.setattr(tools, "DATA", data)
    monkeypatch.setattr(tools, "_cache_count", lambda video_id: 0)
    monkeypatch.setattr(tools, "_upsert_from_disk", lambda video_id: 7)

    def boom(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("judge broke")

    monkeypatch.setattr(quality, "score_video", boom)
    out = tools.process_video(VID)
    assert out["source"] == "disk→cache" and out["concepts"] == 7
    assert out["eval"]["status"] == "error"
    assert "judge broke" in capsys.readouterr().out


def test_tools_process_video_skips_fresh_eval(
        monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    data = tmp_path / "data"
    directory = _concepts_only(data)
    (directory / "eval.json").write_text(json.dumps({
        "vid": VID, "rubric_version": quality.RUBRIC_VERSION, "status": "ok",
        "score": 80, "edu_meter": "7K", "tier": "A"}))
    monkeypatch.setattr(tools, "DATA", data)
    monkeypatch.setattr(tools, "_cache_count", lambda video_id: 0)
    monkeypatch.setattr(tools, "_upsert_from_disk", lambda video_id: 7)
    calls: list[Any] = []

    def fake_score(*args: Any, **kwargs: Any) -> dict[str, Any]:
        calls.append((args, kwargs))
        return {}

    monkeypatch.setattr(quality, "score_video", fake_score)
    out = tools.process_video(VID)
    assert calls == []
    assert out["eval"]["score"] == 80 and out["edu_meter"] == "7K"


def _curator_setup(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    monkeypatch.setattr(curator, "ROOT", tmp_path)
    directory = tmp_path / "data" / VID
    directory.mkdir(parents=True)
    (directory / "frames.json").write_text("[]")
    (directory / "concepts.json").write_text("[]")
    monkeypatch.setattr(curator.subprocess, "run", lambda *args, **kwargs: None)
    monkeypatch.setattr(tools, "_upsert_from_disk", lambda video_id: 4)
    monkeypatch.setattr(curator.db, "set_video_genre", lambda *args: None)
    return directory


def test_curator_process_new_auto_scores_after_analysis(
        monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _curator_setup(monkeypatch, tmp_path)
    calls: list[tuple[str, Path | None]] = []

    def fake_score(video_id: str, *, data_dir: Path | None = None,
                   **kwargs: Any) -> dict[str, Any]:
        calls.append((video_id, data_dir))
        return {"status": "ok", "score": 83, "edu_meter": "7K"}

    monkeypatch.setattr(quality, "score_video", fake_score)
    assert curator.process_new(VID, "ai_stem", "Title", "Channel") == 4
    assert calls == [(VID, tmp_path / "data")]


def test_curator_process_new_survives_scoring_failure(
        monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
        capsys: pytest.CaptureFixture[str]) -> None:
    _curator_setup(monkeypatch, tmp_path)

    def boom(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("judge unavailable")

    monkeypatch.setattr(quality, "score_video", boom)
    assert curator.process_new(VID, "ai_stem", "Title", "Channel") == 4
    assert "judge unavailable" in capsys.readouterr().out


def _analyze_setup(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    directory = tmp_path / VID
    directory.mkdir()
    (directory / "transcript.json").write_text(json.dumps([
        {"start": 0, "end": 10, "text": "hi"}]))
    (directory / "frames.json").write_text("[]")

    class Backend:
        call_count = 0
        model_name = "fake"

        def ask(self, *args: Any, **kwargs: Any) -> str:
            raise AssertionError("no frames to ask about")

    monkeypatch.setattr(analyze, "make_backend", lambda name: Backend())
    monkeypatch.setattr(analyze, "SYSTEM", analyze.SYSTEM)
    monkeypatch.setenv("KEDU_ANALYSIS_SKIP_READINESS", "1")
    monkeypatch.setattr(sys, "argv", [
        "analyze.py", "--backend", "mlx", "--data", str(tmp_path),
        "--video", VID, "--genre", "general"])


def test_analyze_main_auto_scores_default_concepts(
        monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _analyze_setup(monkeypatch, tmp_path)
    calls: list[tuple[str, Path | None]] = []

    def fake_score(video_id: str, *, data_dir: Path | None = None,
                   **kwargs: Any) -> dict[str, Any]:
        calls.append((video_id, data_dir))
        return {"status": "ok", "score": 83, "edu_meter": "7K"}

    monkeypatch.setattr(quality, "score_video", fake_score)
    analyze.main()
    assert (tmp_path / VID / "concepts.json").is_file()
    assert calls == [(VID, tmp_path)]


def test_analyze_main_survives_scoring_failure(
        monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
        capsys: pytest.CaptureFixture[str]) -> None:
    _analyze_setup(monkeypatch, tmp_path)

    def boom(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("scorer exploded")

    monkeypatch.setattr(quality, "score_video", boom)
    analyze.main()
    assert (tmp_path / VID / "concepts.json").is_file()
    assert "scorer exploded" in capsys.readouterr().out


def test_agent_evals_lists_local_evals_newest_first_safely(
        monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    data = tmp_path / "data"

    def put(vid: str, **overrides: Any) -> None:
        directory = data / vid
        directory.mkdir(parents=True)
        payload: dict[str, Any] = {
            "vid": vid, "rubric_version": quality.RUBRIC_VERSION, "status": "ok",
            "score": 83, "edu_meter": "7K", "tier": "A",
            "subscores": {"correctness": 90}, "judge_model": "glm",
            "created_at": "2026-12-27T01:17:42+00:00", "runtime_ms": 123,
            "important_moments": [{"label": "core"}], "evidence": {"secret": "no"},
        }
        payload.update(overrides)
        (directory / "eval.json").write_text(json.dumps(payload))

    put("aaaaaaaaaaa", created_at="2026-12-26T00:00:00+00:00", score=70,
        edu_meter="6K", tier="B")
    put("bbbbbbbbbbb")
    put("ccccccccccc", status="judge_unavailable", score=None, edu_meter=None,
        tier=None, created_at="2026-12-28T00:00:00+00:00",
        evidence={"error": "down"})
    monkeypatch.setattr(quality, "DATA_DIR", data)

    body = TestClient(api.app).get("/agent/evals", params={"limit": 2}).json()
    assert body["ok"] is True
    assert [row["vid"] for row in body["evals"]] == ["ccccccccccc", "bbbbbbbbbbb"]
    assert body["evals"][0]["status"] == "judge_unavailable"
    assert body["evals"][0]["score"] is None
    assert "evidence" not in body["evals"][0]

    everything = TestClient(api.app).get("/agent/evals").json()["evals"]
    assert [row["vid"] for row in everything] == [
        "ccccccccccc", "bbbbbbbbbbb", "aaaaaaaaaaa"]
    assert everything[1]["edu_meter"] == "7K"
    assert everything[1]["important_moments_count"] == 1
    assert everything[2]["score"] == 70


def test_agent_evals_missing_data_dir_is_empty(
        monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(quality, "DATA_DIR", tmp_path / "missing")
    assert api.evals(limit=10) == {"ok": True, "evals": []}
