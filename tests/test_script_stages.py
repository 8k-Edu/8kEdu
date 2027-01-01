import json
import shutil
from collections.abc import Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

import analyze
from agent import analysis_pipeline, script_stages, video_meta

VID = "vidSCRIPT12"
DEFAULT_CUES = [
    (0.0, 5.0, "Welcome to rates."),
    (10.0, 20.0, "The rate doubles the growth."),
    (25.0, 35.0, "Growth depends on the rate."),
    (60.0, 75.0, "The matrix product combines rows and columns."),
    (90.0, 110.0, "Softmax turns logits into probabilities."),
]
DEFAULT_FRAMES = [
    (15.0, "f_000015.jpg"),
    (45.0, "f_000045.jpg"),
    (80.0, "f_000080.jpg"),
    (120.0, "f_000120.jpg"),
]


class FakeTextBackend:
    def __init__(self, responses: list[str | Exception]) -> None:
        self.responses = list(responses)
        self.prompts: list[str] = []
        self.schemas: list[dict[str, Any] | None] = []

    def complete_json(self, prompt: str, system: str | None = None, *,
                      schema: dict[str, Any] | None = None,
                      max_tokens: int | None = None) -> str:
        self.prompts.append(prompt)
        self.schemas.append(schema)
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class FakeVisionBackend:
    def __init__(self, response: str | Exception) -> None:
        self.response = response
        self.calls: list[dict[str, Any]] = []

    def ask_images_json(self, frames: Sequence[Path], prompt: str,
                        system: str | None = None, max_px: int | None = None, *,
                        schema: dict[str, Any] | None = None,
                        max_tokens: int | None = None) -> str:
        self.calls.append({"frames": list(frames), "prompt": prompt, "system": system,
                           "max_px": max_px, "schema": schema})
        if isinstance(self.response, Exception):
            raise self.response
        return self.response


def _context(tmp_path: Path, *, cues: list[tuple[float, float, str]] | None = None,
             frames: list[tuple[float, str]] | None = None,
             duration: float | None = 300.0) -> analysis_pipeline.VideoContext:
    video = tmp_path / VID
    (video / "frames").mkdir(parents=True, exist_ok=True)
    cue_list: list[video_meta.Cue] = [
        {"start": start, "end": end, "text": text}
        for start, end, text in (DEFAULT_CUES if cues is None else cues)]
    frame_list: list[video_meta.Frame] = []
    for time_value, name in (DEFAULT_FRAMES if frames is None else frames):
        (video / "frames" / name).write_bytes(b"\xff\xd8\xff\xd9")
        frame_list.append({"time": time_value, "file": name})
    return analysis_pipeline.VideoContext(
        video_id=VID, data_dir=tmp_path, video_dir=video, cues=cue_list,
        frames=frame_list, duration=duration)


def _moment(**overrides: Any) -> script_stages.ScriptMoment:
    payload: dict[str, Any] = {
        "start": 10.0,
        "end": 35.0,
        "title": "Growth rate",
        "key_idea": "The rate doubles the growth.",
        "importance": 3,
        "teaching_time": 34.0,
        "key_terms": ["rate", "growth"],
        "suggested_pattern": "slider",
    }
    payload.update(overrides)
    return script_stages.ScriptMoment.model_validate(payload)


def _planner_payload() -> str:
    return json.dumps({"moments": [
        {"start": 10.0, "end": 35.0, "title": "Growth rate",
         "key_idea": "The rate doubles the growth.", "importance": 3,
         "teaching_time": 34.0, "key_terms": ["rate", "growth"],
         "suggested_pattern": "slider"},
        {"start": 90.0, "end": 110.0, "title": "Softmax",
         "key_idea": "Softmax turns logits into probabilities.", "importance": 2,
         "teaching_time": 108.0, "key_terms": ["softmax"],
         "suggested_pattern": "dial"},
    ]})


def _brief_payload(primary_frame: str = "f_000045.jpg") -> str:
    return json.dumps({
        "claim": "The rate doubles the growth.",
        "observations": [
            {"file": "f_000045.jpg", "description": "a table of rates", "relevant": True},
            {"file": "f_000080.jpg", "description": "the teacher's face", "relevant": False},
        ],
        "primary_frame": primary_frame,
        "frame_visual": "a two-column table",
        "on_screen_text": "rate | growth",
        "numbers": ["2x", "10%"],
        "bounds": ["rate 1-5"],
        "terms_introduced": ["rate"],
        "what_not_to_invent": ["do not add a third column"],
        "best_interaction": "drag the rate",
    })


def _sampled(tmp_path: Path, frames_per_moment: int = 3) -> list[script_stages.SampledFrame]:
    planner = script_stages.ScriptFirstPlanner()
    context = _context(tmp_path)
    return planner.sample_frames(context, _moment(), frames_per_moment)


def test_plan_moments_reads_only_the_script(tmp_path: Path) -> None:
    context = _context(tmp_path)
    shutil.rmtree(context.video_dir / "frames")
    backend = FakeTextBackend([_planner_payload()])

    plan = script_stages.ScriptFirstPlanner().plan_moments(context, backend, 2)

    assert [moment.title for moment in plan.moments] == ["Growth rate", "Softmax"]
    prompt = backend.prompts[0]
    assert "[10.0-20.0s] The rate doubles the growth." in prompt
    assert "Video duration: 300.0s" in prompt
    assert "f_000045.jpg" not in prompt
    assert backend.schemas[0] == script_stages.ScriptPlan.model_json_schema()


def test_plan_moments_drops_invalid_items_and_keeps_the_rest(tmp_path: Path) -> None:
    payload = json.loads(_planner_payload())
    payload["moments"].insert(0, {"start": 1.0, "title": "half a moment"})
    backend = FakeTextBackend([json.dumps(payload)])

    plan = script_stages.ScriptFirstPlanner().plan_moments(_context(tmp_path), backend, 5)

    assert [moment.title for moment in plan.moments] == ["Growth rate", "Softmax"]
    assert len(plan.warnings) == 1
    assert plan.warnings[0].startswith("dropped moment 0:")


def test_plan_moments_dedupes_and_truncates(tmp_path: Path) -> None:
    payload = json.loads(_planner_payload())
    payload["moments"].append({
        "start": 30.0, "end": 45.0, "title": "Repeat", "key_idea": "Same idea again.",
        "importance": 1, "teaching_time": 36.0, "key_terms": []})
    backend = FakeTextBackend([json.dumps(payload)])

    plan = script_stages.ScriptFirstPlanner().plan_moments(_context(tmp_path), backend, 5)

    assert [moment.title for moment in plan.moments] == ["Growth rate", "Softmax"]
    assert any("within 12s" in warning for warning in plan.warnings)


def test_plan_moments_truncates_to_the_requested_count(tmp_path: Path) -> None:
    backend = FakeTextBackend([_planner_payload()])

    plan = script_stages.ScriptFirstPlanner().plan_moments(_context(tmp_path), backend, 1)

    assert [moment.title for moment in plan.moments] == ["Growth rate"]
    assert any("kept the 1 most important" in warning for warning in plan.warnings)


def test_plan_moments_clips_to_the_video_and_drops_past_the_end(tmp_path: Path) -> None:
    payload = {"moments": [
        {"start": 280.0, "end": 400.0, "title": "Late", "key_idea": "A late claim.",
         "importance": 2, "teaching_time": 320.0, "key_terms": []},
        {"start": 400.0, "end": 420.0, "title": "Past", "key_idea": "Beyond the video.",
         "importance": 3, "teaching_time": 410.0, "key_terms": []},
    ]}
    backend = FakeTextBackend([json.dumps(payload)])

    plan = script_stages.ScriptFirstPlanner().plan_moments(_context(tmp_path), backend, 3)

    assert len(plan.moments) == 1
    assert plan.moments[0].end == 300.0
    assert plan.moments[0].teaching_time == 300.0
    assert any("starts past the video end" in warning for warning in plan.warnings)


@pytest.mark.parametrize("response", ["no json here", "", RuntimeError("boom")])
def test_plan_moments_rejects_unusable_model_output(tmp_path: Path, response: str | Exception) -> None:
    backend = FakeTextBackend([response])

    with pytest.raises(script_stages.ModelOutputError):
        script_stages.ScriptFirstPlanner().plan_moments(_context(tmp_path), backend, 2)


def test_plan_moments_requires_a_moments_list(tmp_path: Path) -> None:
    backend = FakeTextBackend([json.dumps({"chapters": []})])

    with pytest.raises(script_stages.ModelOutputError):
        script_stages.ScriptFirstPlanner().plan_moments(_context(tmp_path), backend, 2)


def test_teaching_time_is_clamped_into_the_chapter() -> None:
    assert _moment(teaching_time=1.0).teaching_time == 10.0
    assert _moment(teaching_time=90.0).teaching_time == 35.0


def test_moment_rejects_a_reversed_chapter() -> None:
    with pytest.raises(ValueError):
        _moment(start=40.0, end=20.0, teaching_time=30.0)


def test_sample_frames_returns_the_requested_count_in_time_order(tmp_path: Path) -> None:
    frames = _sampled(tmp_path, frames_per_moment=3)

    assert [frame.file for frame in frames] == [
        "f_000015.jpg", "f_000045.jpg", "f_000080.jpg"]
    assert [frame.reason for frame in frames] == ["before", "after", "after"]


def test_sample_frames_is_deterministic(tmp_path: Path) -> None:
    assert _sampled(tmp_path) == _sampled(tmp_path)


def test_sample_frames_breaks_distance_ties_toward_the_after_frame(tmp_path: Path) -> None:
    planner = script_stages.ScriptFirstPlanner()
    context = _context(tmp_path, frames=[(20.0, "before.jpg"), (30.0, "after.jpg")])

    frames = planner.sample_frames(context, _moment(teaching_time=25.0), 1)

    assert [frame.file for frame in frames] == ["after.jpg"]
    assert frames[0].reason == "after"


def test_sample_frames_tolerates_a_short_manifest(tmp_path: Path) -> None:
    planner = script_stages.ScriptFirstPlanner()
    context = _context(tmp_path, frames=[(45.0, "f_000045.jpg")])

    frames = planner.sample_frames(context, _moment(), 3)

    assert [frame.file for frame in frames] == ["f_000045.jpg"]
    assert frames[0].reason == "after"


def test_sample_frames_returns_nothing_without_a_manifest(tmp_path: Path) -> None:
    planner = script_stages.ScriptFirstPlanner()

    assert planner.sample_frames(_context(tmp_path, frames=[]), _moment(), 3) == []


def test_sample_frames_skips_malformed_manifest_entries(tmp_path: Path) -> None:
    planner = script_stages.ScriptFirstPlanner()
    context = _context(tmp_path, frames=DEFAULT_FRAMES)
    context.frames.insert(0, cast(video_meta.Frame, {"time": "soon", "file": "bad.jpg"}))
    context.frames.insert(0, {"time": -5.0, "file": "negative.jpg"})
    context.frames.append({"time": 45.0, "file": "f_000045.jpg"})

    frames = planner.sample_frames(context, _moment(), 10)

    assert [frame.file for frame in frames] == [
        "f_000015.jpg", "f_000045.jpg", "f_000080.jpg", "f_000120.jpg"]


def test_build_visual_brief_sends_every_sampled_frame_in_one_call(tmp_path: Path) -> None:
    frames = _sampled(tmp_path)
    backend = FakeVisionBackend(_brief_payload())

    brief = script_stages.ScriptFirstPlanner().build_visual_brief(
        _context(tmp_path), _moment(), frames, backend, max_px=256)

    assert len(backend.calls) == 1
    call = backend.calls[0]
    assert [Path(path).name for path in call["frames"]] == [
        "f_000015.jpg", "f_000045.jpg", "f_000080.jpg"]
    assert all(Path(path).is_file() for path in call["frames"])
    assert call["max_px"] == 256
    assert call["schema"] == script_stages.VisualBrief.model_json_schema()
    assert "The rate doubles the growth." in call["prompt"]
    for frame in frames:
        assert frame.file in call["prompt"]
    assert brief.primary_frame == "f_000045.jpg"
    assert brief.claim == "The rate doubles the growth."
    assert [item.relevant for item in brief.observations] == [True, False]
    assert brief.numbers == ["2x", "10%"]


def test_build_visual_brief_accepts_a_prefixed_primary_frame(tmp_path: Path) -> None:
    backend = FakeVisionBackend(_brief_payload("frames/f_000080.jpg"))

    brief = script_stages.ScriptFirstPlanner().build_visual_brief(
        _context(tmp_path), _moment(), _sampled(tmp_path), backend)

    assert brief.primary_frame == "f_000080.jpg"


def test_build_visual_brief_coerces_list_and_null_shape_variance(tmp_path: Path) -> None:
    payload = json.loads(_brief_payload())
    payload["on_screen_text"] = ["rate | growth", "growth = rate x time"]
    payload["frame_visual"] = None
    payload["best_interaction"] = 3
    payload["numbers"] = "2x"
    payload["bounds"] = None
    payload["observations"][0]["description"] = ["a table of rates", "two columns"]
    backend = FakeVisionBackend(json.dumps(payload))

    brief = script_stages.ScriptFirstPlanner().build_visual_brief(
        _context(tmp_path), _moment(), _sampled(tmp_path), backend)

    assert brief.on_screen_text == "rate | growth; growth = rate x time"
    assert brief.frame_visual == ""
    assert brief.best_interaction == "3"
    assert brief.numbers == ["2x"]
    assert brief.bounds == []
    assert brief.observations[0].description == "a table of rates; two columns"
    assert brief.claim == "The rate doubles the growth."


@pytest.mark.parametrize("field,value", [
    ("claim", None), ("claim", []), ("primary_frame", None),
])
def test_build_visual_brief_still_rejects_missing_meaningful_content(
        tmp_path: Path, field: str, value: object) -> None:
    payload = json.loads(_brief_payload())
    payload[field] = value

    with pytest.raises(script_stages.ModelOutputError, match="vision brief invalid"):
        script_stages.ScriptFirstPlanner().build_visual_brief(
            _context(tmp_path), _moment(), _sampled(tmp_path),
            FakeVisionBackend(json.dumps(payload)))


def test_build_visual_brief_rejects_a_frame_that_was_not_sampled(tmp_path: Path) -> None:
    backend = FakeVisionBackend(_brief_payload("f_000120.jpg"))

    with pytest.raises(script_stages.ModelOutputError, match="not one of the sampled frames"):
        script_stages.ScriptFirstPlanner().build_visual_brief(
            _context(tmp_path), _moment(), _sampled(tmp_path), backend)


def test_build_visual_brief_needs_frames_on_disk(tmp_path: Path) -> None:
    planner = script_stages.ScriptFirstPlanner()
    context = _context(tmp_path)
    frames = planner.sample_frames(context, _moment(), 3)
    (context.video_dir / "frames" / "f_000045.jpg").unlink()
    backend = FakeVisionBackend(_brief_payload())

    with pytest.raises(script_stages.NoFramesError, match="missing on disk"):
        planner.build_visual_brief(context, _moment(), frames, backend)
    assert backend.calls == []


def test_build_visual_brief_refuses_an_empty_frame_list(tmp_path: Path) -> None:
    with pytest.raises(script_stages.NoFramesError):
        script_stages.ScriptFirstPlanner().build_visual_brief(
            _context(tmp_path), _moment(), [], FakeVisionBackend(_brief_payload()))


@pytest.mark.parametrize("response", [
    "not json at all",
    json.dumps({"primary_frame": "f_000045.jpg"}),
    RuntimeError("vision down"),
])
def test_build_visual_brief_rejects_unusable_model_output(
        tmp_path: Path, response: str | Exception) -> None:
    with pytest.raises(script_stages.ModelOutputError):
        script_stages.ScriptFirstPlanner().build_visual_brief(
            _context(tmp_path), _moment(), _sampled(tmp_path), FakeVisionBackend(response))


class _FakeCompletions:
    def __init__(self, response: Any) -> None:
        self.response = response
        self.calls: list[dict[str, Any]] = []

    def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        return self.response


def test_opencode_ask_images_json_sends_all_frames_in_one_request(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(analyze, "_jpeg_bytes", lambda frame, max_px: b"jpeg")
    monkeypatch.setenv("OPENCODE_API_KEY_SHARED", "oc_sk_test")
    backend = analyze.OpenCodeBackend("oc_sk_test", ["model-a"])
    response = SimpleNamespace(
        model="model-a",
        choices=[SimpleNamespace(message=SimpleNamespace(content=_brief_payload()))],
        usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5, total_tokens=15, cost=0),
    )
    completions = _FakeCompletions(response)
    backend.client = cast(Any, SimpleNamespace(
        chat=SimpleNamespace(completions=completions)))

    frames = _sampled(tmp_path)
    brief = script_stages.ScriptFirstPlanner().build_visual_brief(
        _context(tmp_path), _moment(), frames, backend)

    assert brief.primary_frame == "f_000045.jpg"
    assert len(completions.calls) == 1
    content = completions.calls[0]["messages"][1]["content"]
    assert sum(1 for block in content if block["type"] == "image_url") == len(frames)
    assert content[-1]["type"] == "text"
