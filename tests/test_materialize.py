from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from agent import materialize

VID = "kCc8FmEb1nY"
OTHER = "fNk_zzaMoSs"
RUBRIC = "edu-meter-v1"


@pytest.fixture(autouse=True)
def _current_rubric(monkeypatch):
    monkeypatch.setattr(materialize, "current_rubric", lambda: RUBRIC)


def _write(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value))


def _video_dir(tmp_path: Path, video_id: str = VID) -> Path:
    path = tmp_path / video_id
    path.mkdir(parents=True, exist_ok=True)
    return path


def _empty_db(monkeypatch) -> None:
    monkeypatch.setattr(materialize, "_concepts_from_db", lambda video_id: [])
    monkeypatch.setattr(materialize, "_transcript_from_db", lambda video_id: [])
    monkeypatch.setattr(materialize, "_frames_from_db", lambda video_id: [])
    monkeypatch.setattr(materialize, "_video_row", lambda video_id: None)
    monkeypatch.setattr(materialize, "_eval_row", lambda video_id: None)


def _full_db(monkeypatch) -> None:
    monkeypatch.setattr(materialize, "_concepts_from_db", lambda video_id: [
        {"time": 1.0, "has_concept": True, "widget": "softmax", "frame": "f_000001.jpg"},
        {"time": 2.0, "has_concept": False, "widget": "none"},
    ])
    monkeypatch.setattr(materialize, "_transcript_from_db", lambda video_id: [
        {"start": 0.0, "end": 600.0, "text": "the lecture"},
    ])
    monkeypatch.setattr(materialize, "_frames_from_db", lambda video_id: [
        {"time": 0.0, "file": "f_000000.jpg"},
        {"time": 1.0, "file": "f_000001.jpg"},
    ])
    monkeypatch.setattr(materialize, "_video_row", lambda video_id: {
        "duration_s": 620.0, "title": "Lecture", "channel_name": "Channel",
        "chapters": [{"start": 0.0, "end": 300.0, "title": "One"}],
    })
    monkeypatch.setattr(materialize, "_eval_row", lambda video_id: {
        "status": "ok", "rubric_version": RUBRIC, "edu_meter": "7K", "score": 83,
    })


class _FakeCursor:
    def __init__(self, log: list[tuple[str, Any]]) -> None:
        self.log = log

    def __enter__(self) -> _FakeCursor:
        return self

    def __exit__(self, *args: Any) -> bool:
        return False

    def execute(self, sql: str, params: Any = None) -> None:
        self.log.append((sql, params))


class _FakeConnection:
    def __init__(self) -> None:
        self.log: list[tuple[str, Any]] = []
        self.commits = 0
        self.closed = False

    def cursor(self) -> _FakeCursor:
        return _FakeCursor(self.log)

    def commit(self) -> None:
        self.commits += 1

    def close(self) -> None:
        self.closed = True


def test_check_prefers_local_artifacts_without_reading_db(monkeypatch, tmp_path):
    video = _video_dir(tmp_path)
    _write(video / "concepts.json", [{"time": 1.0, "has_concept": True}])
    _write(video / "transcript.json", [{"start": 0.0, "end": 90.0, "text": "hi"}])
    _write(video / "chapters.json", [{"start": 0.0, "end": 90.0, "title": "Intro"}])
    _write(video / "frames.json", [{"time": 0.0, "file": "f_000000.jpg"}])
    _write(video / "frames" / "f_000000.jpg", "not-json")
    _write(video / "metadata.json", {"duration": 90.0, "title": "Local title"})
    _write(video / "eval.json", {"status": "ok", "rubric_version": RUBRIC,
                                 "edu_meter": "7K", "score": 83})
    calls: list[str] = []
    monkeypatch.setattr(materialize, "_concepts_from_db",
                        lambda video_id: calls.append("concepts") or [])
    monkeypatch.setattr(materialize, "_transcript_from_db",
                        lambda video_id: calls.append("transcript") or [])
    monkeypatch.setattr(materialize, "_frames_from_db",
                        lambda video_id: calls.append("frames") or [])
    monkeypatch.setattr(materialize, "_video_row",
                        lambda video_id: calls.append("video") or None)
    monkeypatch.setattr(materialize, "_eval_row",
                        lambda video_id: calls.append("eval") or None)

    report = materialize.check_video_artifacts(VID, data_dir=tmp_path)

    assert calls == []
    assert (report.concepts_source, report.transcript_source, report.frames_source,
            report.chapters_source, report.duration_source, report.eval_source) == (
        "local", "local", "local", "local", "metadata", "local")
    assert report.specs == 1 and report.transcript_cues == 1 and report.frames_local == 1
    assert report.duration == 90.0 and report.title == "Local title"
    assert report.eval_ok and report.ready and report.publish_ready


def test_check_falls_back_to_db(monkeypatch, tmp_path):
    _full_db(monkeypatch)

    report = materialize.check_video_artifacts(VID, data_dir=tmp_path)

    assert not (tmp_path / VID).exists()
    assert report.concepts_source == "db" and report.concepts == 2 and report.specs == 1
    assert report.transcript_source == "db" and report.transcript_cues == 1
    assert report.frames_source == "db" and report.frames == 2
    assert report.chapters_source == "db" and report.chapters == 1
    assert report.duration_source == "db" and report.duration == 620.0
    assert report.title == "Lecture" and report.eval_source == "db" and report.eval_ok
    assert "frame_images_missing" in report.codes()


def test_check_reports_missing_artifacts_and_writes_nothing(tmp_path):
    report = materialize.check_video_artifacts(VID, data_dir=tmp_path, allow_db=False)

    assert not report.ready and not report.publish_ready
    assert set(report.codes()) >= {
        "data_dir_missing", "concepts_missing", "transcript_missing",
        "frames_manifest_missing", "duration_missing", "eval_missing"}
    assert not (tmp_path / VID).exists()


def test_check_empty_local_files_are_not_ready(tmp_path):
    video = _video_dir(tmp_path)
    _write(video / "concepts.json", [{"time": 0.0, "has_concept": True}])
    _write(video / "transcript.json", [])
    _write(video / "frames.json", [])
    _write(video / "metadata.json", {"duration": 60.0})

    report = materialize.check_video_artifacts(VID, data_dir=tmp_path, allow_db=False)

    assert "transcript_missing" in report.codes()
    assert "frames_manifest_missing" in report.codes()
    assert not report.ready


def test_check_uses_db_title_when_metadata_lacks_one(monkeypatch, tmp_path):
    video = _video_dir(tmp_path)
    _write(video / "metadata.json", {"duration": 60.0})
    _empty_db(monkeypatch)
    monkeypatch.setattr(materialize, "_video_row", lambda video_id: {
        "title": "DB title", "duration_s": 90.0, "channel_name": "C", "chapters": []})

    report = materialize.check_video_artifacts(VID, data_dir=tmp_path)

    assert report.title == "DB title"
    assert (report.duration, report.duration_source) == (60.0, "metadata")


def test_duration_falls_back_to_transcript_then_frames(tmp_path):
    video = _video_dir(tmp_path)
    _write(video / "transcript.json", [{"start": 0.0, "end": 120.0, "text": "hi"}])
    from_transcript = materialize.check_video_artifacts(
        VID, data_dir=tmp_path, allow_db=False)
    assert (from_transcript.duration, from_transcript.duration_source) == (120.0, "transcript")

    (video / "transcript.json").unlink()
    _write(video / "frames.json", [{"time": 0.0, "file": "f_000000.jpg"},
                                   {"time": 240.0, "file": "f_000240.jpg"}])
    from_frames = materialize.check_video_artifacts(VID, data_dir=tmp_path, allow_db=False)
    assert (from_frames.duration, from_frames.duration_source) == (240.0, "frames")


def test_materialize_fetches_storage_frames_and_keeps_missing(monkeypatch, tmp_path):
    video = _video_dir(tmp_path)
    _write(video / "frames.json", [{"time": 0.0, "file": "f_000000.jpg"},
                                   {"time": 1.0, "file": "f_000001.jpg"}])
    _empty_db(monkeypatch)
    monkeypatch.setattr(materialize.storage, "fetch_frame",
                        lambda video_id, name: b"jpeg" if name == "f_000000.jpg" else None)

    result = materialize.materialize_video(VID, data_dir=tmp_path)

    assert (video / "frames" / "f_000000.jpg").read_bytes() == b"jpeg"
    assert not (video / "frames" / "f_000001.jpg").exists()
    assert result.frame_fetches == 1
    assert result.frame_failures == ["f_000001.jpg"]
    assert result.readiness is not None and result.readiness.frames_local == 1
    assert "frame_images_partial" in result.readiness.codes()


def test_materialize_never_overwrites_existing_concepts(monkeypatch, tmp_path):
    video = _video_dir(tmp_path)
    local = [{"time": 0.0, "has_concept": True, "title": "local"}]
    _write(video / "concepts.json", local)
    _empty_db(monkeypatch)
    monkeypatch.setattr(materialize, "_concepts_from_db",
                        lambda video_id: [{"time": 9.0, "has_concept": True, "title": "db"}])

    kept = materialize.materialize_video(VID, data_dir=tmp_path)
    assert json.loads((video / "concepts.json").read_text()) == local
    assert "concepts.json" in kept.skipped
    assert "concepts.json" not in kept.written

    replaced = materialize.materialize_video(
        VID, data_dir=tmp_path, overwrite_concepts=True)
    assert json.loads((video / "concepts.json").read_text())[0]["title"] == "db"
    assert "concepts.json" in replaced.written


def test_materialize_dry_run_plans_without_writing_or_fetching(monkeypatch, tmp_path):
    _full_db(monkeypatch)
    monkeypatch.setattr(materialize.storage, "fetch_frame",
                        lambda video_id, name: pytest.fail("dry run fetched a frame"))

    result = materialize.materialize_video(VID, data_dir=tmp_path, dry_run=True)

    assert not (tmp_path / VID).exists()
    assert set(result.planned) >= {"concepts.json", "transcript.json", "metadata.json",
                                   "chapters.json", "frames.json"}
    assert result.written == [] and result.frame_fetches == 0
    assert result.frames_planned == 2 and result.readiness is None


def test_catalog_upsert_requires_current_ok_eval(monkeypatch, tmp_path):
    video = _video_dir(tmp_path)
    _write(video / "metadata.json", {"duration": 620.4, "title": "Lecture",
                                     "channel": "Channel", "published": "2026-01-02"})
    _empty_db(monkeypatch)
    connection = _FakeConnection()
    monkeypatch.setattr(materialize, "_catalog_connect", lambda: connection)

    no_eval = materialize.sync_catalog_video(VID, data_dir=tmp_path)
    assert no_eval.reason == "no EDU-METER eval" and connection.log == []

    _write(video / "eval.json", {"status": "ok", "rubric_version": "edu-meter-v0",
                                 "edu_meter": "7K", "score": 83})
    stale = materialize.sync_catalog_video(VID, data_dir=tmp_path)
    assert "stale rubric" in stale.reason and connection.log == []

    forced_connection = _FakeConnection()
    monkeypatch.setattr(materialize, "_catalog_connect", lambda: forced_connection)
    forced = materialize.sync_catalog_video(VID, data_dir=tmp_path, force=True)
    assert forced.upserted and forced_connection.commits == 1
    monkeypatch.setattr(materialize, "_catalog_connect", lambda: connection)

    _write(video / "eval.json", {"status": "ok", "rubric_version": RUBRIC,
                                 "edu_meter": "7K", "score": 83})
    upserted = materialize.sync_catalog_video(VID, data_dir=tmp_path)

    assert upserted.upserted and connection.commits == 1 and connection.closed
    sql, params = connection.log[0]
    assert "insert into catalog_video" in sql
    assert params == (VID, "Lecture", "Channel", 620, "2026-01-02")


def test_materialize_is_idempotent(monkeypatch, tmp_path):
    _full_db(monkeypatch)
    fetches: list[str] = []
    monkeypatch.setattr(materialize.storage, "fetch_frame",
                        lambda video_id, name: fetches.append(name) or b"jpeg")

    first = materialize.materialize_video(VID, data_dir=tmp_path)
    assert set(first.written) >= {"concepts.json", "transcript.json", "metadata.json",
                                  "chapters.json", "frames.json"}
    assert first.frame_fetches == 2

    second = materialize.materialize_video(VID, data_dir=tmp_path)
    assert second.written == [] and second.planned == [] and second.frame_fetches == 0
    assert set(second.skipped) >= {"concepts.json", "transcript.json", "metadata.json",
                                   "chapters.json", "frames.json"}
    assert fetches == ["f_000000.jpg", "f_000001.jpg"]
    assert second.readiness is not None and second.readiness.frames_local == 2


def test_seed_evals_dry_run_and_write(monkeypatch, tmp_path):
    backlog = tmp_path / "backlog.json"
    _write(backlog, {"results": [
        {"vid": VID, "rubric_version": RUBRIC, "status": "ok",
         "edu_meter": "7K", "score": 83, "subscores": {}},
        {"vid": OTHER, "rubric_version": "edu-meter-v0", "status": "ok",
         "edu_meter": "4K", "score": 50},
        {"vid": "short", "rubric_version": RUBRIC, "status": "ok",
         "edu_meter": "1K", "score": 10},
    ]})
    monkeypatch.setattr(materialize, "_seed_connect",
                        lambda db_url: pytest.fail("dry run connected to a DB"))

    dry = materialize.seed_evals(backlog)
    assert dry.dry_run and [row["vid"] for row in dry.planned] == [VID]
    assert {row["reason"] for row in dry.skipped} == {"stale rubric edu-meter-v0", "invalid vid"}

    connection = _FakeConnection()
    saved: list[str] = []
    monkeypatch.setattr(materialize, "_seed_connect", lambda db_url: connection)
    monkeypatch.setattr(materialize, "_save_eval_row",
                        lambda conn, row: saved.append(str(row["vid"])))
    written = materialize.seed_evals(backlog, dry_run=False)

    assert written.written == [VID] and written.error == "" and saved == [VID]


def test_seed_evals_rejects_ok_without_meter(tmp_path):
    source = tmp_path / "eval.json"
    _write(source, {"vid": VID, "rubric_version": RUBRIC, "status": "ok", "score": 80})

    result = materialize.seed_evals(source)

    assert result.planned == []
    assert result.skipped[0]["reason"] == "status ok without edu_meter"


def test_analyzed_ids_and_audit_are_read_only(monkeypatch, tmp_path):
    _write(_video_dir(tmp_path) / "concepts.json", [{"time": 0.0, "has_concept": True}])
    (tmp_path / "not-a-video").mkdir()
    monkeypatch.setattr(materialize, "_db_rows",
                        lambda query, params: [{"video_id": OTHER}])

    ids = materialize.analyzed_video_ids(data_dir=tmp_path)
    assert ids == [VID, OTHER]

    manifest = tmp_path / "candidates.json"
    _write(manifest, {"candidates": [{"vid": VID}, {"vid": OTHER}, {"vid": "bad"}]})
    assert materialize.manifest_video_ids(manifest) == [VID, OTHER]

    report = materialize.audit_videos([VID, OTHER], data_dir=tmp_path, allow_db=False)
    assert [video.video_id for video in report.videos] == [VID, OTHER]
    assert report.missing_transcripts == [VID, OTHER]
    assert report.missing_duration == [VID, OTHER]
    assert (tmp_path / VID / "concepts.json").exists()
