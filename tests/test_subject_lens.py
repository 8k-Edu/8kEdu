import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from agent import analysis_pipeline, staged_pipeline
from agent.staged_pipeline import AUTHOR_SYSTEM
from agent.subjects import General, LanguageImmersion, LanguageLesson
from agent.subjects.language import prompts

VID = "vidLENS123"
VERIFIER_SYSTEM_MARK = "You verify an interactive learning widget"


def test_general_lens_is_byte_identical_to_author_system() -> None:
    assert General.system_prompt(AUTHOR_SYSTEM) == AUTHOR_SYSTEM


def test_language_lenses_append_the_author_system() -> None:
    lesson = LanguageLesson.system_prompt(AUTHOR_SYSTEM)
    assert lesson.startswith(AUTHOR_SYSTEM)
    assert "SUBJECT LENS" in lesson
    assert prompts.CARD_LENS in lesson

    immersion = LanguageImmersion.system_prompt(AUTHOR_SYSTEM)
    assert immersion.startswith(AUTHOR_SYSTEM)
    assert "SUBJECT LENS" in immersion
    assert prompts.IMMERSION_CARD_LENS in immersion


class PlannerBackend:
    def complete_json(self, prompt: str, system: str | None = None, **kwargs: Any) -> str:
        return json.dumps({"moments": [{
            "start": 20.0, "end": 40.0, "title": "growth",
            "key_idea": "The rate doubles growth.", "importance": 2,
            "teaching_time": 34.0, "key_terms": ["rate"],
            "suggested_pattern": "parameter_sweep",
        }]})


class VisionBackend:
    def ask_images_json(self, frames: Sequence[Path], prompt: str, system: str | None = None,
                        max_px: int | None = None, **kwargs: Any) -> str:
        return json.dumps({
            "claim": "The rate doubles growth.",
            "observations": [
                {"file": "f_000045.jpg", "description": "a growth curve", "relevant": True}],
            "primary_frame": "f_000045.jpg",
            "frame_visual": "a growth curve with a rate label",
            "on_screen_text": "growth = rate x time",
            "numbers": ["2"],
            "bounds": [],
            "terms_introduced": ["rate"],
            "what_not_to_invent": ["a curve that was never drawn"],
            "best_interaction": "move the rate and watch the growth",
            "manipulable": True,
        })


class ProposalBackend:
    def complete_json(self, prompt: str, system: str | None = None, **kwargs: Any) -> str:
        return json.dumps({
            "teaching_idea": "Move the rate and watch the growth change",
            "message": "Doubling the rate doubles the growth.",
            "pattern": "parameter_sweep",
            "interaction": "A rate slider drives a printed growth value.",
            "learner_action": "Move the rate slider.",
            "what_changes": "The printed growth doubles as the rate doubles.",
            "why_valuable": "You see the linear dependence instead of reading it.",
        })


class AuthorBackend:
    def __init__(self) -> None:
        self.systems: list[str | None] = []

    def complete_json(self, prompt: str, system: str | None = None, **kwargs: Any) -> str:
        self.systems.append(system)
        if system is not None and VERIFIER_SYSTEM_MARK in system:
            return json.dumps({"issues": [], "assertions": []})
        return json.dumps({
            "has_concept": True,
            "widget": "notebook",
            "title": "Growth rate",
            "explanation": "The rate doubles the growth.",
            "params": {
                "cells": ["print(rate * 2)"],
                "cell_titles": ["Show growth"],
                "sliders": [{"name": "rate", "min": 1.0, "max": 5.0, "value": 2.0}],
            },
        })


def _context(tmp_path: Path, subject: str) -> analysis_pipeline.VideoContext:
    video = tmp_path / VID
    (video / "frames").mkdir(parents=True)
    cues = [
        {"start": 0.0, "end": 5.0, "text": "Welcome to rates."},
        {"start": 10.0, "end": 20.0, "text": "The rate doubles the growth."},
        {"start": 25.0, "end": 35.0, "text": "Growth depends on the rate."},
    ]
    (video / "transcript.json").write_text(json.dumps(cues))
    metadata: dict[str, Any] = {"duration": 300.0}
    if subject:
        metadata["subject"] = subject
    (video / "metadata.json").write_text(json.dumps(metadata))
    (video / "frames" / "f_000045.jpg").write_bytes(b"\xff\xd8\xff\xd9")
    (video / "frames.json").write_text(json.dumps([{"time": 45.0, "file": "f_000045.jpg"}]))
    return analysis_pipeline.load_video_context(VID, tmp_path)


def _author_system_for(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, subject: str,
) -> list[str | None]:
    context = _context(tmp_path, subject)
    monkeypatch.setenv("KEDU_ALLOW_CLOUD", "1")
    monkeypatch.setenv("OPENCODE_API_KEY", "oc_sk_test")
    monkeypatch.setattr(
        analysis_pipeline, "prepare_analysis_inputs",
        lambda *args, **kwargs: (context, {}))
    monkeypatch.setattr(
        analysis_pipeline, "finalize_analysis",
        lambda *args, **kwargs: {"ok": True, "status": "ok", "specs": []})
    author = AuthorBackend()
    backends = staged_pipeline.StageBackends(
        planner=PlannerBackend(), vision=VisionBackend(), designer=ProposalBackend(),
        author=author, decision=None)
    config = staged_pipeline.StagedConfig(
        min_widgets=1, candidate_moments=1, use_decision_ranking=False,
        use_decision_review=False, max_repairs=0, proposal_attempts=1,
        verification_repairs=0)
    pipeline_config = analysis_pipeline.PipelineConfig(
        video_id=VID, data_dir=tmp_path, backend_name="openrouter", mode="staged",
        min_widgets=1, score=False, write_report=False, write_db=False,
        skip_readiness=True)
    staged_pipeline.run_staged_pipeline(
        VID, data_dir=tmp_path, config=config, pipeline_config=pipeline_config,
        backends=backends)
    return [system for system in author.systems
            if system is None or VERIFIER_SYSTEM_MARK not in system]


def test_language_lesson_author_gets_the_lens(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    systems = _author_system_for(tmp_path, monkeypatch, "language_lesson")

    assert systems
    for system in systems:
        assert system is not None
        assert "SUBJECT LENS" in system
        assert prompts.CARD_LENS in system


def test_general_author_stays_byte_identical(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    systems = _author_system_for(tmp_path, monkeypatch, "general")

    assert systems
    assert all(system == AUTHOR_SYSTEM for system in systems)
