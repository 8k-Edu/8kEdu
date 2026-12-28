import json
from pathlib import Path
from typing import Any

from agent import catalog_meta


def _spec(title: str = "Rings") -> dict[str, Any]:
    return {"widget": "notebook", "title": title, "explanation": "Why area is pi r squared."}


def test_fallback_overview_uses_moments_and_widgets():
    overview = catalog_meta.fallback_overview(
        specs=[_spec()], moments=[{"label": "Slicing rings"}, {"label": "Riemann sum"}],
        title="Calculus", genre="math")
    assert overview["summary"].startswith("Interactive widgets covering Slicing rings")
    assert overview["key_points"] == ["Slicing rings", "Riemann sum"]
    assert overview["topic"] == "math"
    assert overview["level"] is None


def test_generate_overview_uses_backend_and_validates_json():
    class Backend:
        model_name = "fake-model"

        def ask_text(self, prompt: str, system: str | None = None) -> str:
            assert "Slicing rings" in prompt
            return json.dumps({
                "summary": "A visual lesson about circles and slopes.",
                "key_points": ["Slice a circle", "Sum rings", "Notice the derivative"],
                "topic": "calculus intuition",
                "level": "intro",
            })

    overview = catalog_meta.generate_overview(
        "vid12345678", cues=[{"text": "Slicing rings into thin pieces."}],
        specs=[_spec()], title="Calculus", channel="Channel", backend=Backend())
    assert overview["summary"] == "A visual lesson about circles and slopes."
    assert overview["topic"] == "calculus intuition"
    assert overview["level"] == "intro"
    assert overview["model"] == "fake-model"


def test_generate_overview_falls_back_on_bad_reply():
    class Backend:
        model_name = "bad-model"

        def ask_text(self, prompt: str, system: str | None = None) -> str:
            return "not json"

    overview = catalog_meta.generate_overview(
        "vid12345678", cues=[], specs=[_spec()], title="Calculus", backend=Backend())
    assert overview["summary"] == "Interactive widgets for Calculus."
    assert overview["key_points"] == ["Rings"]
    assert overview["model"] == "deterministic"


def test_apply_catalog_metadata_writes_overview_and_allows_deterministic_fallback(tmp_path: Path):
    video = tmp_path / "vid12345678"
    video.mkdir()
    (video / "metadata.json").write_text(json.dumps({"title": "Calculus", "channel": "3Blue1Brown"}))
    result = catalog_meta.apply_catalog_metadata(
        "vid12345678", tmp_path, cues=[{"text": "Rings and slopes"}],
        specs=[_spec()], moments=[{"label": "Slicing rings"}],
        write_db=False, resolve_remote=False)
    stored = json.loads((video / "overview.json").read_text())
    assert stored["vid"] == "vid12345678"
    assert stored["summary"] == result["overview"]["summary"]
    assert stored["key_points"] == ["Slicing rings"]
    assert result["synced"] is False


def test_resolve_channel_extracts_avatar_and_url():
    class Runner:
        def __call__(self, video_id: str, timeout: float) -> dict[str, Any]:
            return {
                "title": "A Lecture",
                "channel": "3Blue1Brown",
                "channel_id": "UCYO_jab_esuFRV4b17AJtAw",
                "channel_url": "https://www.youtube.com/channel/UCYO_jab_esuFRV4b17AJtAw",
                "thumbnails": [
                    {"id": "0", "url": "https://i.ytimg.com/vi/abc/hq.jpg"},
                    {"id": "avatar_uncropped", "url": "https://yt3.googleusercontent.com/abc=s900-c-k-c0x00ffffff-no-rj"},
                ],
            }

    meta = catalog_meta.resolve_channel("vid12345678", runner=Runner())
    assert meta["channel"] == "3Blue1Brown"
    assert meta["channel_id"] == "UCYO_jab_esuFRV4b17AJtAw"
    assert meta["avatar_url"] == "https://yt3.googleusercontent.com/abc=s176-c-k-c0x00ffffff-no-rj"
    assert meta["title"] == "A Lecture"
