import copy
import json
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from typing import cast, override

from analyze import OpenAIBackend
from openai import OpenAI
from agent.kg import paired_quality_metrics
from agent.paired import (ConditionResult, PairedExperimentConfig, compare_scores, eval_main,
                          run_paired_experiment, score_concepts, score_file, video_duration,
                          widget_correct)

ROOT = Path(__file__).resolve().parent.parent
SAMPLE = ROOT / "data" / "kCc8FmEb1nY"


def _spec(title, *, reused=False):
    spec = {
        "has_concept": True,
        "widget": "softmax",
        "title": title,
        "explanation": title,
        "params": {"logits": [1, 2]},
    }
    if reused:
        spec["recursive_reuse"] = {"concept": title}
    return spec


class PairedQualityMetricsTests(unittest.TestCase):
    def test_scores_actual_warm_output_against_cold_ground_truth(self):
        cold = [_spec("Self-attention"), _spec("Softmax"), _spec("Layer normalization")]
        warm = [
            _spec("Self-attention", reused=True),
            _spec("Mortgage payment", reused=True),
            _spec("Layer normalization"),
        ]
        seed_nodes = [{"name": "self-attention"}, {"name": "softmax"}]

        metrics = paired_quality_metrics(cold, warm, seed_nodes)

        self.assertEqual(metrics["known_concepts"], 2)
        self.assertEqual(metrics["retrieved_concepts"], 2)
        self.assertEqual(metrics["known_concept_recall"], 0.5)
        self.assertEqual(metrics["retrieval_precision"], 0.5)
        self.assertEqual(metrics["overall_concept_recall"], 0.667)


class PairedExperimentSequenceTests(unittest.TestCase):
    def test_condition_commands_share_model_prompt_frame_and_image_settings(self):
        config = PairedExperimentConfig(
            experiment_id="pair123",
            topic="ai_stem_pair123",
            backend="vllm",
            genre="ai_stem",
            max_px=512,
        )

        cold = config.analysis_command("cold")
        warm = config.analysis_command("warm")

        for flag in ("--backend", "--data", "--video", "--genre", "--experiment-id", "--max-px"):
            self.assertEqual(cold[cold.index(flag) + 1], warm[warm.index(flag) + 1])
        self.assertIn("--defer-admission", cold)
        self.assertIn("--defer-admission", warm)
        self.assertEqual(cold[cold.index("--recursive-mode") + 1], "cold")
        self.assertEqual(warm[warm.index("--recursive-mode") + 1], "warm")

    def test_target_is_admitted_only_after_both_conditions_and_metrics(self):
        events = []
        config = PairedExperimentConfig(
            experiment_id="pair123",
            topic="ai_stem_pair123",
            backend="vllm",
            max_px=512,
        )

        class FakeStore:
            def prepare(self, config):
                events.append("prepare_seed_only")
                return [{"name": "self-attention"}]

            def assert_target_absent(self, config):
                events.append("target_absent")

            def finalize(self, config, cold, warm, metrics):
                events.append("metrics_persisted")
                self.metrics = metrics

            def admit(self, config, specs):
                events.append("target_admitted")

            def summary(self, config):
                return {"node_count": 2}

        def run_condition(_config, mode):
            events.append(mode)
            specs = [_spec("Self-attention", reused=mode == "warm")]
            return ConditionResult(
                mode=mode,
                run={"vlm_calls": 64 if mode == "cold" else 8, "build_ms": 1000},
                specs=specs,
            )

        result = run_paired_experiment(
            config,
            store=FakeStore(),
            condition_runner=run_condition,
        )

        self.assertEqual(events, [
            "prepare_seed_only",
            "cold",
            "target_absent",
            "warm",
            "target_absent",
            "metrics_persisted",
            "target_admitted",
        ])
        self.assertEqual(result["cold"]["vlm_calls"], 64)
        self.assertEqual(result["warm"]["vlm_calls"], 8)
        self.assertEqual(result["delta"]["actual_calls_saved"], 56)


class ActualCallInstrumentationTests(unittest.TestCase):
    def test_openai_backend_counts_each_executed_model_request(self):
        class Message:
            def __init__(self, content):
                self.content = content

        class Completions:
            def __init__(self):
                self.responses = ["", '{"has_concept": false}']

            def create(self, **_kwargs):
                content = self.responses.pop(0)
                return type("Response", (), {
                    "choices": [type("Choice", (), {"message": Message(content)})()],
                })()

        backend = OpenAIBackend.__new__(OpenAIBackend)
        backend.model = "nemotron-test"
        backend.model_name = "nemotron-test"
        backend.client = cast(OpenAI, type("Client", (), {
            "chat": type("Chat", (), {"completions": Completions()})(),
        })())
        backend.call_count = 0

        with NamedTemporaryFile(suffix=".jpg") as frame:
            Path(frame.name).write_bytes(b"not-a-real-jpeg")
            backend.ask(Path(frame.name), "teacher context")

        self.assertEqual(backend.call_count, 2)


class OutputQualityTests(unittest.TestCase):
    @override
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.video = Path(self.tmp.name) / "kCc8FmEb1nY"
        shutil.copytree(SAMPLE, self.video)
        self.specs = json.loads((self.video / "concepts.json").read_text())

    @override
    def tearDown(self):
        self.tmp.cleanup()

    def _write(self, name, specs):
        path = self.video / name
        path.write_text(json.dumps(specs))
        return path

    def test_committed_sample_scores_clean(self):
        score = score_file(SAMPLE / "concepts.json")
        self.assertEqual(score["count"], 55)
        self.assertEqual(score["quality_score"], 1.0)
        self.assertEqual(score["problems"], [])

    def test_duration_falls_back_to_the_furthest_artifact_timestamp(self):
        self.assertEqual(video_duration(self.video), 6981.76)
        (self.video / "metadata.json").write_text(json.dumps({"duration": 7000.5}))
        self.assertEqual(video_duration(self.video), 7000.5)

    def test_each_check_flags_its_own_defect(self):
        good = self.specs[0]
        broken = {
            "valid_rate": {**good, "widget": "hologram"},
            "required_fields_rate": {**good, "title": "  "},
            "time_in_range_rate": {**good, "time": 99999.0},
            "frame_known_rate": {**good, "frame": "f_999999.jpg"},
            "widget_correct_rate": {**good, "params": {"logits": [1, 2], "temperature": 0}},
        }
        for metric, spec in broken.items():
            with self.subTest(metric=metric):
                score = score_concepts([good, spec], duration=6981.76,
                                       frames=[{"file": good["frame"], "time": good["time"]}])
                self.assertEqual(score[metric], 0.5)
                self.assertIn(metric.removesuffix("_rate"), {p["check"] for p in score["problems"]})

    def test_widget_correctness_catches_what_valid_lets_through(self):
        ragged = {"has_concept": True, "widget": "matrix_mul", "title": "t", "explanation": "e",
                  "params": {"a": [[1, 2], [3]], "b": [[1], [2]]}}
        sliders: list[dict[str, str | int] | str] = [
            {"name": "a", "min": 0, "max": 2, "value": 1}]
        plot = {"has_concept": True, "widget": "function_plot", "title": "t", "explanation": "e",
                "params": {"expr": "a * Math.exp(-b * x)", "sliders": sliders}}
        self.assertFalse(widget_correct(ragged))
        self.assertFalse(widget_correct(plot))  # `b` is neither x nor a slider
        sliders.append("b")
        self.assertTrue(widget_correct(plot))
        plot["params"]["expr"] = "y = 1.5e-3 * Math.pow(x, 2)"
        self.assertTrue(widget_correct(plot))

    def test_compare_passes_identical_runs_and_flags_a_degraded_one(self):
        base = score_file(self._write("concepts.base.json", self.specs))
        self.assertEqual(compare_scores(base, base), [])

        degraded = copy.deepcopy(self.specs)
        for spec in degraded[:10]:
            spec["time"] = -1
        regressions = compare_scores(base, score_file(self._write("concepts.bad.json", degraded)))
        self.assertTrue(any(r.startswith("time_in_range_rate") for r in regressions))

        regressions = compare_scores(base, score_file(self._write("concepts.few.json", self.specs[:20])))
        self.assertEqual([r.split(":")[0] for r in regressions], ["count"])

    def test_small_drops_within_threshold_are_tolerated(self):
        degraded = copy.deepcopy(self.specs)
        degraded[0]["time"] = -1  # 1/55 ≈ 0.018 drop
        base = score_file(self._write("concepts.base.json", self.specs))
        cand = score_file(self._write("concepts.cand.json", degraded))
        self.assertEqual(compare_scores(base, cand, threshold=0.05), [])
        self.assertNotEqual(compare_scores(base, cand, threshold=0.01), [])

    def test_cli_exit_codes(self):
        base = self._write("concepts.base.json", self.specs)
        bad = copy.deepcopy(self.specs)
        for spec in bad:
            spec["frame"] = "missing.jpg"
        cand = self._write("concepts.cand.json", bad)
        quiet = lambda argv: _silenced(eval_main, argv)
        self.assertEqual(quiet(["score", str(base)]), 0)
        self.assertEqual(quiet(["score", str(cand), "--min-score", "0.9"]), 1)
        self.assertEqual(quiet(["compare", "--base", str(base), "--cand", str(base)]), 0)
        self.assertEqual(quiet(["compare", "--base", str(base), "--cand", str(cand)]), 1)

    def test_module_entry_point_dispatches_to_the_eval(self):
        proc = subprocess.run([sys.executable, "-m", "agent.paired", "score", str(SAMPLE / "concepts.json")],
                              cwd=ROOT, capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(proc.stdout)["pooled"]["quality_score"], 1.0)


def _silenced(fn, *args):
    import contextlib
    import io
    with contextlib.redirect_stdout(io.StringIO()):
        return fn(*args)


if __name__ == "__main__":
    unittest.main()
