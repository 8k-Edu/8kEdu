#!/usr/bin/env python3
"""Run the frozen M3 held-out candidate cohort through the analysis pipeline."""

from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
import time
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence, cast

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_MANIFEST = ROOT / "data" / "evals" / "m3-candidates-v1.json"
DEFAULT_OUTPUT = ROOT / "data" / "evals" / "m3-heldout-results-v1.json"
ANALYZER_ENV = "KEDU_M3_ANALYZER"
REQUIRED_FIELDS = (
    "vid", "title", "channel", "category", "url", "duration_s",
    "transcript_cues", "frame_count", "frame_bytes_available",
)

Execute = Callable[[Sequence[str], float | None], tuple[int, str, str]]


@dataclass(frozen=True)
class Candidate:
    vid: str
    title: str
    channel: str
    category: str
    url: str
    duration_s: float
    transcript_cues: int
    frame_count: int
    frame_bytes_available: int


@dataclass(frozen=True)
class AnalyzerCommand:
    argv: tuple[str, ...]
    source: str


def load_manifest(path: Path) -> dict[str, Any]:
    raw = json.loads(path.read_text())
    if not isinstance(raw, dict):
        raise ValueError(f"{path}: manifest must be a JSON object")
    candidates = raw.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        raise ValueError(f"{path}: 'candidates' must be a non-empty list")
    return raw


def parse_candidates(raw: Mapping[str, Any]) -> list[Candidate]:
    candidates = raw["candidates"]
    assert isinstance(candidates, list)
    parsed: list[Candidate] = []
    for index, entry in enumerate(candidates):
        if not isinstance(entry, dict):
            raise ValueError(f"candidate #{index} must be a JSON object")
        fields = cast(Mapping[str, Any], entry)
        missing = [field for field in REQUIRED_FIELDS if field not in fields]
        if missing:
            raise ValueError(f"candidate #{index} missing {', '.join(missing)}")
        parsed.append(Candidate(
            vid=str(fields["vid"]),
            title=str(fields["title"]),
            channel=str(fields["channel"]),
            category=str(fields["category"]),
            url=str(fields["url"]),
            duration_s=float(fields["duration_s"]),
            transcript_cues=int(fields["transcript_cues"]),
            frame_count=int(fields["frame_count"]),
            frame_bytes_available=int(fields["frame_bytes_available"]),
        ))
    vids = [candidate.vid for candidate in parsed]
    if len(vids) != len(set(vids)):
        raise ValueError("candidate video ids must be unique")
    return parsed


def analysis_pipeline_available(root: Path = ROOT) -> bool:
    return (root / "agent" / "analysis_pipeline.py").is_file()


def build_command(video: str, backend: str, data: str, *,
                  analyzer: str | None = None, root: Path = ROOT) -> AnalyzerCommand:
    override = analyzer or os.environ.get(ANALYZER_ENV, "")
    if override:
        formatted = override.format(video=video, backend=backend, data=data)
        return AnalyzerCommand(tuple(shlex.split(formatted)), ANALYZER_ENV)
    common = ("--backend", backend, "--video", video, "--data", data)
    if analysis_pipeline_available(root):
        return AnalyzerCommand(("uv", "run", "python", "-m", "agent.analysis_pipeline", *common),
                               "analysis_pipeline")
    return AnalyzerCommand(("uv", "run", "analyze.py", *common), "analyze")


def execute(argv: Sequence[str], timeout: float | None) -> tuple[int, str, str]:
    process = subprocess.run(
        list(argv), capture_output=True, text=True, timeout=timeout, check=False)
    return process.returncode, process.stdout, process.stderr


def _timestamp() -> str:
    return datetime.now(timezone.utc).isoformat()


def _eval_path(data: Path, video: str) -> Path:
    return data / video / "eval.json"


def _read_eval(data: Path, video: str) -> dict[str, Any] | None:
    try:
        parsed = json.loads(_eval_path(data, video).read_text())
    except (OSError, ValueError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _stdout_eval(stdout: str) -> dict[str, Any] | None:
    text = stdout.strip()
    if not text:
        return None
    try:
        parsed = json.loads(text)
    except ValueError:
        return None
    return parsed if isinstance(parsed, dict) and "status" in parsed else None


def _errors_from_eval(result: Mapping[str, Any]) -> list[str]:
    errors: list[str] = []
    issues = result.get("issues")
    if isinstance(issues, list):
        errors.extend(str(issue) for issue in issues if str(issue).startswith("error:"))
    evidence = result.get("evidence")
    if isinstance(evidence, Mapping) and evidence.get("error"):
        errors.append(str(evidence["error"]))
    return errors


def _numeric_score(result: Mapping[str, Any]) -> int | None:
    score = result.get("score")
    if isinstance(score, bool) or not isinstance(score, (int, float)):
        return None
    return int(score)


def _finite_number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _failed_result(video: str, command: AnalyzerCommand, returncode: int,
                   stdout: str, stderr: str, elapsed_s: float,
                   started_at: str, finished_at: str) -> dict[str, Any]:
    errors = [line for line in stderr.strip().splitlines() if line.strip()][-5:]
    if returncode != 0 and not errors:
        errors = [f"analyzer exited with {returncode}"]
    return {
        "vid": video,
        "status": "error",
        "score": None,
        "edu_meter": None,
        "tier": None,
        "subscores": None,
        "runtime_s": round(elapsed_s, 2),
        "errors": errors,
        "timing": {"started_at": started_at, "finished_at": finished_at,
                   "elapsed_s": round(elapsed_s, 2)},
        "analyzer": list(command.argv),
        "analyzer_source": command.source,
        "returncode": returncode,
        "stdout_tail": stdout.strip().splitlines()[-3:],
    }


def run_candidate(candidate: Candidate, *, backend: str, data: Path,
                  dry_run: bool = False, analyzer: str | None = None,
                  root: Path = ROOT, timeout: float | None = 1800,
                  execute_fn: Execute = execute) -> dict[str, Any]:
    command = build_command(candidate.vid, backend, str(data), analyzer=analyzer, root=root)
    started_at = _timestamp()
    started = time.perf_counter()
    if dry_run:
        return {
            "vid": candidate.vid,
            "status": "dry_run",
            "score": None,
            "edu_meter": None,
            "tier": None,
            "subscores": None,
            "runtime_s": 0.0,
            "errors": [],
            "timing": {"started_at": started_at, "finished_at": _timestamp(),
                       "elapsed_s": 0.0},
            "analyzer": list(command.argv),
            "analyzer_source": command.source,
            "returncode": None,
        }
    try:
        returncode, stdout, stderr = execute_fn(command.argv, timeout)
    except (OSError, subprocess.TimeoutExpired) as error:
        returncode, stdout, stderr = 1, "", str(error)
    elapsed_s = time.perf_counter() - started
    finished_at = _timestamp()
    result = _read_eval(data, candidate.vid) or _stdout_eval(stdout)
    if result is None:
        return _failed_result(candidate.vid, command, returncode, stdout, stderr,
                              elapsed_s, started_at, finished_at)
    runtime_ms = _finite_number(result.get("runtime_ms"))
    runtime_s = runtime_ms / 1000 if runtime_ms is not None else elapsed_s
    errors = _errors_from_eval(result)
    if returncode != 0:
        errors.append(f"analyzer exited with {returncode}")
        errors.extend(stderr.strip().splitlines()[-3:])
    status = str(result.get("status") or "error")
    return {
        "vid": candidate.vid,
        "status": status,
        "score": _numeric_score(result),
        "edu_meter": result.get("edu_meter"),
        "tier": result.get("tier"),
        "subscores": result.get("subscores"),
        "runtime_s": round(runtime_s, 2),
        "errors": errors,
        "timing": {"started_at": started_at, "finished_at": finished_at,
                   "elapsed_s": round(elapsed_s, 2)},
        "analyzer": list(command.argv),
        "analyzer_source": command.source,
        "returncode": returncode,
    }


def aggregate(results: Sequence[Mapping[str, Any]], elapsed_s: float, *,
              backend: str, manifest: Path) -> dict[str, Any]:
    status_counts: dict[str, int] = {}
    histogram: dict[str, int] = {}
    scores: list[int] = []
    for result in results:
        status = str(result.get("status") or "error")
        status_counts[status] = status_counts.get(status, 0) + 1
        meter = result.get("edu_meter")
        if isinstance(meter, str) and meter:
            histogram[meter] = histogram.get(meter, 0) + 1
        score = _numeric_score(result)
        if status == "ok" and score is not None:
            scores.append(score)
    return {
        "cohort_version": 1,
        "generated_at": _timestamp(),
        "manifest": str(manifest),
        "backend": backend,
        "summary": {
            "count": len(results),
            "ok": status_counts.get("ok", 0),
            "status_counts": status_counts,
            "avg_score": round(sum(scores) / len(scores), 1) if scores else None,
            "elapsed_s": round(elapsed_s, 2),
        },
        "histogram": histogram,
        "results": [dict(result) for result in results],
    }


def _select(candidates: Sequence[Candidate], videos: Sequence[str]) -> list[Candidate]:
    if not videos:
        return list(candidates)
    wanted = set(videos)
    known = {candidate.vid for candidate in candidates}
    unknown = wanted - known
    if unknown:
        raise ValueError(f"unknown candidate ids: {', '.join(sorted(unknown))}")
    return [candidate for candidate in candidates if candidate.vid in wanted]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--data", default="data")
    parser.add_argument("--backend", default="mlx")
    parser.add_argument("--video", action="append", default=[])
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--timeout", type=float, default=1800)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--analyzer", default=None,
                        help=f"command template; overrides ${ANALYZER_ENV} "
                             "(placeholders: {video} {backend} {data})")
    args = parser.parse_args(argv)

    manifest_path = args.manifest.resolve()
    try:
        candidates = _select(parse_candidates(load_manifest(manifest_path)), args.video)
    except (OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    if args.jobs < 1:
        print("error: --jobs must be at least 1", file=sys.stderr)
        return 2

    data = Path(args.data)
    started = time.perf_counter()
    results: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        futures: list[Future[dict[str, Any]]] = [
            pool.submit(run_candidate, candidate, backend=args.backend, data=data,
                        dry_run=args.dry_run, analyzer=args.analyzer, timeout=args.timeout)
            for candidate in candidates
        ]
        for future in futures:
            results.append(future.result())
    elapsed_s = time.perf_counter() - started

    output = aggregate(results, elapsed_s, backend=args.backend, manifest=manifest_path)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(output, indent=2, default=str) + "\n")
    summary = output["summary"]
    print(f"{summary['count']} candidates, {summary['ok']} ok, "
          f"{elapsed_s:.1f}s → {args.out}")
    return 0 if args.dry_run or summary["ok"] == summary["count"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
