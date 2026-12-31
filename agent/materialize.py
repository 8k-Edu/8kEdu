"""Artifact materialization."""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import tempfile
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TypeVar, cast

import psycopg2
import psycopg2.extras

from agent import db, storage, video_page
from agent._paths import contained
from agent.contracts import DurationSource
from agent.video_meta import (
    ArtifactCorrupt,
    ArtifactError,
    ArtifactInvalid,
    Chapter,
    Cue,
    Frame,
    VideoMeta,
    load_chapters,
    load_cues,
    load_frames,
    load_video_meta,
    normalize_chapters,
    normalize_cues,
    normalize_frames,
    write_chapters,
    write_cues,
    write_frames,
    write_video_meta,
)

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
EVALS_DIR = DATA_DIR / "evals"
DEFAULT_CANDIDATES = EVALS_DIR / "m3-candidates-v1.json"
DEFAULT_BACKLOG = EVALS_DIR / "backlog-v1.json"

CATALOG_VIDEO_SQL = (
    "insert into catalog_video (vid, title, channel_name, duration_s, published) "
    "values (%s,%s,%s,%s,%s) on conflict (vid) do update set "
    "title=coalesce(nullif(excluded.title, ''), catalog_video.title), "
    "channel_name=coalesce(nullif(excluded.channel_name, ''), catalog_video.channel_name), "
    "duration_s=coalesce(excluded.duration_s, catalog_video.duration_s), "
    "published=coalesce(excluded.published, catalog_video.published)"
)

T = TypeVar("T")


@dataclass(frozen=True)
class Diagnostic:
    code: str
    message: str
    blocking: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, "blocking": self.blocking}


@dataclass
class Readiness:
    video_id: str
    video_dir: Path
    data_dir_exists: bool = False
    concepts: int = 0
    specs: int = 0
    concepts_source: str = ""
    transcript_cues: int = 0
    transcript_source: str = ""
    chapters: int = 0
    chapters_source: str = ""
    frames: int = 0
    frames_source: str = ""
    frames_local: int = 0
    frames_remote: int = 0
    duration: float | None = None
    duration_source: DurationSource | str = DurationSource.NONE
    title: str = ""
    eval_status: str = ""
    eval_rubric: str = ""
    eval_meter: str = ""
    eval_score: float | None = None
    eval_source: str = ""
    eval_current: bool = False
    diagnostics: list[Diagnostic] = field(default_factory=list)

    @property
    def frame_bytes(self) -> int:
        return self.frames_local + self.frames_remote

    @property
    def ready(self) -> bool:
        return not any(diagnostic.blocking for diagnostic in self.diagnostics)

    @property
    def eval_ok(self) -> bool:
        return (self.eval_status == "ok" and self.eval_current
                and bool(self.eval_meter) and self.eval_score is not None)

    @property
    def publish_ready(self) -> bool:
        return self.ready and self.eval_ok

    def codes(self) -> list[str]:
        return [diagnostic.code for diagnostic in self.diagnostics]

    def to_dict(self) -> dict[str, Any]:
        return {
            "video_id": self.video_id,
            "video_dir": str(self.video_dir),
            "data_dir_exists": self.data_dir_exists,
            "concepts": self.concepts,
            "specs": self.specs,
            "concepts_source": self.concepts_source,
            "transcript_cues": self.transcript_cues,
            "transcript_source": self.transcript_source,
            "chapters": self.chapters,
            "chapters_source": self.chapters_source,
            "frames": self.frames,
            "frames_source": self.frames_source,
            "frames_local": self.frames_local,
            "frames_remote": self.frames_remote,
            "frame_bytes": self.frame_bytes,
            "duration": self.duration,
            "duration_source": self.duration_source,
            "title": self.title,
            "eval_status": self.eval_status,
            "eval_rubric": self.eval_rubric,
            "eval_meter": self.eval_meter,
            "eval_score": self.eval_score,
            "eval_source": self.eval_source,
            "eval_ok": self.eval_ok,
            "ready": self.ready,
            "publish_ready": self.publish_ready,
            "diagnostics": [diagnostic.to_dict() for diagnostic in self.diagnostics],
        }


@dataclass
class CatalogResult:
    video_id: str
    dry_run: bool
    upserted: bool = False
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"video_id": self.video_id, "dry_run": self.dry_run,
                "upserted": self.upserted, "reason": self.reason}


@dataclass
class MaterializeResult:
    video_id: str
    dry_run: bool
    written: list[str] = field(default_factory=list)
    planned: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    frame_fetches: int = 0
    frames_planned: int = 0
    frame_failures: list[str] = field(default_factory=list)
    diagnostics: list[Diagnostic] = field(default_factory=list)
    readiness: Readiness | None = None
    catalog: CatalogResult | None = None

    @property
    def blocking(self) -> list[Diagnostic]:
        return [diagnostic for diagnostic in self.diagnostics if diagnostic.blocking]

    def to_dict(self) -> dict[str, Any]:
        return {
            "video_id": self.video_id,
            "dry_run": self.dry_run,
            "written": self.written,
            "planned": self.planned,
            "skipped": self.skipped,
            "frame_fetches": self.frame_fetches,
            "frames_planned": self.frames_planned,
            "frame_failures": self.frame_failures,
            "diagnostics": [diagnostic.to_dict() for diagnostic in self.diagnostics],
            "readiness": self.readiness.to_dict() if self.readiness is not None else None,
            "catalog": self.catalog.to_dict() if self.catalog is not None else None,
        }


@dataclass
class AuditReport:
    videos: list[Readiness] = field(default_factory=list)
    diagnostics: list[Diagnostic] = field(default_factory=list)

    def _missing(self, predicate: Callable[[Readiness], bool]) -> list[str]:
        return [video.video_id for video in self.videos if predicate(video)]

    @property
    def missing_transcripts(self) -> list[str]:
        return self._missing(lambda video: video.transcript_cues == 0)

    @property
    def missing_frames(self) -> list[str]:
        return self._missing(lambda video: video.frames == 0 or video.frame_bytes == 0)

    @property
    def missing_duration(self) -> list[str]:
        return self._missing(lambda video: video.duration is None)

    @property
    def missing_evals(self) -> list[str]:
        return self._missing(lambda video: not video.eval_ok)

    def to_dict(self) -> dict[str, Any]:
        return {
            "videos": [video.to_dict() for video in self.videos],
            "missing_transcripts": self.missing_transcripts,
            "missing_frames": self.missing_frames,
            "missing_duration": self.missing_duration,
            "missing_evals": self.missing_evals,
            "diagnostics": [diagnostic.to_dict() for diagnostic in self.diagnostics],
        }


@dataclass
class SeedResult:
    source: str
    dry_run: bool
    rubric_version: str
    planned: list[dict[str, Any]] = field(default_factory=list)
    skipped: list[dict[str, str]] = field(default_factory=list)
    written: list[str] = field(default_factory=list)
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"source": self.source, "dry_run": self.dry_run,
                "rubric_version": self.rubric_version, "planned": self.planned,
                "skipped": self.skipped, "written": self.written, "error": self.error}


def current_rubric() -> str:
    from agent.quality import RUBRIC_VERSION
    return RUBRIC_VERSION


def _short_error(error: BaseException) -> str:
    text = " ".join(str(error).split())
    return f"{type(error).__name__}: {text[:160]}" if text else type(error).__name__


def _as_float(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        try:
            value = float(value)
        except ValueError:
            return None
    if not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _load(path: Path) -> tuple[str, Any]:
    if not path.exists():
        return "missing", None
    try:
        return "ok", json.loads(path.read_text())
    except (OSError, ValueError):
        return "invalid", None


def _spec_rows(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    return [dict(item) for item in raw if isinstance(item, Mapping)]


def _count_specs(rows: Sequence[Mapping[str, Any]]) -> int:
    if any("has_concept" in row for row in rows):
        return sum(1 for row in rows if row.get("has_concept"))
    return len(rows)


def _frame_rows(raw: Any) -> list[Frame]:
    try:
        return normalize_frames(raw, basename=True, sort=True)
    except ArtifactInvalid as error:
        partial = error.partial if isinstance(error.partial, list) else []
        rows = [cast(Frame, item) for item in partial if isinstance(item, dict)]
        rows.sort(key=lambda row: (row["time"], row["file"]))
        return rows


def _cues(raw: Any) -> list[Cue]:
    try:
        return normalize_cues(raw)
    except ArtifactInvalid as error:
        partial = error.partial if isinstance(error.partial, list) else []
        return [item for item in partial if isinstance(item, dict)]


def _json_bytes(value: Any) -> bytes:
    return json.dumps(value, indent=1, default=str).encode()


def _write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.",
                                         suffix=".tmp")
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def _db_rows(query: str, params: tuple[Any, ...]) -> list[dict[str, Any]]:
    with db.conn() as connection:
        with connection.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cursor:
            cursor.execute(query, params)
            return [dict(row) for row in cursor.fetchall()]


def _concepts_from_db(video_id: str) -> list[dict[str, Any]]:
    rows = _db_rows("select spec from concepts where video_id=%s order by t_s, id",
                    (video_id,))
    specs: list[dict[str, Any]] = []
    for row in rows:
        raw = row.get("spec")
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except ValueError:
                continue
        if isinstance(raw, Mapping):
            specs.append(dict(raw))
    return specs


def _video_row(video_id: str) -> dict[str, Any] | None:
    rows = _db_rows(
        "select duration_s, title, channel_name, chapters from videos where video_id=%s",
        (video_id,))
    return rows[0] if rows else None


def _eval_row(video_id: str) -> dict[str, Any] | None:
    rows = _db_rows(
        "select vid, rubric_version, status, score, edu_meter, evidence "
        "from public.video_evals where vid=%s and status='ok' and edu_meter is not null "
        "order by (rubric_version = %s) desc, created_at desc limit 1",
        (video_id, current_rubric()))
    return rows[0] if rows else None


def _db_read(diagnostics: list[Diagnostic], read: Callable[[], T]) -> T | None:
    try:
        return read()
    except Exception as error:
        if not any(diagnostic.code == "db_unavailable" for diagnostic in diagnostics):
            diagnostics.append(Diagnostic(
                "db_unavailable", f"database read failed: {_short_error(error)}",
                blocking=False))
        return None


def _transcript_from_db(video_id: str) -> list[Cue] | None:
    cues = db.get_transcript(video_id)
    return _cues(cues) if cues is not None else None


def _frames_from_db(video_id: str) -> list[Frame] | None:
    return _frame_rows(db.frames_manifest(video_id))


def _local_metadata(video_dir: Path) -> VideoMeta:
    try:
        return load_video_meta(video_dir)
    except ArtifactError:
        return VideoMeta()


def _local_eval(video_dir: Path) -> dict[str, Any] | None:
    status, raw = _load(video_dir / "eval.json")
    return dict(raw) if status == "ok" and isinstance(raw, Mapping) else None


def _meta_text(meta: Mapping[str, Any], *keys: str) -> str:
    for key in keys:
        value = meta.get(key)
        if isinstance(value, str):
            text: str = value
            if text.strip():
                return text.strip()
    return ""


def _eval_fields(evaluation: Mapping[str, Any] | None,
                 rubric: str) -> tuple[str, str, str, float | None, bool]:
    if evaluation is None:
        return "", "", "", None, False
    raw_status = evaluation.get("status")
    status: str = raw_status if isinstance(raw_status, str) else ""
    raw_rubric = evaluation.get("rubric_version")
    row_rubric: str = raw_rubric if isinstance(raw_rubric, str) else ""
    raw_meter = evaluation.get("edu_meter")
    meter: str = raw_meter if isinstance(raw_meter, str) else ""
    score = _as_float(evaluation.get("score"))
    return status, row_rubric, meter, score, row_rubric == rubric


def _eval_usable(evaluation: Mapping[str, Any] | None, rubric: str) -> bool:
    status, _, meter, score, is_current = _eval_fields(evaluation, rubric)
    return status == "ok" and is_current and bool(meter) and score is not None


def _eval_evidence(evaluation: Mapping[str, Any] | None) -> Mapping[str, Any]:
    if evaluation is None:
        return {}
    evidence = evaluation.get("evidence")
    if not isinstance(evidence, Mapping):
        return {}
    artifacts = evidence.get("artifacts")
    return artifacts if isinstance(artifacts, Mapping) else {}


def _chapter_rows(raw: Any) -> list[Chapter]:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return []
    if not isinstance(raw, list):
        return []
    try:
        return normalize_chapters(raw)
    except ArtifactInvalid as error:
        partial = error.partial if isinstance(error.partial, list) else []
        return [item for item in partial if isinstance(item, dict)]


def check_video_artifacts(video_id: str, *, data_dir: Path | None = None,
                          allow_db: bool = True,
                          allow_remote: bool = False) -> Readiness:
    if not video_page.is_video_id(video_id):
        raise ValueError(f"invalid video id: {video_id!r}")
    base = Path(data_dir) if data_dir is not None else DATA_DIR
    video_dir = contained(base, base / video_id)
    report = Readiness(video_id=video_id, video_dir=video_dir)
    report.data_dir_exists = video_dir.is_dir()
    if not report.data_dir_exists:
        report.diagnostics.append(Diagnostic(
            "data_dir_missing", f"no local data dir at {video_dir}"))

    status, raw = _load(video_dir / "concepts.json")
    if status == "ok" and isinstance(raw, list):
        rows = _spec_rows(raw)
        report.concepts = len(rows)
        report.specs = _count_specs(rows)
        report.concepts_source = "local"
    elif status == "invalid":
        report.diagnostics.append(Diagnostic(
            "concepts_unreadable", "concepts.json is not valid JSON", blocking=False))
    if not report.concepts_source and allow_db:
        specs = _db_read(report.diagnostics, lambda: _concepts_from_db(video_id))
        if specs is not None and len(specs) > 0:
            report.concepts = len(specs)
            report.specs = _count_specs(specs)
            report.concepts_source = "db"
    if not report.concepts_source:
        report.diagnostics.append(Diagnostic("concepts_missing", "no concepts on disk or in DB"))
    elif report.specs == 0:
        report.diagnostics.append(Diagnostic("no_specs", "concepts contain no widget specs"))

    video_row: dict[str, Any] | None = None
    video_loaded = False

    def load_video_row() -> dict[str, Any] | None:
        nonlocal video_row, video_loaded
        if not video_loaded:
            video_loaded = True
            if allow_db:
                video_row = _db_read(report.diagnostics, lambda: _video_row(video_id))
        return video_row

    transcript: list[Cue] = []
    if (video_dir / "transcript.json").exists():
        try:
            transcript = load_cues(video_dir)
            report.transcript_cues = len(transcript)
            report.transcript_source = "local"
        except ArtifactCorrupt as error:
            report.diagnostics.append(Diagnostic(
                "transcript_unreadable", f"transcript.json is not valid JSON: {_short_error(error)}",
                blocking=False))
        except ArtifactInvalid as error:
            if error.is_root:
                report.diagnostics.append(Diagnostic(
                    "transcript_unreadable", error.issues[0].message if error.issues else str(error),
                    blocking=False))
            else:
                partial = error.partial if isinstance(error.partial, list) else []
                transcript = [item for item in partial if isinstance(item, dict)]
                report.transcript_cues = len(transcript)
                report.transcript_source = "local"
    if not report.transcript_source and allow_db:
        found = _db_read(report.diagnostics, lambda: _transcript_from_db(video_id))
        if found is not None and len(found) > 0:
            transcript = found
            report.transcript_cues = len(transcript)
            report.transcript_source = "db"
    if report.transcript_cues == 0:
        report.diagnostics.append(Diagnostic("transcript_missing", "no transcript cues available"))

    chapters: list[Chapter] = []
    if (video_dir / "chapters.json").exists():
        try:
            chapters = load_chapters(video_dir)
            report.chapters = len(chapters)
            report.chapters_source = "local"
        except ArtifactCorrupt as error:
            report.diagnostics.append(Diagnostic(
                "chapters_unreadable", f"chapters.json is not valid JSON: {_short_error(error)}",
                blocking=False))
        except ArtifactInvalid as error:
            if error.is_root:
                report.diagnostics.append(Diagnostic(
                    "chapters_unreadable", error.issues[0].message if error.issues else str(error),
                    blocking=False))
            else:
                partial = error.partial if isinstance(error.partial, list) else []
                chapters = [item for item in partial if isinstance(item, dict)]
                report.chapters = len(chapters)
                report.chapters_source = "local"
    if not report.chapters_source and allow_db:
        row = load_video_row()
        if row is not None:
            chapters = _chapter_rows(row.get("chapters"))
            if chapters:
                report.chapters = len(chapters)
                report.chapters_source = "db"
    if not report.chapters_source:
        report.diagnostics.append(Diagnostic(
            "chapters_missing", "no chapters available", blocking=False))

    frames: list[Frame] = []
    if (video_dir / "frames.json").exists():
        try:
            frames = load_frames(video_dir)
            report.frames = len(frames)
            report.frames_source = "local"
        except ArtifactCorrupt as error:
            report.diagnostics.append(Diagnostic(
                "frames_unreadable", f"frames.json is not valid JSON: {_short_error(error)}",
                blocking=False))
        except ArtifactInvalid as error:
            if error.is_root:
                report.diagnostics.append(Diagnostic(
                    "frames_unreadable", error.issues[0].message if error.issues else str(error),
                    blocking=False))
            else:
                partial = error.partial if isinstance(error.partial, list) else []
                frames = [item for item in partial if isinstance(item, dict)]
                report.frames = len(frames)
                report.frames_source = "local"
    if not report.frames_source and allow_db:
        manifest = _db_read(report.diagnostics, lambda: _frames_from_db(video_id))
        if manifest is not None and len(manifest) > 0:
            frames = manifest
            report.frames = len(manifest)
            report.frames_source = "db"
    if report.frames == 0:
        report.diagnostics.append(Diagnostic(
            "frames_manifest_missing", "no frame manifest entries on disk or in DB"))

    frames_dir = video_dir / "frames"
    missing_frames: list[str] = []
    for row in frames:
        name = str(row["file"])
        if contained(frames_dir, frames_dir / name).is_file():
            report.frames_local += 1
        else:
            missing_frames.append(name)
    if allow_remote:
        for name in missing_frames:
            if _fetch_frame(video_id, name) is not None:
                report.frames_remote += 1
    if report.frames and report.frame_bytes == 0:
        report.diagnostics.append(Diagnostic(
            "frame_images_missing", f"0 of {report.frames} frame images available"))
    elif report.frames and report.frame_bytes < report.frames:
        report.diagnostics.append(Diagnostic(
            "frame_images_partial",
            f"{report.frames - report.frame_bytes} of {report.frames} frame images missing",
            blocking=False))

    meta = _local_metadata(video_dir)
    report.title = meta.title.strip()
    duration = meta.duration if meta.duration is not None and meta.duration > 0 else None
    if duration is None:
        duration = _as_float(meta.extra.get("duration_s"))
    if duration is not None:
        report.duration, report.duration_source = duration, DurationSource.METADATA
    if allow_db and (duration is None or not report.title):
        row = load_video_row()
        value = _as_float(row.get("duration_s")) if row is not None else None
        if report.duration is None and value is not None and value > 0:
            report.duration, report.duration_source = value, "db"
        if not report.title and row is not None:
            report.title = _meta_text(row, "title")
    if report.duration is None and transcript:
        ends = [cue["end"] for cue in transcript]
        if ends:
            report.duration, report.duration_source = max(ends), DurationSource.TRANSCRIPT
    if report.duration is None and frames:
        report.duration, report.duration_source = max(row["time"] for row in frames), DurationSource.FRAMES
    if report.duration is None:
        report.diagnostics.append(Diagnostic("duration_missing", "video duration unknown"))

    evaluation = _local_eval(video_dir)
    if evaluation is not None:
        report.eval_source = "local"
    elif allow_db:
        row = _db_read(report.diagnostics, lambda: _eval_row(video_id))
        if row is not None:
            evaluation = row
            report.eval_source = "db"
    rubric = current_rubric()
    status, row_rubric, meter, score, is_current = _eval_fields(evaluation, rubric)
    report.eval_status, report.eval_rubric = status, row_rubric
    report.eval_meter, report.eval_score = meter, score
    report.eval_current = is_current
    if evaluation is None:
        report.diagnostics.append(Diagnostic(
            "eval_missing", "no EDU-METER eval on disk or in DB", blocking=False))
    elif status != "ok":
        report.diagnostics.append(Diagnostic(
            "eval_not_ok", f"EDU-METER status is {status or 'unknown'}", blocking=False))
    elif not is_current:
        report.diagnostics.append(Diagnostic(
            "eval_stale", f"rubric {row_rubric or 'unknown'} != {rubric}", blocking=False))
    elif not meter:
        report.diagnostics.append(Diagnostic(
            "eval_unmetered", "EDU-METER eval has no edu_meter", blocking=False))
    return report


def _fetch_frame(video_id: str, name: str) -> bytes | None:
    try:
        return storage.fetch_frame(video_id, name)
    except Exception:
        pass
    try:
        return storage.fetch_frame(video_id, name)
    except Exception:
        return None


def materialize_video(video_id: str, *, data_dir: Path | None = None,
                      write_db: bool = True, allow_remote: bool = True,
                      dry_run: bool = False, overwrite_concepts: bool = False,
                      sync_catalog: bool = False,
                      force_catalog: bool = False) -> MaterializeResult:
    if not video_page.is_video_id(video_id):
        raise ValueError(f"invalid video id: {video_id!r}")
    base = Path(data_dir) if data_dir is not None else DATA_DIR
    video_dir = contained(base, base / video_id)
    result = MaterializeResult(video_id=video_id, dry_run=dry_run)

    def emit(name: str, path: Path, payload: Any) -> None:
        if dry_run:
            result.planned.append(name)
            return
        _write_bytes(path, _json_bytes(payload))
        result.written.append(name)

    concepts_path = video_dir / "concepts.json"
    if concepts_path.exists() and not overwrite_concepts:
        result.skipped.append("concepts.json")
    else:
        specs = _db_read(result.diagnostics, lambda: _concepts_from_db(video_id))
        if specs is not None and len(specs) > 0:
            emit("concepts.json", concepts_path, specs)
        elif concepts_path.exists():
            result.skipped.append("concepts.json")
            result.diagnostics.append(Diagnostic(
                "no_concepts_source", "DB has no concepts to replace the local file",
                blocking=False))
        else:
            result.diagnostics.append(Diagnostic(
                "concepts_missing", "no concepts on disk or in DB"))

    transcript_path = video_dir / "transcript.json"
    if transcript_path.exists():
        result.skipped.append("transcript.json")
    else:
        cues = _db_read(result.diagnostics, lambda: _transcript_from_db(video_id))
        if cues is not None and len(cues) > 0:
            if dry_run:
                result.planned.append("transcript.json")
            else:
                write_cues(video_dir, cues)
                result.written.append("transcript.json")
        else:
            result.diagnostics.append(Diagnostic(
                "transcript_missing", "no transcript cues on disk or in DB"))

    video_row: dict[str, Any] | None = None
    video_loaded = False

    def load_video_row() -> dict[str, Any] | None:
        nonlocal video_row, video_loaded
        if not video_loaded:
            video_loaded = True
            video_row = _db_read(result.diagnostics, lambda: _video_row(video_id))
        return video_row

    metadata_path = video_dir / "metadata.json"
    if metadata_path.exists():
        result.skipped.append("metadata.json")
    else:
        row = load_video_row()
        meta = VideoMeta()
        if row is not None:
            duration = _as_float(row.get("duration_s"))
            if duration is not None and duration > 0:
                meta.duration = round(duration, 3)
            title = _meta_text(row, "title")
            if title:
                meta.title = title
            channel = _meta_text(row, "channel_name")
            if channel:
                meta.channel = channel
        if meta.to_io():
            if dry_run:
                result.planned.append("metadata.json")
            else:
                write_video_meta(video_dir, meta)
                result.written.append("metadata.json")
        else:
            result.diagnostics.append(Diagnostic(
                "metadata_missing", "no duration or title on disk or in DB",
                blocking=False))

    chapters_path = video_dir / "chapters.json"
    if chapters_path.exists():
        result.skipped.append("chapters.json")
    else:
        row = load_video_row()
        chapters = _chapter_rows(row.get("chapters")) if row is not None else []
        if chapters:
            if dry_run:
                result.planned.append("chapters.json")
            else:
                write_chapters(video_dir, chapters)
                result.written.append("chapters.json")
        else:
            result.diagnostics.append(Diagnostic(
                "chapters_missing", "no chapters on disk or in DB", blocking=False))

    frames_path = video_dir / "frames.json"
    frames: list[Frame] = []
    if frames_path.exists():
        result.skipped.append("frames.json")
        try:
            frames = load_frames(video_dir)
        except ArtifactError:
            frames = []
    else:
        manifest = _db_read(result.diagnostics, lambda: _frames_from_db(video_id))
        if manifest is not None and len(manifest) > 0:
            frames = manifest
            if dry_run:
                result.planned.append("frames.json")
            else:
                write_frames(video_dir, manifest)
                result.written.append("frames.json")
    if not frames:
        result.diagnostics.append(Diagnostic(
            "frames_manifest_missing", "no frame manifest entries on disk or in DB"))

    frames_dir = video_dir / "frames"
    for row in frames:
        name = str(row["file"])
        target = contained(frames_dir, frames_dir / name)
        if target.is_file():
            continue
        if dry_run:
            result.frames_planned += 1
            continue
        if not allow_remote:
            result.frame_failures.append(name)
            continue
        data = _fetch_frame(video_id, name)
        if data is None:
            result.frame_failures.append(name)
            continue
        _write_bytes(target, data)
        result.frame_fetches += 1
    if result.frame_failures:
        result.diagnostics.append(Diagnostic(
            "frame_images_missing",
            f"{len(result.frame_failures)} frame image(s) unavailable"))

    if not dry_run:
        result.readiness = check_video_artifacts(video_id, data_dir=base, allow_db=False,
                                                 allow_remote=False)

    if sync_catalog:
        if dry_run:
            result.catalog = sync_catalog_video(video_id, data_dir=base, dry_run=True,
                                                force=force_catalog)
        elif not write_db:
            result.diagnostics.append(Diagnostic(
                "db_writes_disabled", "catalog sync skipped: DB writes disabled",
                blocking=False))
        else:
            result.catalog = sync_catalog_video(video_id, data_dir=base, dry_run=False,
                                                force=force_catalog)
    return result


def _catalog_connect() -> Any:
    from catalog import store
    return store.connect()


def _catalog_fields(video_id: str, video_dir: Path,
                    evaluation: Mapping[str, Any] | None,
                    allow_db: bool) -> tuple[str, str, float | None, str | None]:
    meta = _local_metadata(video_dir)
    title = meta.title.strip()
    channel = (meta.channel or str(meta.extra.get("channel_name") or "")).strip()
    duration = meta.duration if meta.duration is not None and meta.duration > 0 else None
    raw_published = meta.extra.get("published")
    published: str | None = raw_published if isinstance(raw_published, str) else None
    if (not title or not channel or duration is None) and allow_db:
        try:
            row = _video_row(video_id)
        except Exception:
            row = None
        if row is not None:
            title = title or _meta_text(row, "title")
            channel = channel or _meta_text(row, "channel_name")
            if duration is None:
                value = _as_float(row.get("duration_s"))
                duration = value if value is not None and value > 0 else None
    evidence = _eval_evidence(evaluation)
    title = title or _meta_text(evidence, "title")
    if duration is None:
        duration = _as_float(evidence.get("duration"))
    return title, channel, duration, published


def sync_catalog_video(video_id: str, *, data_dir: Path | None = None,
                       dry_run: bool = False, allow_db: bool = True,
                       force: bool = False) -> CatalogResult:
    if not video_page.is_video_id(video_id):
        raise ValueError(f"invalid video id: {video_id!r}")
    base = Path(data_dir) if data_dir is not None else DATA_DIR
    video_dir = contained(base, base / video_id)
    rubric = current_rubric()
    evaluation = _local_eval(video_dir)
    if allow_db and not _eval_usable(evaluation, rubric):
        try:
            row = _eval_row(video_id)
        except Exception:
            row = None
        if row is not None:
            evaluation = row
    if not force:
        status, row_rubric, meter, score, is_current = _eval_fields(evaluation, rubric)
        if evaluation is None:
            return CatalogResult(video_id, dry_run, reason="no EDU-METER eval")
        if status != "ok":
            return CatalogResult(video_id, dry_run,
                                 reason=f"eval status is {status or 'unknown'}")
        if not is_current:
            return CatalogResult(video_id, dry_run,
                                 reason=f"stale rubric {row_rubric or 'unknown'} != {rubric}")
        if not meter or score is None:
            return CatalogResult(video_id, dry_run, reason="eval has no meter or score")
    title, channel, duration, published = _catalog_fields(
        video_id, video_dir, evaluation, allow_db)
    if not title:
        return CatalogResult(video_id, dry_run, reason="no title available")
    duration_s = int(round(duration)) if duration is not None else None
    params = (video_id, title, channel, duration_s, published)
    if dry_run:
        return CatalogResult(video_id, True, reason="would upsert catalog_video")
    try:
        connection = _catalog_connect()
    except Exception as error:
        return CatalogResult(video_id, False, reason=f"catalog unavailable: {_short_error(error)}")
    try:
        with connection.cursor() as cursor:
            cursor.execute(CATALOG_VIDEO_SQL, params)
        connection.commit()
    except Exception as error:
        return CatalogResult(video_id, False, reason=f"catalog upsert failed: {_short_error(error)}")
    finally:
        try:
            connection.close()
        except Exception:
            pass
    return CatalogResult(video_id, False, upserted=True, reason="upserted catalog_video")


def analyzed_video_ids(*, data_dir: Path | None = None, allow_db: bool = True,
                       diagnostics: list[Diagnostic] | None = None) -> list[str]:
    base = Path(data_dir) if data_dir is not None else DATA_DIR
    found: list[str] = []
    if base.is_dir():
        for child in sorted(base.iterdir()):
            if (child.is_dir() and video_page.is_video_id(child.name)
                    and (child / "concepts.json").exists()):
                found.append(child.name)
    if allow_db:
        rows = _db_read(diagnostics if diagnostics is not None else [],
                        lambda: _db_rows("select distinct video_id from concepts", ()))
        if rows is not None and len(rows) > 0:
            for row in rows:
                video_id = row.get("video_id")
                if isinstance(video_id, str) and video_page.is_video_id(video_id):
                    found.append(video_id)
    return list(dict.fromkeys(found))


def manifest_video_ids(path: Path, *, cohort: str = "candidates") -> list[str]:
    raw = json.loads(Path(path).read_text())
    found: list[str] = []
    if isinstance(raw, Mapping):
        if cohort == "candidates":
            items = raw.get("candidates")
            if isinstance(items, list):
                found.extend(item.get("vid") for item in items if isinstance(item, Mapping))
        elif cohort == "training":
            for key in ("training_set_ids", "video_ids", "dev_sample_ids"):
                values = raw.get(key)
                if isinstance(values, list):
                    found.extend(values)
        elif cohort == "backlog":
            items = raw.get("results")
            if isinstance(items, list):
                found.extend(item.get("vid") for item in items if isinstance(item, Mapping))
        else:
            found.extend(item.get("vid") for item in raw.get("results", [])
                         if isinstance(item, Mapping))
            for key in ("training_set_ids", "video_ids", "dev_sample_ids"):
                values = raw.get(key)
                if isinstance(values, list):
                    found.extend(values)
    elif isinstance(raw, list):
        found.extend(item.get("vid") for item in raw if isinstance(item, Mapping))
    return [video_id for video_id in dict.fromkeys(found)
            if video_page.is_video_id(video_id)]


def audit_videos(video_ids: Sequence[str], *, data_dir: Path | None = None,
                 allow_db: bool = True, allow_remote: bool = False) -> AuditReport:
    report = AuditReport()
    seen: list[str] = []
    for video_id in video_ids:
        if not video_page.is_video_id(video_id) or video_id in seen:
            continue
        seen.append(video_id)
        report.videos.append(check_video_artifacts(
            video_id, data_dir=data_dir, allow_db=allow_db, allow_remote=allow_remote))
    return report


def _eval_rows_from_file(path: Path) -> list[dict[str, Any]]:
    target = Path(path)
    if target.is_dir():
        target = target / "eval.json"
    raw = json.loads(target.read_text())
    if isinstance(raw, Mapping):
        if isinstance(raw.get("vid"), str):
            return [dict(raw)]
        results = raw.get("results")
        if isinstance(results, list):
            return [dict(item) for item in results if isinstance(item, Mapping)]
        return []
    if isinstance(raw, list):
        return [dict(item) for item in raw if isinstance(item, Mapping)]
    return []


def _seedable(evaluation: Mapping[str, Any], rubric: str) -> str:
    video_id = evaluation.get("vid")
    if not isinstance(video_id, str) or not video_page.is_video_id(video_id):
        return "invalid vid"
    row_rubric = evaluation.get("rubric_version")
    if not isinstance(row_rubric, str) or not row_rubric:
        return "missing rubric_version"
    if row_rubric != rubric:
        return f"stale rubric {row_rubric}"
    status = evaluation.get("status")
    if not isinstance(status, str) or not status:
        return "missing status"
    if status == "ok":
        meter = evaluation.get("edu_meter")
        if not isinstance(meter, str) or not meter:
            return "status ok without edu_meter"
        if _as_float(evaluation.get("score")) is None:
            return "status ok without score"
    return ""


def _seed_connect(db_url: str | None) -> Any:
    if db_url is not None and len(db_url) > 0:
        return psycopg2.connect(db_url, connect_timeout=10)
    return db.conn()


def _save_eval_row(connection: Any, evaluation: Mapping[str, Any]) -> None:
    from agent.quality import save_eval_db
    save_eval_db(evaluation, connection)


def seed_evals(path: Path, *, dry_run: bool = True, db_url: str | None = None,
               rubric_version: str | None = None) -> SeedResult:
    rubric = rubric_version or current_rubric()
    result = SeedResult(source=str(path), dry_run=dry_run, rubric_version=rubric)
    rows = _eval_rows_from_file(Path(path))
    unique: dict[tuple[str, str], dict[str, Any]] = {}
    for evaluation in rows:
        reason = _seedable(evaluation, rubric)
        if reason:
            vid = evaluation.get("vid")
            result.skipped.append({
                "vid": vid if isinstance(vid, str) else "", "reason": reason})
            continue
        key = (str(evaluation["vid"]), str(evaluation["rubric_version"]))
        unique[key] = evaluation
    result.planned = [
        {"vid": evaluation["vid"], "rubric_version": evaluation["rubric_version"],
         "status": evaluation.get("status"), "score": _as_float(evaluation.get("score")),
         "edu_meter": evaluation.get("edu_meter")}
        for evaluation in unique.values()
    ]
    if dry_run or not unique:
        return result
    try:
        connection = _seed_connect(db_url)
    except Exception as error:
        result.error = _short_error(error)
        return result
    try:
        for evaluation in unique.values():
            _save_eval_row(connection, evaluation)
            result.written.append(str(evaluation["vid"]))
    except Exception as error:
        result.error = _short_error(error)
    finally:
        try:
            connection.close()
        except Exception:
            pass
    return result


def _format_readiness(report: Readiness) -> str:
    state = "ready" if report.ready else "not ready"
    lines = [
        f"{report.video_id}  {state}",
        f"  concepts: {report.concepts} ({report.specs} specs)"
        f" [{report.concepts_source or 'missing'}]",
        f"  transcript: {report.transcript_cues} cues"
        f" [{report.transcript_source or 'missing'}]",
        f"  chapters: {report.chapters} [{report.chapters_source or 'missing'}]",
        f"  frames: {report.frames} manifest, {report.frames_local} local,"
        f" {report.frames_remote} remote [{report.frames_source or 'missing'}]",
        f"  duration: {report.duration if report.duration is not None else 'unknown'}"
        f" [{report.duration_source or 'missing'}]",
        f"  eval: {report.eval_status or 'missing'}"
        f" score={report.eval_score if report.eval_score is not None else '-'}"
        f" [{report.eval_source or 'missing'}]",
    ]
    lines += [f"  ! {diagnostic.code}: {diagnostic.message}"
              for diagnostic in report.diagnostics]
    return "\n".join(lines)


def _cmd_check(args: argparse.Namespace) -> int:
    report = check_video_artifacts(
        args.video, data_dir=Path(args.data), allow_db=not args.no_db,
        allow_remote=args.remote)
    if args.json:
        print(json.dumps(report.to_dict(), indent=1, default=str))
    else:
        print(_format_readiness(report))
    return 0 if report.ready else 1


def _cmd_materialize(args: argparse.Namespace) -> int:
    result = materialize_video(
        args.video, data_dir=Path(args.data), dry_run=args.dry_run,
        allow_remote=not args.no_remote, overwrite_concepts=args.overwrite_concepts,
        sync_catalog=args.sync_catalog, force_catalog=args.force_catalog,
        write_db=not args.no_db_writes)
    if args.json:
        print(json.dumps(result.to_dict(), indent=1, default=str))
    else:
        prefix = "would write" if result.dry_run else "wrote"
        print(f"{result.video_id}: {prefix} {len(result.planned or result.written)} artifact(s)")
        for name in result.planned or result.written:
            print(f"  + {name}")
        for name in result.skipped:
            print(f"  = {name}")
        if result.frame_fetches or result.frames_planned:
            print(f"  frames: {result.frame_fetches} fetched,"
                  f" {result.frames_planned} planned, {len(result.frame_failures)} missing")
        for diagnostic in result.diagnostics:
            mark = "!" if diagnostic.blocking else "-"
            print(f"  {mark} {diagnostic.code}: {diagnostic.message}")
        if result.readiness is not None:
            print(_format_readiness(result.readiness))
        if result.catalog is not None:
            print(f"  catalog: {'upserted' if result.catalog.upserted else 'skipped'}"
                  f" ({result.catalog.reason})")
    return 1 if result.blocking else 0


def _cmd_audit(args: argparse.Namespace) -> int:
    diagnostics: list[Diagnostic] = []
    ids: list[str] = list(args.video or [])
    if args.all_analyzed:
        ids += analyzed_video_ids(data_dir=Path(args.data), allow_db=not args.no_db,
                                  diagnostics=diagnostics)
    try:
        if args.candidates:
            ids += manifest_video_ids(Path(args.candidates), cohort="candidates")
        if args.training:
            ids += manifest_video_ids(Path(args.training), cohort="training")
        if args.backlog:
            ids += manifest_video_ids(Path(args.backlog), cohort="backlog")
    except (OSError, ValueError) as error:
        print(f"cannot read manifest: {_short_error(error)}", file=sys.stderr)
        return 2
    if not ids:
        print("no videos selected; pass --video, --all-analyzed, --candidates,"
              " --training, or --backlog", file=sys.stderr)
        return 2
    report = audit_videos(ids, data_dir=Path(args.data), allow_db=not args.no_db,
                          allow_remote=args.remote)
    report.diagnostics = diagnostics
    if args.json:
        print(json.dumps(report.to_dict(), indent=1, default=str))
        return 0
    for video in report.videos:
        print(_format_readiness(video))
    print(f"{len(report.videos)} video(s): {len(report.missing_transcripts)} missing"
          f" transcript(s), {len(report.missing_frames)} missing frame image(s),"
          f" {len(report.missing_duration)} missing duration(s),"
          f" {len(report.missing_evals)} without a current eval")
    for diagnostic in diagnostics:
        print(f"! {diagnostic.code}: {diagnostic.message}")
    return 0


def _cmd_seed(args: argparse.Namespace) -> int:
    try:
        result = seed_evals(Path(args.from_eval), dry_run=not args.write_db,
                            db_url=args.db_url, rubric_version=args.rubric_version)
    except (OSError, ValueError) as error:
        print(f"cannot read eval source: {_short_error(error)}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(result.to_dict(), indent=1, default=str))
        return 0 if not result.error else 1
    state = "dry run" if result.dry_run else "write"
    print(f"{result.source}: {state}, rubric {result.rubric_version}")
    for row in result.planned:
        print(f"  + {row['vid']} {row['status']} {row['edu_meter']} score={row['score']}")
    for row in result.skipped:
        print(f"  - {row['vid'] or '?'}: {row['reason']}")
    for video_id in result.written:
        print(f"  wrote {video_id}")
    if result.error:
        print(f"! {result.error}", file=sys.stderr)
        return 1
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m agent.materialize")
    sub = parser.add_subparsers(dest="command", required=True)

    check = sub.add_parser("check", help="report artifact readiness for one video")
    check.add_argument("--video", required=True)
    check.add_argument("--data", default=str(DATA_DIR))
    check.add_argument("--remote", action="store_true",
                       help="probe Supabase Storage for missing frame images")
    check.add_argument("--no-db", action="store_true")
    check.add_argument("--json", action="store_true")
    check.set_defaults(func=_cmd_check)

    materialize = sub.add_parser("materialize",
                                 help="reconstruct a video's local data directory")
    materialize.add_argument("--video", required=True)
    materialize.add_argument("--data", default=str(DATA_DIR))
    materialize.add_argument("--dry-run", action="store_true")
    materialize.add_argument("--overwrite-concepts", action="store_true")
    materialize.add_argument("--sync-catalog", action="store_true")
    materialize.add_argument("--force-catalog", action="store_true",
                             help="sync catalog even without a current ok eval")
    materialize.add_argument("--no-remote", action="store_true")
    materialize.add_argument("--no-db-writes", action="store_true")
    materialize.add_argument("--json", action="store_true")
    materialize.set_defaults(func=_cmd_materialize)

    audit = sub.add_parser("audit", help="report missing artifacts across videos")
    audit.add_argument("--video", action="append")
    audit.add_argument("--all-analyzed", action="store_true")
    audit.add_argument("--candidates", nargs="?", const=str(DEFAULT_CANDIDATES))
    audit.add_argument("--training", nargs="?", const=str(DEFAULT_CANDIDATES))
    audit.add_argument("--backlog", nargs="?", const=str(DEFAULT_BACKLOG))
    audit.add_argument("--data", default=str(DATA_DIR))
    audit.add_argument("--remote", action="store_true")
    audit.add_argument("--no-db", action="store_true")
    audit.add_argument("--json", action="store_true")
    audit.set_defaults(func=_cmd_audit)

    seed = sub.add_parser("seed-evals", help="seed video_evals from eval.json or backlog")
    seed.add_argument("--from-eval", required=True,
                      help="eval.json, a video data dir, or backlog JSON")
    seed.add_argument("--write-db", action="store_true",
                      help="write to the target DB (default is a dry run)")
    seed.add_argument("--db-url", help="target Postgres URL (default: SUPABASE_DB_URL)")
    seed.add_argument("--rubric-version")
    seed.add_argument("--json", action="store_true")
    seed.set_defaults(func=_cmd_seed)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
