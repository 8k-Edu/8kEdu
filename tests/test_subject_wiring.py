import json
from pathlib import Path
from typing import Any

import pytest

from agent import analysis_pipeline, decisions
from agent.analysis_pipeline import (
    PipelineConfig,
    finalize_analysis,
    load_video_context,
)
from agent.subjects import (
    General,
    LanguageImmersion,
    LanguageLesson,
    resolve,
)
from agent.video_meta import VideoMeta, load_video_meta, write_video_meta


def _no_client(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(decisions, "default_client", lambda: None)


def test_resolve_dispatches_on_detected_subject() -> None:
    assert resolve(VideoMeta()) is General
    assert resolve(VideoMeta(subject="language_lesson")) is LanguageLesson
    assert resolve(VideoMeta(subject="language_immersion")) is LanguageImmersion
    assert resolve(VideoMeta(subject="not_a_subject")) is General


def test_language_system_prompts_append_a_lens_and_general_is_identity() -> None:
    base = "base system prompt"
    assert General.system_prompt(base) == base
    for subject in (LanguageLesson, LanguageImmersion):
        prompted = subject.system_prompt(base)
        assert prompted.startswith(base)
        lens = prompted[len(base):].strip()
        assert lens
    assert LanguageLesson.system_prompt(base) != LanguageImmersion.system_prompt(base)


def test_detection_runs_and_persists_metadata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _no_client(monkeypatch)
    video_dir = tmp_path / "vid00000001"
    video_dir.mkdir()
    write_video_meta(video_dir, VideoMeta(title="Learn French: past tense conjugation"))

    context = load_video_context("vid00000001", tmp_path)

    assert context.metadata.subject == "language_lesson"
    assert context.metadata.target_language == "fr"
    persisted = VideoMeta.from_io(json.loads((video_dir / "metadata.json").read_text()))
    assert persisted.subject == "language_lesson"
    assert persisted.target_language == "fr"
    assert persisted.lesson_type == "grammar_dense"
    assert persisted.detection is not None
    assert persisted.detection.model_dump()["source"] == "heuristic"


def test_empty_metadata_stays_empty(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _no_client(monkeypatch)
    video_dir = tmp_path / "vid00000002"
    video_dir.mkdir()
    (video_dir / "metadata.json").write_text("{}")

    context = load_video_context("vid00000002", tmp_path)

    assert context.metadata.subject == ""
    saved = json.loads((video_dir / "metadata.json").read_text())
    assert saved.get("subject", "") == ""


def test_detection_failure_does_not_fail_analysis(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    def boom(meta: VideoMeta) -> VideoMeta:
        raise RuntimeError("detector exploded")

    monkeypatch.setattr(analysis_pipeline, "detect_subject", boom)
    video_dir = tmp_path / "vid00000003"
    video_dir.mkdir()
    write_video_meta(video_dir, VideoMeta(title="Learn French: past tense conjugation"))

    context = load_video_context("vid00000003", tmp_path)

    assert context.metadata.subject == ""
    assert load_video_meta(video_dir).subject == ""


def test_report_exposes_subject_fields(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _no_client(monkeypatch)
    video_dir = tmp_path / "vid00000004"
    video_dir.mkdir()
    write_video_meta(video_dir, VideoMeta(title="Learn French: past tense conjugation"))
    context = load_video_context("vid00000004", tmp_path)
    config = PipelineConfig(
        video_id="vid00000004",
        data_dir=tmp_path,
        score=False,
        write_report=False,
        write_db=False,
        min_widgets=0,
    )

    outcome = finalize_analysis(
        "vid00000004",
        data_dir=tmp_path,
        candidates=[],
        backend=object(),
        config=config,
        context=context,
        system="base system prompt",
    )

    report: dict[str, Any] = outcome["report"]
    assert report["subject"] == "language_lesson"
    assert report["target_language"] == "fr"
    assert report["lesson_type"] == "grammar_dense"
