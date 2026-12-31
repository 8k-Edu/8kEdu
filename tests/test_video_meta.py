import json
from pathlib import Path

import pytest

from agent import video_meta

SAMPLE_METADATA = Path(__file__).resolve().parent.parent / "data" / "GC_Szxdqh2Y" / "metadata.json"


def test_video_meta_round_trips_the_committed_metadata_shape() -> None:
    raw = json.loads(SAMPLE_METADATA.read_text())

    meta = video_meta.VideoMeta.from_io(raw)

    assert meta.duration == raw["duration"]
    assert meta.to_io() == raw


def test_video_meta_round_trips_typed_fields_and_preserves_unknown_keys() -> None:
    raw = {
        "duration": 90.0,
        "duration_source": "metadata",
        "title": "Lecture",
        "channel": "Channel",
        "tags": ["math", "graphs"],
        "categories": ["education"],
        "detection": {"subject": "math", "confidence": 0.9, "extra_key": True},
        "contract_version": "widget-spec-v2",
        "source": "upload",
    }

    meta = video_meta.VideoMeta.from_io(raw)

    assert meta.title == "Lecture"
    assert meta.tags == ["math", "graphs"]
    assert meta.detection is not None and meta.detection.subject == "math"
    assert meta.extra == {"contract_version": "widget-spec-v2", "source": "upload"}
    assert meta.to_io() == raw


def test_video_meta_rejects_wrong_typed_known_fields() -> None:
    with pytest.raises(video_meta.VideoMetaError):
        video_meta.VideoMeta.from_io({"duration": "long"})
    with pytest.raises(video_meta.VideoMetaError):
        video_meta.VideoMeta.from_io({"title": 7})
    with pytest.raises(video_meta.VideoMetaError):
        video_meta.VideoMeta.from_io({"tags": ["ok", 3]})


def test_load_cues_normalizes_legacy_missing_end_and_writer_emits_it(tmp_path: Path) -> None:
    (tmp_path / "transcript.json").write_text(json.dumps([
        {"start": 2.5, "text": "legacy cue"},
        {"start": 4.0, "end": 5.5, "text": "explicit cue"},
    ]))

    cues = video_meta.load_cues(tmp_path)

    assert cues == [
        {"start": 2.5, "end": 2.5, "text": "legacy cue"},
        {"start": 4.0, "end": 5.5, "text": "explicit cue"},
    ]
    video_meta.write_cues(tmp_path, [{"start": 7.0, "text": "written"}])
    stored = json.loads((tmp_path / "transcript.json").read_text())
    assert stored == [{"start": 7.0, "end": 7.0, "text": "written"}]
    assert not list(tmp_path.glob(".transcript.json.*"))


def test_typed_loaders_reject_malformed_entries_with_index(tmp_path: Path) -> None:
    (tmp_path / "frames.json").write_text(json.dumps([
        {"time": 1.0, "file": "f_000001.jpg"},
        {"time": "soon", "file": "f_000002.jpg"},
    ]))
    with pytest.raises(video_meta.ArtifactInvalid) as frames_error:
        video_meta.load_frames(tmp_path)
    assert frames_error.value.issues[0].index == 1
    assert frames_error.value.issues[0].field == "frames"

    (tmp_path / "chapters.json").write_text(json.dumps([
        {"start": 1.0, "end": 2.0, "title": "Intro"},
        {"start": 3.0, "title": "Still going"},
    ]))
    assert video_meta.load_chapters(tmp_path) == [
        {"start": 1.0, "end": 2.0, "title": "Intro"},
        {"start": 3.0, "end": None, "title": "Still going"},
    ]

    (tmp_path / "transcript.json").write_text("{not json")
    with pytest.raises(video_meta.ArtifactCorrupt):
        video_meta.load_cues(tmp_path)

    (tmp_path / "metadata.json").write_text(json.dumps({"duration": "bad"}))
    with pytest.raises(video_meta.VideoMetaError):
        video_meta.load_video_meta(tmp_path)


def test_missing_artifacts_load_as_empty_and_writes_round_trip(tmp_path: Path) -> None:
    assert video_meta.load_video_meta(tmp_path) == video_meta.VideoMeta()
    assert video_meta.load_cues(tmp_path) == []
    assert video_meta.load_frames(tmp_path) == []
    assert video_meta.load_chapters(tmp_path) == []

    meta = video_meta.VideoMeta(title="T", extra={"custom": 1})
    video_meta.write_video_meta(tmp_path, meta)
    assert video_meta.load_video_meta(tmp_path).to_io() == {"title": "T", "custom": 1}
    video_meta.write_chapters(tmp_path, [{"start": 0.0, "end": None, "title": "Intro"}])
    assert video_meta.load_chapters(tmp_path) == [
        {"start": 0.0, "end": None, "title": "Intro"}]
