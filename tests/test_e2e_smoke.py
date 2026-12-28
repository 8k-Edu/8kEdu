"""Offline end-to-end smoke: YouTube URL → ingest → analyze → every widget renders.

The committed sample (data/kCc8FmEb1nY) stands in for the outside world: yt-dlp and ffmpeg
are replaced by fakes that write what they would have downloaded, and the vision backend
replays the sample's specs by frame time. Everything between those seams is the real code.
Sockets are blocked for the whole run, so a new network call fails here before it reaches CI.
"""
import json
import os
import shutil
import socket
import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image

import analyze
import ingest
from agent.paired import score_file

ROOT = Path(__file__).resolve().parent.parent
SAMPLE = ROOT / "data" / "kCc8FmEb1nY"
URL = "https://www.youtube.com/watch?v=kCc8FmEb1nY"


def _vtt(cues):
    def ts(sec):
        h, rem = divmod(sec, 3600)
        m, s = divmod(rem, 60)
        return f"{int(h):02d}:{int(m):02d}:{s:06.3f}"
    blocks = [f"{ts(c['start'])} --> {ts(c['end'])}\n{c['text']}" for c in cues]
    return "WEBVTT\n\n" + "\n\n".join(blocks) + "\n"


class FakeTools:
    """yt-dlp and ffmpeg, as far as ingest.main can tell."""

    def __init__(self, out: Path):
        self.out = out
        self.cues = json.loads((SAMPLE / "transcript.json").read_text())
        # The probed duration the sample was ingested at, recovered from its frame spacing.
        last = json.loads((SAMPLE / "frames.json").read_text())[-1]["time"]
        self.duration = round(last * ingest.MAX_FRAMES / (ingest.MAX_FRAMES - 1), 3)

    def run(self, cmd, check=True, timeout=None):
        if "--merge-output-format" in cmd:
            (self.out / "video.mkv").write_bytes(b"not a real video")
        elif "--write-subs" in cmd:
            (self.out / "video.en.vtt").write_text(_vtt(self.cues))
        elif cmd[0] == "ffmpeg":
            pattern = Path(cmd[-1])
            for i in range(ingest.MAX_FRAMES):
                Image.new("RGB", (64, 36), (i, 80, 160)).save(pattern.parent / f"seq_{i + 1:06d}.jpg")
        else:
            raise AssertionError(f"unexpected command in offline ingest: {cmd}")
        return 0

    def chapters(self, _url, out):
        shutil.copy(SAMPLE / "chapters.json", out / "chapters.json")
        return json.loads((out / "chapters.json").read_text())


class ReplayBackend:
    """Answers each frame with the sample spec recorded for it, as raw model text."""

    def __init__(self):
        self.by_frame = {s["frame"]: s for s in json.loads((SAMPLE / "concepts.json").read_text())}
        self.model_name = "replay"
        self.call_count = 0

    def ask(self, frame, context, max_px=None, system=None):
        self.call_count += 1
        assert Path(frame).exists(), f"analyze asked about a frame ingest never wrote: {frame}"
        spec = self.by_frame.get(Path(frame).name)
        if not spec:
            return '{"has_concept": false}'
        answer = {k: v for k, v in spec.items() if k not in ("time", "frame")}
        return f"Here is the widget:\n{json.dumps(answer)}"


@pytest.fixture
def offline(monkeypatch):
    def refuse(*_args, **_kwargs):
        raise OSError("network access in the offline E2E smoke")
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setenv("KEDU_FRAME_REMOTE", "0")
    monkeypatch.setenv("KEDU_CONCURRENCY", "1")
    monkeypatch.setattr(analyze, "SYSTEM", analyze.SYSTEM)  # apply_genre rewrites it


def _app_can_render() -> bool:
    return bool(shutil.which("node") and (ROOT / "app" / "node_modules" / "vite").exists())


def test_url_to_rendered_widgets(offline, monkeypatch, tmp_path):
    out = tmp_path / "kCc8FmEb1nY"
    tools = FakeTools(out)
    monkeypatch.setattr(ingest, "run", tools.run)
    monkeypatch.setattr(ingest, "duration_sec", lambda _video: tools.duration)
    monkeypatch.setattr(ingest, "fetch_chapters", tools.chapters)

    monkeypatch.setattr(sys, "argv", ["ingest.py", URL, "--out", str(out)])
    ingest.main()

    frames = json.loads((out / "frames.json").read_text())
    assert len(frames) == ingest.MAX_FRAMES
    assert [f["file"] for f in frames] == [f["file"] for f in json.loads((SAMPLE / "frames.json").read_text())]
    assert len(json.loads((out / "transcript.json").read_text())) > 1000
    assert json.loads((out / "metadata.json").read_text())["duration"] == tools.duration

    backend = ReplayBackend()
    monkeypatch.setattr(analyze, "make_backend", lambda _name: backend)
    monkeypatch.setattr(sys, "argv", ["analyze.py", "--backend", "vllm", "--data", str(tmp_path),
                                      "--video", "kCc8FmEb1nY", "--genre", "auto"])
    analyze.main()

    assert backend.call_count == len(frames)
    score = score_file(out / "concepts.json")
    # The sample holds 55 specs on 55 distinct frames; the pipeline's semantic dedupe drops
    # one near-duplicate pair, so the replay yields 54 specs with one model answer per frame.
    assert len(backend.by_frame) == 55
    assert score["count"] == 54, score
    assert score["quality_score"] == 1.0, score["problems"]

    if not _app_can_render():
        if os.environ.get("KEDU_E2E_REQUIRE_RENDER") == "1":
            pytest.fail("node or app/node_modules missing; run `npm ci` in app/")
        pytest.skip("widget render step needs node and app/node_modules (npm ci in app/)")
    rendered = subprocess.run(
        ["node", "--test", "src/widgets.test.js"], cwd=ROOT / "app",
        env={**os.environ, "KEDU_CONCEPTS": str(out / "concepts.json")},
        capture_output=True, text=True, timeout=120)
    assert rendered.returncode == 0, rendered.stdout[-3000:] + rendered.stderr[-2000:]
    assert f"rendered {score['count']} widgets from {out / 'concepts.json'}" in rendered.stdout
