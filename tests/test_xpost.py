"""agent/xpost.py: quality gate, post copy, the post log and the weekly job. Hermetic: the
LLM, X, YouTube and the public site are all fakes."""
import json
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from typing import TypedDict

import pytest

from agent import quality, video_page, xclient, xpost

VID = "kCc8FmEb1nY"
LINK = f"https://8kedu.com/v/{VID}"


class Spec(TypedDict):
    has_concept: bool
    widget: str
    title: str
    explanation: str
    params: Mapping[str, object]
    time: float
    frame: str


def _spec(widget="softmax", title="Softmax temperature", t=60.0,
          explanation="Temperature flattens it.") -> Spec:
    params: Mapping[str, object] = {
        "softmax": {"logits": [1.0, 2.0]}, "function_plot": {"expr": "x^2"},
        "attention": {"q": [[1]], "k": [[1]]}, "matrix_mul": {"a": [[1]], "b": [[1]]}}[widget]
    return {"has_concept": True, "widget": widget, "title": title, "explanation": explanation,
            "params": params, "time": t, "frame": f"f_{int(t):06d}.jpg"}


GOOD = [_spec("softmax", "Softmax temperature", 60), _spec("attention", "Self-attention weights", 600),
        _spec("matrix_mul", "Batched matrix multiply", 900), _spec("function_plot", "Loss curve", 1200),
        _spec("softmax", "Sampling the next token", 1500)]


@pytest.fixture
def data(tmp_path, monkeypatch):
    root = tmp_path / "data"
    monkeypatch.setattr(video_page, "DATA", root)
    monkeypatch.setattr(xpost, "DATA", root)
    monkeypatch.setattr(xpost, "LOG", root / "xposts.jsonl")
    monkeypatch.delenv("KEDU_PUBLIC_URL", raising=False)
    monkeypatch.delenv("KEDU_XPOST_MIN_WIDGETS", raising=False)
    monkeypatch.delenv("KEDU_XPOST_MIN_SCORE", raising=False)
    monkeypatch.delenv("X_POST_LIVE", raising=False)
    monkeypatch.setattr(xclient, "urlopen", _refuse)
    monkeypatch.setattr(xpost, "urlopen", _refuse)
    return root


def _refuse(*a, **k):
    raise AssertionError("a test tried to reach the network")


def _write_eval(root, vid=VID, **overrides):
    payload = {
        "vid": vid,
        "rubric_version": quality.RUBRIC_VERSION,
        "status": "ok",
        "score": 83,
        "edu_meter": "8K",
        "subscores": {"correctness": 90, "usefulness": 67,
                      "interactivity": 90, "coverage": 83},
        "judge_model": "fake-judge",
        "created_at": "2026-12-27T01:17:42+00:00",
    }
    payload.update(overrides)
    path = root / vid / "eval.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload))
    return path


def _video(root, specs=GOOD, transcript=True, duration=2000.0, vid=VID):
    d = root / vid
    d.mkdir(parents=True, exist_ok=True)
    (d / "concepts.json").write_text(json.dumps(specs))
    cues = [{"start": 0, "end": 5, "text": "hi everyone"}] if transcript else []
    (d / "transcript.json").write_text(json.dumps(cues))
    if duration:
        (d / "metadata.json").write_text(json.dumps({"duration": duration}))
    _write_eval(root, vid=vid)
    return d


# ---------- gate ----------

def test_gate_passes_a_good_video(data):
    _video(data)
    assert xpost.gate(VID) == []


def test_gate_passes_the_committed_sample():
    assert xpost.gate(VID, data=video_page.ROOT / "data") == []


def test_gate_needs_concepts(data):
    assert xpost.gate(VID) == ["no concepts.json — the video has not been analyzed"]


def test_gate_counts_only_valid_specs(data):
    broken = {**_spec(), "params": {"logits": "nope"}}
    _video(data, GOOD[:3] + [broken, broken])
    assert xpost.gate(VID) == ["only 3 valid widget specs (need 5)"]


def test_gate_needs_a_transcript(data):
    _video(data, transcript=False)
    assert xpost.gate(VID) == ["no transcript"]


def test_gate_flags_widgets_past_the_end_and_empty_explanations(data):
    _video(data, GOOD + [_spec(t=9999), _spec(explanation="  ")])
    reasons = xpost.gate(VID)
    assert any("past the video's end" in r for r in reasons)
    assert any("empty explanation" in r for r in reasons)


def test_gate_falls_back_to_transcript_for_duration(data):
    d = _video(data, GOOD, duration=None)
    (d / "transcript.json").write_text(json.dumps([{"start": 0, "end": 1600, "text": "hi"}]))
    assert xpost.gate(VID) == []


def test_gate_refuses_a_low_quality_score(data):
    _video(data)
    _write_eval(data, score=54, edu_meter="5K")
    assert xpost.gate(VID) == ["quality score 54 below minimum 60"]


def test_gate_refuses_a_missing_eval(data):
    _video(data)
    (data / VID / "eval.json").unlink()
    assert xpost.gate(VID) == ["no EDU-METER eval — score the video before posting"]
    assert xpost.load_eval(VID) is None


def test_gate_refuses_a_stale_rubric_score(data):
    _video(data)
    _write_eval(data, rubric_version="edu-meter-v0", score=99)
    reasons = xpost.gate(VID)
    assert len(reasons) == 1
    assert "stale EDU-METER eval" in reasons[0]
    assert "edu-meter-v0" in reasons[0] and quality.RUBRIC_VERSION in reasons[0]


def test_gate_refuses_judge_unavailable_without_a_grade(data):
    _video(data)
    _write_eval(data, status="judge_unavailable", score=None, edu_meter=None)
    assert xpost.gate(VID) == ["EDU-METER eval status is judge_unavailable"]


def test_gate_refuses_missing_or_invalid_score(data):
    _video(data)
    _write_eval(data, score=None, edu_meter=None)
    reasons = xpost.gate(VID)
    assert reasons and "score" in reasons[0]
    _write_eval(data, score=101)
    assert xpost.gate(VID) == ["EDU-METER eval has a missing or invalid score"]


def test_gate_threshold_is_configurable_by_env(data, monkeypatch):
    _video(data)
    assert xpost.min_eval_score() == 60
    assert xpost.eval_threshold("edu-meter-v1") == 60
    monkeypatch.setenv("KEDU_XPOST_MIN_SCORE", "90")
    assert xpost.min_eval_score() == 90
    assert xpost.eval_threshold(quality.RUBRIC_VERSION) == 90
    assert xpost.gate(VID) == ["quality score 83 below minimum 90"]
    monkeypatch.setenv("KEDU_XPOST_MIN_SCORE", "83")
    assert xpost.gate(VID) == []
    assert xpost.min_eval_score("unknown-rubric") == 83


def test_gate_passes_at_default_threshold_boundary(data):
    _video(data)
    _write_eval(data, score=60, edu_meter="6K")
    assert xpost.gate(VID) == []


# ---------- copy ----------

def test_x_length_counts_links_as_23_and_wide_chars_as_2():
    assert xpost.x_length("hi https://example.com/a/very/long/path/indeed") == 3 + 23
    assert xpost.x_length("日本") == 4
    assert xpost.x_length("•") == 2  # U+2022 sits outside twitter-text's weight-1 ranges


def test_llm_copy_is_assembled_with_our_link(data):
    _video(data)
    calls = []

    def llm(system, user):
        calls.append(user)
        return {"hook": "Karpathy's GPT lecture, but you can poke it. https://evil.example",
                "bullets": ["Drag softmax temperature", "Watch attention weights shift", "Multiply batched matrices"],
                "hashtags": ["#MachineLearning", "LLM", "#a b"]}

    copy = xpost.generate_copy(VID, LINK, llm)
    assert copy["source"] == "llm"
    assert "evil.example" not in copy["text"]
    assert copy["text"].endswith(LINK)
    assert "• Watch attention weights shift" in copy["text"]
    assert "#MachineLearning #LLM #ab" in copy["text"]
    assert xpost.x_length(copy["text"]) <= 280
    assert "Self-attention weights" in calls[0]


def test_overlong_llm_copy_sheds_parts_then_falls_back(data):
    _video(data)
    wordy = {"hook": "x" * 100, "bullets": ["y" * 70] * 3, "hashtags": ["#Long"] * 3}
    copy = xpost.generate_copy(VID, LINK, lambda s, u: wordy)
    assert copy["source"] == "llm" and len(copy["bullets"]) == 3
    assert copy["text"].count("•") == 2  # the third bullet went first
    hopeless = {"hook": "z" * 400, "bullets": ["b" * 90, "c" * 90], "hashtags": []}
    assert xpost.generate_copy(VID, LINK, lambda s, u: hopeless)["source"] == "template"


def test_keyframe_falls_back_to_storage(data, monkeypatch):
    _video(data, GOOD)
    from agent import storage
    seen = []
    def fake_fetch(video_id, name):
        seen.append((video_id, name))
        return b"jpeg-bytes"
    monkeypatch.setattr(storage, "fetch_frame", fake_fetch)
    path = xpost.keyframe(VID)
    assert path is not None and path.name == "f_000060.jpg"
    assert path.read_bytes() == b"jpeg-bytes"
    assert seen == [(VID, "f_000060.jpg")]


def test_keyframe_falls_back_to_thumbnail_when_storage_misses(data, monkeypatch):
    _video(data, GOOD)
    from agent import storage
    monkeypatch.setattr(storage, "fetch_frame", lambda video_id, name: None)
    class Page:
        status = 200
        def __enter__(self): return self
        def __exit__(self, *exc): return False
        def read(self, n=-1): return b"thumbnail-bytes"
    monkeypatch.setattr(xpost, "urlopen", lambda req, timeout: Page())
    path = xpost.keyframe(VID)
    assert path is not None and path.name == "thumbnail.jpg"
    assert path.read_bytes() == b"thumbnail-bytes"


def test_template_when_the_llm_is_down(data):
    _video(data)

    def down(system, user):
        raise ConnectionError("no model")

    copy = xpost.generate_copy(VID, LINK, down)
    assert copy["source"] == "template"
    assert copy["text"].endswith(LINK)
    assert 2 <= copy["text"].count("•") <= 3
    assert xpost.x_length(copy["text"]) <= 280
    assert copy == xpost.generate_copy(VID, LINK, None)  # deterministic


def test_run_one_logs_model_attempts_in_the_post_log(data, monkeypatch):
    _video(data)

    def fake_default(attempts):
        def llm(system, user):
            if attempts is not None:
                attempts.append({"model": "free/a:free", "attempt": 1, "status": "ok",
                                 "final_model": "free/a:free"})
            return {"hook": "A lecture, as widgets you can play with",
                    "bullets": ["Drag softmax temperature", "Watch attention weights"],
                    "hashtags": ["#MachineLearning"]}
        return llm

    monkeypatch.setattr(xpost, "_default_llm", fake_default)
    entry = xpost.run_one(VID, use_llm=True, log=lambda _: None)

    assert entry["copy_source"] == "llm"
    assert entry["model_attempts"][0]["model"] == "free/a:free"
    assert entry["final_model"] == "free/a:free"
    assert xpost.recent()[0]["model_attempts"] == entry["model_attempts"]


def test_template_fits_even_with_a_huge_title(data):
    d = _video(data)
    (d / "metadata.json").write_text(json.dumps({"title": "W" * 500, "duration": 2000}))
    long_specs = [{**s, "title": s["title"] * 10} for s in GOOD]
    (d / "concepts.json").write_text(json.dumps(long_specs))
    copy = xpost.generate_copy(VID, LINK, None)
    assert xpost.x_length(copy["text"]) <= 280


# ---------- run_one, verification, log ----------

class _Page:
    def __init__(self, body, status=200):
        self.body, self.status = body.encode(), status

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, n=-1):
        return self.body


def _share_page(vid=VID):
    return video_page.inject("<html><head><title>x</title></head><body></body></html>",
                             video_page.preview(vid))


def test_verify_link_wants_this_videos_og_url():
    assert xpost.verify_link(LINK, VID, lambda req, timeout: _Page(_share_page()))
    spa_fallback = "<html><head><title>8kEdu</title></head></html>"
    assert not xpost.verify_link(LINK, VID, lambda req, timeout: _Page(spa_fallback))

    def down(req, timeout):
        raise OSError("refused")
    assert not xpost.verify_link(LINK, VID, down)


def test_dry_run_logs_and_never_posts(data):
    d = _video(data)
    (d / "frames").mkdir()
    (d / "frames" / "f_000060.jpg").write_bytes(b"\xff\xd8jpeg")
    lines = []
    entry = xpost.run_one(VID, use_llm=False, log=lines.append)
    assert entry["status"] == "dry_run"
    assert entry["tweet_id"] is None and entry["link_resolved"] is None
    assert entry["media"] == "f_000060.jpg"
    assert sum("[x dry-run]" in line for line in lines) == 2  # media upload + tweet
    assert xpost.recent() == [entry]


def test_gate_failure_skips_logs_and_never_touches_x(data):
    _video(data, GOOD[:2])

    class Boom:
        live = True

        def upload_media(self, *a):
            raise AssertionError("must not post")

        post = upload_media

    entry = xpost.run_one(VID, live=True, client=Boom(), log=lambda _: None)
    assert entry["status"] == "skipped"
    assert entry["reasons"] == ["only 2 valid widget specs (need 5)"]
    assert xpost.recent()[0]["status"] == "skipped"


def test_low_score_is_skipped_and_logged_with_eval_fields(data):
    _video(data)
    _write_eval(data, score=54, edu_meter="5K", judge_model="judge-x")
    entry = xpost.run_one(VID, live=True, use_llm=False, log=lambda _: None)
    assert entry["status"] == "skipped"
    assert entry["reasons"] == ["quality score 54 below minimum 60"]
    assert entry["quality_score"] == 54 and entry["edu_meter"] == "5K"
    assert entry["rubric_version"] == quality.RUBRIC_VERSION
    assert entry["judge_model"] == "judge-x"
    assert xpost.recent()[0]["status"] == "skipped"


def test_judge_unavailable_skip_carries_no_score(data):
    _video(data)
    _write_eval(data, status="judge_unavailable", score=None, edu_meter=None,
                judge_model="")
    entry = xpost.run_one(VID, live=True, use_llm=False, log=lambda _: None)
    assert entry["status"] == "skipped"
    assert entry["reasons"] == ["EDU-METER eval status is judge_unavailable"]
    assert entry["quality_score"] is None and entry["edu_meter"] is None
    assert entry["judge_model"] is None


def test_high_score_dry_run_logs_eval_metadata(data):
    _video(data)
    _write_eval(data, score=95, edu_meter="8K", judge_model="glm-5.3-flash")
    entry = xpost.run_one(VID, use_llm=False, log=lambda _: None)
    assert entry["status"] == "dry_run"
    assert entry["edu_meter"] == "8K"
    assert entry["quality_score"] == 95
    assert entry["rubric_version"] == quality.RUBRIC_VERSION
    assert entry["judge_model"] == "glm-5.3-flash"
    assert xpost.recent()[0]["quality_score"] == 95


def test_live_post_records_tweet_and_verified_link(data):
    _video(data)
    sent = []

    class FakeX:
        live = True

        def upload_media(self, path):
            raise AssertionError("no frames on disk, so no upload")

        def post(self, text, media_ids=None):
            sent.append((text, media_ids))
            return {"id": "1850000000000000000", "text": text, "dry_run": False}

    entry = xpost.run_one(VID, live=True, client=FakeX(), llm=lambda s, u: {}, log=lambda _: None,
                          opener=lambda req, timeout: _Page(_share_page()))
    assert entry["status"] == "posted"
    assert entry["tweet_id"] == "1850000000000000000"
    assert entry["link"] == LINK and entry["link_resolved"] is True
    assert entry["media"] is None and sent[0][1] == []
    logged = xpost.recent()[0]
    assert {"ts", "video_id", "tweet_id", "link", "link_resolved"} <= set(logged)


def test_live_without_keys_is_an_error_not_a_post(data, monkeypatch):
    _video(data)
    for name in xclient.Credentials.ENV:
        monkeypatch.delenv(name, raising=False)
    entry = xpost.run_one(VID, live=True, use_llm=False, log=lambda _: None)
    assert entry["status"] == "error" and "X_API_KEY" in entry["error"]


# ---------- weekly job ----------

def _ago(**delta):
    return (datetime.now(timezone.utc) - timedelta(**delta)).isoformat()


def test_due_once_a_week_with_daily_retries(data):
    assert xpost.due()
    xpost.record({"ts": _ago(days=2), "trigger": "weekly", "status": "dry_run", "video_id": VID})
    assert not xpost.due()
    xpost.LOG.unlink()
    xpost.record({"ts": _ago(hours=3), "trigger": "weekly", "status": "error", "video_id": VID})
    assert not xpost.due()
    xpost.LOG.unlink()
    xpost.record({"ts": _ago(days=2), "trigger": "weekly", "status": "error", "video_id": VID})
    xpost.record({"ts": _ago(hours=1), "trigger": "manual", "status": "posted", "video_id": VID})
    assert xpost.due()


def test_pick_video_skips_already_posted(data):
    xpost.record({"ts": _ago(days=30), "trigger": "weekly", "status": "posted", "video_id": "aaaaaaaaaaa"})
    queries = []

    def find(query, n):
        queries.append(query)
        return [{"id": "aaaaaaaaaaa", "title": "old"}, {"id": "bbbbbbbbbbb", "title": "new"}]

    picked = xpost.pick_video(find, week=1)
    assert picked is not None
    assert picked["id"] == "bbbbbbbbbbb"
    assert len(queries) == 1


def test_a_daily_retry_moves_past_a_gate_skipped_video(data):
    xpost.record({"ts": _ago(days=2), "trigger": "weekly", "status": "skipped", "video_id": "aaaaaaaaaaa"})
    xpost.record({"ts": _ago(days=3), "trigger": "weekly", "status": "error", "video_id": "ccccccccccc"})
    find = lambda q, n: [{"id": "aaaaaaaaaaa"}, {"id": "ccccccccccc"}, {"id": "bbbbbbbbbbb"}]
    retried = xpost.pick_video(find, week=1)
    assert retried is not None
    assert retried["id"] == "ccccccccccc"  # errors may be transient


def test_pick_video_prefers_trending_selector(data):
    xpost.record({"ts": _ago(days=30), "trigger": "weekly", "status": "posted", "video_id": "aaaaaaaaaaa"})
    calls = []
    def selector():
        calls.append(1)
        return [
            {"vid": "aaaaaaaaaaa", "title": "old"},
            {"vid": "bbbbbbbbbbb", "title": "Trending lecture", "channel": "Science Channel",
             "category": "science", "views_per_hour": 1000},
        ]
    picked = xpost.pick_video(selector=selector)
    assert calls == [1]
    assert picked is not None
    assert picked["id"] == "bbbbbbbbbbb"
    assert picked["channel"] == "Science Channel"
    assert picked["query"] == "trending:science"


def test_pick_video_falls_back_to_curator_when_trending_exhausted(data):
    xpost.record({"ts": _ago(days=30), "trigger": "weekly", "status": "posted", "video_id": "aaaaaaaaaaa"})
    def selector():
        return [{"vid": "aaaaaaaaaaa", "title": "old"}]
    def find(query, n):
        return [{"id": "ccccccccccc", "title": "fallback"}]
    picked = xpost.pick_video(find, week=1, selector=selector)
    assert picked is not None and picked["id"] == "ccccccccccc"


def test_weekly_job_posts_exactly_one_video(data, monkeypatch):
    _video(data, vid="bbbbbbbbbbb")
    monkeypatch.setattr(xpost, "pick_video", lambda: {"id": "bbbbbbbbbbb", "title": "Attention, visualized"})
    processed = []
    monkeypatch.setattr(xpost, "ensure_analyzed", processed.append)
    entry = xpost.weekly_job(live=False, use_llm=False, log=lambda _: None)
    assert entry is not None
    assert entry["status"] == "dry_run" and entry["trigger"] == "weekly"
    assert entry["video_id"] == "bbbbbbbbbbb" and len(processed) == 1
    assert "Attention, visualized" in entry["text"]
    assert xpost.weekly_job(live=False, use_llm=False, log=lambda _: None) is None
    assert len(xpost.recent()) == 1


def test_weekly_job_records_a_failed_analysis(data, monkeypatch):
    monkeypatch.setattr(xpost, "pick_video", lambda: {"id": "ccccccccccc", "title": "t"})

    def fail(video):
        raise RuntimeError("yt-dlp 403")
    monkeypatch.setattr(xpost, "ensure_analyzed", fail)
    entry = xpost.weekly_job(live=False)
    assert entry is not None
    assert entry["status"] == "error" and "yt-dlp 403" in entry["error"]


def test_curator_heartbeat_runs_the_weekly_job_and_survives_its_failure(data, monkeypatch):
    from agent import curator, db
    runs = []
    monkeypatch.setattr(db, "ensure_learner", lambda handle: "uid")
    monkeypatch.setattr(db, "log_run", lambda *a: runs.append(a))
    monkeypatch.delenv("KEDU_XPOST_WEEKLY", raising=False)
    monkeypatch.setattr(xpost, "weekly_job", lambda: {"status": "dry_run", "video_id": VID})
    ticked = curator.xpost_tick()
    assert ticked is not None
    assert ticked["status"] == "dry_run"
    assert runs[-1][1] == "xpost" and runs[-1][2]["action"] == "XPOST"

    def broken():
        raise RuntimeError("disk full")
    monkeypatch.setattr(xpost, "weekly_job", broken)
    ticked = curator.xpost_tick()
    assert ticked is not None
    assert ticked["status"] == "error"
    assert runs[-1][4] == "error"

    monkeypatch.setattr(xpost, "weekly_job", lambda: None)
    assert curator.xpost_tick() is None and len(runs) == 2
    monkeypatch.setenv("KEDU_XPOST_WEEKLY", "0")
    monkeypatch.setattr(xpost, "weekly_job", broken)
    assert curator.xpost_tick() is None


def test_agent_api_lists_recent_posts(data):
    from fastapi.testclient import TestClient
    from agent import api
    xpost.record({"ts": _ago(days=1), "video_id": VID, "status": "dry_run", "link": LINK})
    xpost.record({"ts": _ago(hours=1), "video_id": "bbbbbbbbbbb", "status": "skipped"})
    body = TestClient(api.app).get("/agent/xposts").json()
    assert body["ok"] and [p["video_id"] for p in body["posts"]] == ["bbbbbbbbbbb", VID]
