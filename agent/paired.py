"""Executed cold/warm recursive-intelligence experiment orchestration."""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import math
import re
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Protocol

import analyze
from agent import db, kg
from agent.contracts import WidgetKind
from agent.kg import paired_quality_metrics
from agent.video_meta import (
    ArtifactError,
    load_chapters,
    load_cues,
    load_frames,
    load_video_meta,
)


ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class PairedExperimentConfig:
    experiment_id: str
    topic: str
    seed_video_id: str = "kCc8FmEb1nY"
    target_video_id: str = "kCc8FmEb1nY"
    backend: str = "vllm"
    genre: str = "ai_stem"
    max_px: int = 512
    exploration_rate: float = 0.125
    data_dir: str = "data"
    expected_frames: int = 64

    def analysis_command(self, mode: str) -> list[str]:
        if mode not in {"cold", "warm"}:
            raise ValueError(f"unsupported paired condition: {mode}")
        return [
            sys.executable,
            "analyze.py",
            "--backend", self.backend,
            "--data", self.data_dir,
            "--video", self.target_video_id,
            "--genre", self.genre,
            "--recursive-topic", self.topic,
            "--recursive-mode", mode,
            "--experiment-id", self.experiment_id,
            "--exploration-rate", str(self.exploration_rate),
            "--max-px", str(self.max_px),
            "--out-name", f"concepts.paired.{self.experiment_id}.{mode}.json",
            "--run-kind", "paired",
            "--defer-admission",
        ]


@dataclass(frozen=True)
class ConditionResult:
    mode: str
    run: dict[str, Any]
    specs: list[dict[str, Any]]


class ExperimentStore(Protocol):
    def prepare(self, config: PairedExperimentConfig) -> list[dict[str, Any]]: ...
    def assert_target_absent(self, config: PairedExperimentConfig) -> None: ...
    def finalize(self, config: PairedExperimentConfig, cold: ConditionResult,
                 warm: ConditionResult, metrics: dict[str, Any]) -> None: ...
    def admit(self, config: PairedExperimentConfig,
              specs: list[dict[str, Any]]) -> dict[str, Any] | None: ...
    def summary(self, config: PairedExperimentConfig) -> dict[str, Any]: ...


ConditionRunner = Callable[[PairedExperimentConfig, str], ConditionResult]


class KgExperimentStore:
    def prepare(self, config: PairedExperimentConfig) -> list[dict[str, Any]]:
        frames_path = ROOT / config.data_dir / config.target_video_id / "frames.json"
        frames = load_frames(frames_path.parent)
        if len(frames) != config.expected_frames:
            raise RuntimeError(
                f"paired target must contain exactly {config.expected_frames} frames; found {len(frames)}"
            )
        kg.ensure_schema()
        with db.conn() as connection, connection.cursor() as cursor:
            cursor.execute(
                "select (select count(*) from kg_concept where topic=%s) + "
                "(select count(*) from topic_runs where topic=%s)",
                (config.topic, config.topic),
            )
            if int(cursor.fetchone()[0]) != 0:
                raise RuntimeError(f"paired topic must be fresh and isolated: {config.topic}")
        kg.build_graph(config.topic, [config.seed_video_id])
        snapshot = kg.graph_snapshot(config.topic)
        source_videos = {
            exemplar["video_id"]
            for node in snapshot["nodes"]
            for exemplar in node.get("exemplars", [])
        }
        if source_videos != {config.seed_video_id}:
            raise RuntimeError(f"seed memory is not isolated: {sorted(source_videos)}")
        return snapshot["nodes"]

    def assert_target_absent(self, config: PairedExperimentConfig) -> None:
        snapshot = kg.graph_snapshot(config.topic)
        admitted = any(
            exemplar["video_id"] == config.target_video_id
            for node in snapshot["nodes"]
            for exemplar in node.get("exemplars", [])
        )
        if admitted:
            raise RuntimeError("held-out target entered memory before the pair completed")

    def finalize(self, config: PairedExperimentConfig, cold: ConditionResult,
                 warm: ConditionResult, metrics: dict[str, Any]) -> None:
        persisted = kg.finalize_paired_experiment(config.topic, config.experiment_id, metrics)
        cold.run.update(persisted["cold"])
        warm.run.update(persisted["warm"])

    def admit(self, config: PairedExperimentConfig,
              specs: list[dict[str, Any]]) -> dict[str, Any]:
        kg.ingest_specs(config.topic, config.target_video_id, specs)
        kg.mark_paired_target_admitted(config.topic, config.experiment_id)
        return {
            "cold": kg.paired_condition_run(config.topic, config.experiment_id, "cold"),
            "warm": kg.paired_condition_run(config.topic, config.experiment_id, "warm"),
        }

    def summary(self, config: PairedExperimentConfig) -> dict[str, Any]:
        return kg.graph_snapshot(config.topic)["summary"]


def run_analysis_condition(config: PairedExperimentConfig, mode: str) -> ConditionResult:
    subprocess.run(config.analysis_command(mode), cwd=ROOT, check=True)
    output = ROOT / config.data_dir / config.target_video_id / (
        f"concepts.paired.{config.experiment_id}.{mode}.json"
    )
    specs = json.loads(output.read_text())
    run = kg.paired_condition_run(config.topic, config.experiment_id, mode)
    return ConditionResult(mode=mode, run=run, specs=specs)


def run_paired_experiment(config: PairedExperimentConfig, *,
                          store: ExperimentStore | None = None,
                          condition_runner: ConditionRunner | None = None) -> dict[str, Any]:
    """Run both conditions before persisting metrics and admitting the target."""
    store = store or KgExperimentStore()
    condition_runner = condition_runner or run_analysis_condition
    seed_nodes = store.prepare(config)
    cold = condition_runner(config, "cold")
    store.assert_target_absent(config)
    warm = condition_runner(config, "warm")
    store.assert_target_absent(config)
    metrics = paired_quality_metrics(cold.specs, warm.specs, seed_nodes)
    store.finalize(config, cold, warm, metrics)
    admitted = store.admit(config, warm.specs)
    if admitted is not None:
        cold.run.update(admitted["cold"])
        warm.run.update(admitted["warm"])

    cold_calls = int(cold.run.get("vlm_calls") or 0)
    warm_calls = int(warm.run.get("vlm_calls") or 0)
    cold_ms = int(cold.run.get("build_ms") or 0)
    warm_ms = int(warm.run.get("build_ms") or 0)
    return {
        "ok": True,
        "experiment_id": config.experiment_id,
        "topic": config.topic,
        "cold": cold.run,
        "warm": warm.run,
        "quality": metrics,
        "delta": {
            "actual_calls_saved": cold_calls - warm_calls,
            "actual_call_reduction_pct": round((1 - warm_calls / max(1, cold_calls)) * 100, 1),
            "elapsed_ms_saved": cold_ms - warm_ms,
            "elapsed_reduction_pct": round((1 - warm_ms / max(1, cold_ms)) * 100, 1),
        },
        "graph": store.summary(config),
    }


# ---------- output quality eval: scores a concepts.json without any model or database ----------

REQUIRED_TEXT = ("title", "explanation")
RATE_METRICS = ("valid_rate", "required_fields_rate", "time_in_range_rate",
                "frame_known_rate", "widget_correct_rate")
_IDENT = re.compile(r"(?<![\w.])[A-Za-z_]\w*")
_JS_LITERALS = {"Math", "true", "false", "null", "Infinity", "NaN"}


def _number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _matrix(m) -> bool:
    """analyze.valid accepts ragged rows; the widgets index m[i][j] across a fixed width."""
    return (isinstance(m, list) and bool(m) and all(isinstance(r, list) and r for r in m)
            and len({len(r) for r in m}) == 1 and all(_number(v) for r in m for v in r))


def _sliders_ok(sliders) -> bool:
    for s in sliders or []:
        if isinstance(s, str):
            continue  # FunctionPlot gives bare names default bounds
        if not (isinstance(s, dict) and isinstance(s.get("name"), str) and s["name"].isidentifier()):
            return False
        lo, hi, val = s.get("min", -5), s.get("max", 5), s.get("value", 1)
        if not (_number(lo) and _number(hi) and _number(val) and lo <= val <= hi):
            return False
    return True


def _slider_names(sliders) -> set[str]:
    return {s if isinstance(s, str) else s.get("name") for s in sliders or []}


def widget_correct(spec: dict[str, Any]) -> bool:
    """Cheap checks the renderer would otherwise discover at runtime: every value it does
    arithmetic on is a finite number, matrices are rectangular, and a function_plot's
    expression only names `x`, its sliders and `Math` (it becomes `new Function('x', ...)`)."""
    if not analyze.valid(dict(spec)):
        return False
    p, w = spec["params"], spec["widget"]
    if w == WidgetKind.SOFTMAX:
        t = p.get("temperature", 1)
        return all(_number(v) for v in p["logits"]) and _number(t) and bool(t > 0)
    if w == WidgetKind.MATRIX_MUL:
        return _matrix(p["a"]) and _matrix(p["b"])
    if w == WidgetKind.ATTENTION:
        v = p.get("v")
        return (_matrix(p["q"]) and _matrix(p["k"])
                and (v is None or (_matrix(v) and len(v) == len(p["k"]))))
    if w == WidgetKind.FUNCTION_PLOT:
        if not _sliders_ok(p.get("sliders")):
            return False
        expr = re.sub(r"^\s*[A-Za-z_]\w*\s*=\s*", "", p["expr"])
        allowed = {"x"} | _slider_names(p.get("sliders")) | _JS_LITERALS
        return set(_IDENT.findall(re.sub(r"\d+(\.\d*)?([eE][-+]?\d+)?", "0", expr))) <= allowed
    if w == WidgetKind.NOTEBOOK:
        return _sliders_ok(p.get("sliders"))
    if w == WidgetKind.SPREADSHEET:
        return True
    if w == WidgetKind.FLASHCARD or w == WidgetKind.CONJUGATION:
        return True
    return False


def video_duration(video_dir: Path) -> float | None:
    """Ingest's metadata.json when present; older ingests only left the transcript, chapters
    and frame list, whose furthest timestamp is a lower bound on the real length."""
    try:
        meta = load_video_meta(video_dir)
    except ArtifactError:
        meta = None
    if meta is not None and meta.duration is not None:
        return meta.duration
    ends: list[float] = []
    try:
        ends += [cue["end"] for cue in load_cues(video_dir)]
    except ArtifactError:
        pass
    try:
        for chapter in load_chapters(video_dir):
            value = chapter["end"] if chapter["end"] is not None else chapter["start"]
            ends.append(value)
    except ArtifactError:
        pass
    try:
        ends += [frame["time"] for frame in load_frames(video_dir)]
    except ArtifactError:
        pass
    ends = [value for value in ends if _number(value)]
    return max(ends) if ends else None


def score_concepts(specs: Sequence[Any], *, duration: float | None = None,
                   frames: Sequence[Mapping[str, Any]] | None = None) -> dict[str, Any]:
    """Quality of one run's output. Rates are over all specs, so a run that emits fewer but
    cleaner specs is not penalised for the count; `count` is reported for that."""
    frame_files = {f["file"] for f in frames} if frames is not None else None
    tallies = dict.fromkeys(RATE_METRICS, 0)
    widgets: dict[str, int] = {}
    problems = []
    for i, spec in enumerate(specs):
        spec = spec if isinstance(spec, dict) else {}
        checks = {
            "valid_rate": analyze.valid(dict(spec)),
            "required_fields_rate": (all(isinstance(spec.get(k), str) and spec[k].strip()
                                         for k in REQUIRED_TEXT)
                                     and _number(spec.get("time")) and isinstance(spec.get("frame"), str)),
            "time_in_range_rate": (_number(spec.get("time")) and spec["time"] >= 0
                                   and (duration is None or spec["time"] <= duration)),
            "frame_known_rate": frame_files is None or spec.get("frame") in frame_files,
            "widget_correct_rate": widget_correct(spec),
        }
        for metric, ok in checks.items():
            tallies[metric] += bool(ok)
            if not ok:
                problems.append({"index": i, "time": spec.get("time"), "check": metric.removesuffix("_rate")})
        widgets[str(spec.get("widget"))] = widgets.get(str(spec.get("widget")), 0) + 1
    n = len(specs)
    rates = {m: round(tallies[m] / n, 3) if n else 0.0 for m in RATE_METRICS}
    return {
        "count": n,
        **rates,
        "quality_score": round(sum(rates.values()) / len(rates), 3),
        "widgets": dict(sorted(widgets.items())),
        "problems": problems,
    }


def score_file(path: Path) -> dict[str, Any]:
    """Score a data/<id>/concepts*.json against its sibling ingest artifacts."""
    path = Path(path)
    frames_path = path.parent / "frames.json"
    frames = load_frames(path.parent) if frames_path.exists() else None
    result = score_concepts(json.loads(path.read_text()),
                            duration=video_duration(path.parent), frames=frames)
    return {"path": str(path), **result}


def pool_scores(scores: list[dict[str, Any]]) -> dict[str, Any]:
    """Spec-weighted aggregate across videos, so one tiny video can't swing the run."""
    total = sum(s["count"] for s in scores)
    pooled = {m: round(sum(s[m] * s["count"] for s in scores) / total, 3) if total else 0.0
              for m in RATE_METRICS}
    return {"videos": len(scores), "count": total, **pooled,
            "quality_score": round(sum(pooled.values()) / len(pooled), 3)}


def compare_scores(base: dict[str, Any], cand: dict[str, Any], *, threshold: float = 0.05,
                   max_count_drop: float = 0.25) -> list[str]:
    """Regressions of `cand` against `base`; empty means no metric fell beyond tolerance."""
    regressions = [
        f"{m}: {base[m]:.3f} -> {cand[m]:.3f} (-{base[m] - cand[m]:.3f} > {threshold})"
        for m in (*RATE_METRICS, "quality_score")
        if base[m] - cand[m] > threshold + 1e-9
    ]
    if base["count"] and (base["count"] - cand["count"]) / base["count"] > max_count_drop:
        regressions.append(f"count: {base['count']} -> {cand['count']} "
                           f"(dropped more than {max_count_drop:.0%})")
    return regressions


def eval_main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m agent.paired",
        description="Score concepts.json output quality, or compare two runs for regressions")
    sub = parser.add_subparsers(dest="command", required=True)
    score = sub.add_parser("score", help="score one or more data/<id>/concepts*.json")
    score.add_argument("paths", nargs="+", type=Path)
    score.add_argument("--min-score", type=float, default=0.0,
                       help="exit 1 when the pooled quality_score is below this")
    compare = sub.add_parser("compare", help="compare a candidate run against a baseline")
    compare.add_argument("--base", nargs="+", type=Path, required=True)
    compare.add_argument("--cand", nargs="+", type=Path, required=True)
    compare.add_argument("--threshold", type=float, default=0.05,
                         help="largest tolerated absolute drop in any rate (default 0.05)")
    compare.add_argument("--max-count-drop", type=float, default=0.25,
                         help="largest tolerated relative drop in spec count (default 0.25)")
    args = parser.parse_args(argv)

    if args.command == "score":
        files = [score_file(p) for p in args.paths]
        report = {"files": files, "pooled": pool_scores(files)}
        print(json.dumps(report, indent=2))
        return 1 if report["pooled"]["quality_score"] < args.min_score else 0

    base = pool_scores([score_file(p) for p in args.base])
    cand = pool_scores([score_file(p) for p in args.cand])
    regressions = compare_scores(base, cand, threshold=args.threshold,
                                 max_count_drop=args.max_count_drop)
    print(json.dumps({"base": base, "cand": cand, "regressions": regressions}, indent=2))
    return 1 if regressions else 0


def _fresh_id() -> str:
    return hashlib.sha1(str(__import__("time").time_ns()).encode(), usedforsecurity=False).hexdigest()[:12]


def main() -> None:
    parser = argparse.ArgumentParser(description="Run a fresh executed cold/warm recursive experiment")
    parser.add_argument("--experiment-id", default="")
    parser.add_argument("--topic", default="", help="must be unused; defaults to ai_stem_pair_<id>")
    parser.add_argument("--seed-video", default="kCc8FmEb1nY")
    parser.add_argument("--target-video", default="kCc8FmEb1nY")
    parser.add_argument("--backend", default="vllm", choices=["mlx", "lmstudio", "vllm", "gemini", "openai"])
    parser.add_argument("--genre", default="ai_stem")
    parser.add_argument("--max-px", type=int, default=512)
    parser.add_argument("--exploration-rate", type=float, default=0.125)
    parser.add_argument("--data", default="data")
    args = parser.parse_args()

    experiment_id = args.experiment_id or _fresh_id()
    if not re.fullmatch(r"[a-zA-Z0-9_-]{4,48}", experiment_id):
        raise SystemExit("experiment id must contain only letters, numbers, underscore, or dash")
    topic = args.topic or f"ai_stem_pair_{experiment_id}"
    config = PairedExperimentConfig(
        experiment_id=experiment_id,
        topic=topic,
        seed_video_id=args.seed_video,
        target_video_id=args.target_video,
        backend=args.backend,
        genre=args.genre,
        max_px=args.max_px,
        exploration_rate=args.exploration_rate,
        data_dir=args.data,
    )
    result = run_paired_experiment(config)
    manifest = ROOT / args.data / args.target_video / f"paired.{experiment_id}.json"
    manifest.write_text(json.dumps(result, indent=2, default=str))
    print(json.dumps(result, indent=2, default=str))
    print(f"paired manifest: {manifest}")


if __name__ == "__main__":
    if sys.argv[1:2] in (["score"], ["compare"]):
        sys.exit(eval_main(sys.argv[1:]))
    main()
