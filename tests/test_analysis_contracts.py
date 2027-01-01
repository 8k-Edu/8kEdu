import json
import math
import os
from pathlib import Path
from typing import Any

import pytest

import analyze
from agent import contracts


def _valid_kind_spec(kind: str, **params: Any) -> dict[str, Any]:
    defaults: dict[str, dict[str, Any]] = {
        "matrix_mul": {"a": [[1.0, 2.0]], "b": [[3.0], [4.0]]},
        "attention": {"q": [[1.0, 0.0]], "k": [[0.0, 1.0]]},
        "softmax": {"logits": [1.0, 2.0], "temperature": 1.0},
        "function_plot": {
            "expr": "a * x + 1",
            "sliders": [{"name": "a", "min": -2.0, "max": 2.0, "value": 1.0}],
        },
        "notebook": {
            "cells": ["print(a * 2)"],
            "sliders": [{"name": "a", "min": 1.0, "max": 4.0, "value": 2.0}],
        },
        "spreadsheet": {
            "cells": [["Month", "Sales"], ["Jan", 100]],
            "features": ["bold", "currency"],
            "highlight": {"row": 1, "col": 1},
        },
        "flashcard": {
            "front": "What does an attention head compute?",
            "back": "A weighted mix of value vectors using query-key similarity",
        },
        "conjugation": {
            "lemma": "hablar",
            "language": "Spanish",
            "headword": "hablar (presente)",
            "forms": [{"label": "yo", "form": "hablo"}],
        },
    }
    widget_params = dict(defaults[kind])
    widget_params.update(params)
    return {
        "has_concept": True,
        "widget": kind,
        "title": "Teach the idea",
        "explanation": "Manipulating this shows the lecture concept.",
        "params": widget_params,
        "time": 12.5,
        "frame": "f_000012.jpg",
    }


def _sync_video(base: Path, vid: str = "vidTEST1234", *, with_transcript: bool = True,
                with_metadata: bool = True, with_frames: bool = True,
                with_bytes: bool = True, cue: Any = None) -> Path:
    directory = base / vid
    (directory / "frames").mkdir(parents=True)
    if with_transcript:
        cues = cue if cue is not None else [
            {"start": 0.0, "end": 10.0, "text": "The rate multiplies x by two."}]
        (directory / "transcript.json").write_text(json.dumps(cues))
    if with_metadata:
        (directory / "metadata.json").write_text(json.dumps({"duration": 60.0}))
    if with_frames:
        (directory / "frames.json").write_text(json.dumps(
            [{"time": 0.0, "file": "f_000000.jpg"}]))
        if with_bytes:
            (directory / "frames" / "f_000000.jpg").write_bytes(b"\xff\xd8\xff\xd9")
    return directory


def _codes(diagnostics: list[contracts.Diagnostic]) -> set[str]:
    return {str(item.get("code")) for item in diagnostics}


def _errors(diagnostics: list[contracts.Diagnostic]) -> list[contracts.Diagnostic]:
    return contracts.error_diagnostics(diagnostics)


@pytest.mark.parametrize("kind", contracts.WIDGET_KINDS)
def test_validate_spec_accepts_every_widget_kind_and_legacy_version(kind: str) -> None:
    spec = _valid_kind_spec(kind)
    assert _errors(contracts.validate_spec(spec)) == []
    assert analyze.valid(spec)
    versioned = {**spec, "schema_version": contracts.SCHEMA_VERSION, "id": "w-1"}
    assert _errors(contracts.validate_spec(versioned)) == []
    assert json.loads(json.dumps(versioned)) == versioned


def test_validate_spec_reports_missing_invalid_and_unknown_fields() -> None:
    good = _valid_kind_spec("softmax")
    for field in ("title", "explanation", "time", "frame", "params", "widget"):
        missing = {k: v for k, v in good.items() if k != field}
        assert contracts.has_errors(contracts.validate_spec(missing)), field
    invalid = {
        **good,
        "title": "   ",
        "explanation": 42,
        "time": math.nan,
        "frame": "",
        "has_concept": "yes",
        "schema_version": "widget-spec-v999",
        "extra_top_level": True,
    }
    codes = _codes(contracts.validate_spec(invalid))
    assert {"invalid_field", "invalid_timestamp", "invalid_frame",
            "unsupported_schema_version", "unknown_field"} <= codes
    unknown_kind = {**good, "widget": "quantum_flux"}
    assert "unknown_widget" in _codes(contracts.validate_spec(unknown_kind))
    negative = {**good, "time": -1.0}
    assert "invalid_timestamp" in _codes(contracts.validate_spec(negative))
    no_concept = {**good, "has_concept": False}
    assert "no_concept" in _codes(contracts.validate_spec(no_concept))
    assert not analyze.valid(no_concept)


@pytest.mark.parametrize("kind,params", [
    ("matrix_mul", {"a": [[1, 2], [3]], "b": [[1], [2]]}),
    ("matrix_mul", {"a": [[1, 2]], "b": [[1, 2]]}),
    ("matrix_mul", {"a": [[1, 2]], "b": [[1], [math.inf]]}),
    ("attention", {"q": [[1, 2]], "k": [[1, 2, 3]]}),
    ("attention", {"q": [[1, 2]], "k": [[1, 2]], "v": [[3, 4], [5, 6]]}),
    ("softmax", {"logits": [1.0]}),
    ("softmax", {"logits": [1.0, 2.0], "temperature": 0}),
    ("softmax", {"logits": [1.0, "two"]}),
    ("function_plot", {"expr": "   "}),
    ("function_plot", {"expr": "x", "sliders": [{"name": "a", "min": 5, "max": 1, "value": 2}]}),
    ("function_plot", {"expr": "x", "sliders": [{"name": "a"}, {"name": "a"}]}),
    ("notebook", {"cells": []}),
    ("notebook", {"cells": ["if True:\n  print(1)\n print(2)"]}),
    ("notebook", {"cells": [""]}),
    ("spreadsheet", {"cells": [[]]}),
    ("spreadsheet", {"cells": [["a"]], "features": ["not_a_feature"]}),
    ("spreadsheet", {"cells": [["a"]], "highlight": {"row": 3, "col": 0}}),
    ("spreadsheet", {"cells": [[{"nested": 1}]]}),
    ("flashcard", {"back": "   "}),
    ("flashcard", {"front": "Prompt", "back": "Answer", "media": {"start": 4, "end": 2}}),
    ("conjugation", {
        "lemma": "hablar", "language": "Spanish", "headword": "hablar", "forms": [],
    }),
])
def test_invalid_params_per_widget_kind_rejected(kind: str, params: dict[str, Any]) -> None:
    spec = _valid_kind_spec(kind, **params)
    diagnostics = contracts.validate_spec(spec)
    assert contracts.has_errors(diagnostics), (kind, params, diagnostics)
    assert not analyze.valid(spec)


def test_notebook_cell_titles_contract_validation() -> None:
    cells = ["print(a)", "print(a * 2)"]
    good = _valid_kind_spec("notebook", cells=cells, cell_titles=["Print rate", "Double rate"])
    assert _errors(contracts.validate_spec(good)) == []
    optional = _valid_kind_spec("notebook", cells=cells)
    assert _errors(contracts.validate_spec(optional)) == []
    single = _valid_kind_spec("notebook", cells=["print(a)"])
    assert _errors(contracts.validate_spec(single)) == []
    bad_titles: list[Any] = [
        "Print rate",
        ["Print rate"],
        ["Print rate", ""],
        ["Print rate", 3],
    ]
    for titles in bad_titles:
        spec = _valid_kind_spec("notebook", cells=cells, cell_titles=titles)
        diagnostics = contracts.validate_spec(spec)
        matching = [
            item for item in diagnostics
            if item.get("code") == "invalid_field"
            and item.get("field") == "cell_titles"
        ]
        assert matching, (titles, diagnostics)
        assert not analyze.valid(spec)


def test_analyze_valid_still_accepts_legacy_placement_less_specs() -> None:
    legacy = {
        "has_concept": True,
        "widget": "spreadsheet",
        "params": {"cells": [["Month", "Sales"], ["Jan", 100]]},
    }
    assert analyze.valid(legacy)
    assert _errors(contracts.validate_spec(legacy, require_placement=False)) == []
    assert contracts.has_errors(contracts.validate_spec(legacy))


def test_check_analysis_inputs_healthy_and_fallbacks(tmp_path: Path) -> None:
    directory = _sync_video(tmp_path)
    assert contracts.check_analysis_inputs("vidTEST1234", tmp_path) == []
    (directory / "metadata.json").unlink()
    derived = contracts.check_analysis_inputs("vidTEST1234", tmp_path)
    assert _errors(derived) == []


def test_check_analysis_inputs_missing_corrupt_transcript_and_cues(tmp_path: Path) -> None:
    directory = _sync_video(tmp_path)
    (directory / "transcript.json").unlink()
    assert "missing_transcript" in _codes(
        contracts.check_analysis_inputs("vidTEST1234", tmp_path))
    (directory / "transcript.json").write_text("{not json")
    assert "corrupt_transcript" in _codes(
        contracts.check_analysis_inputs("vidTEST1234", tmp_path))
    (directory / "transcript.json").write_text("[]")
    assert "missing_transcript" in _codes(
        contracts.check_analysis_inputs("vidTEST1234", tmp_path))
    bad_cue = [{"start": 10, "end": 5, "text": "reversed"}]
    (directory / "transcript.json").write_text(json.dumps(bad_cue))
    assert "invalid_transcript_cue" in _codes(
        contracts.check_analysis_inputs("vidTEST1234", tmp_path))
    (directory / "transcript.json").write_text(json.dumps([{"start": 0, "text": ""}]))
    codes = _codes(contracts.check_analysis_inputs("vidTEST1234", tmp_path))
    assert {"invalid_transcript_cue", "missing_transcript"} <= codes


def test_check_analysis_inputs_missing_duration_frames_and_bytes(tmp_path: Path) -> None:
    directory = _sync_video(tmp_path, with_transcript=False, with_metadata=False)
    (directory / "transcript.json").write_text("[]")
    codes = _codes(contracts.check_analysis_inputs("vidTEST1234", tmp_path))
    assert {"missing_transcript", "missing_duration"} <= codes
    (directory / "frames" / "f_000000.jpg").write_bytes(b"")
    assert "missing_frame_bytes" in _codes(
        contracts.check_analysis_inputs("vidTEST1234", tmp_path))
    (directory / "frames.json").write_text("{}")
    assert "invalid_frames" in _codes(
        contracts.check_analysis_inputs("vidTEST1234", tmp_path))
    (directory / "frames.json").write_text(json.dumps([{"time": "soon", "file": "x.jpg"}]))
    assert "invalid_frame_entry" in _codes(
        contracts.check_analysis_inputs("vidTEST1234", tmp_path))


def test_check_analysis_inputs_remote_storage_fallback(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _sync_video(tmp_path, with_bytes=False)
    monkeypatch.setattr(contracts, "_frame_available_remote", lambda video_id, name: True)
    diagnostics = contracts.check_analysis_inputs("vidTEST1234", tmp_path)
    assert "missing_frame_bytes" not in _codes(diagnostics)
    monkeypatch.setattr(contracts, "_frame_available_remote", lambda video_id, name: False)
    assert "missing_frame_bytes" in _codes(
        contracts.check_analysis_inputs("vidTEST1234", tmp_path))


def test_check_analysis_inputs_concepts_path_writable(tmp_path: Path) -> None:
    directory = _sync_video(tmp_path)
    os.chmod(directory, 0o500)
    try:
        diagnostics = contracts.check_analysis_inputs("vidTEST1234", tmp_path)
        assert "concepts_path_unwritable" in _codes(diagnostics)
    finally:
        os.chmod(directory, 0o700)


def test_persist_metadata_duration_and_provenance_preserves_fields(tmp_path: Path) -> None:
    directory = _sync_video(tmp_path, with_metadata=False)
    (directory / "metadata.json").write_text(json.dumps({"title": "Lecture"}))
    path = contracts.persist_analysis_metadata(
        "vidTEST1234", tmp_path, duration=60.0, duration_source="transcript",
        transcript_source="local", frames_source="local")
    assert path == directory / "metadata.json"
    assert path is not None
    metadata = json.loads(path.read_text())
    assert metadata["title"] == "Lecture"
    assert metadata["duration"] == 60.0
    assert metadata["duration_source"] == "transcript"
    assert metadata["transcript_source"] == "local"
    assert metadata["frames_source"] == "local"
    assert metadata["contract_version"] == contracts.SCHEMA_VERSION
