"""GET /api/anki: a moment becomes an Anki note with its quote, a timestamped link and the
keyframe. The frames are gitignored, so every test builds its own data dir and stays off the
network — a missing frame must still produce a card, never a download or a 500."""
import io
import json
import sqlite3
import tempfile
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

import anki
import serve

VID = "abcdefghijk"
CONCEPTS = [
    {"has_concept": True, "widget": "softmax", "title": "Softmax <temperature>",
     "explanation": "Temperature flattens the distribution.", "params": {"logits": [1, 2]},
     "time": 58.2, "frame": "f_000058.jpg"},
    {"has_concept": True, "widget": "attention", "title": "Masked attention",
     "explanation": "The tril mask hides the future.", "params": {"q": [[1]], "k": [[1]]},
     "time": 3431.0, "frame": "f_003431.jpg"},
]
CUES = [{"start": 55.0, "end": 60.0, "text": "so the temperature divides the logits"},
        {"start": 3430.0, "end": 3433.0, "text": "we mask with a lower triangular matrix"}]


@pytest.fixture
def client(monkeypatch, tmp_path):
    root = tmp_path / "data"
    (root / VID / "frames").mkdir(parents=True)
    (root / VID / "concepts.json").write_text(json.dumps(CONCEPTS))
    (root / VID / "transcript.json").write_text(json.dumps(CUES))
    Image.new("RGB", (64, 36), "white").save(root / VID / "frames" / "f_000058.jpg")
    monkeypatch.setattr(serve, "DATA", root)
    monkeypatch.setattr(serve, "resolve_frame", lambda path, _vid: (path, "local" if path.exists() else "off", 0))
    return TestClient(serve.app)


def notes(apkg: bytes) -> tuple[list[list[str]], dict[str, str], zipfile.ZipFile]:
    z = zipfile.ZipFile(io.BytesIO(apkg))
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "c.anki2"
        db.write_bytes(z.read("collection.anki2"))
        con = sqlite3.connect(db)
        rows: list[list[str]] = [r[0].split("\x1f") for r in con.execute("select flds from notes order by id")]
        con.close()
    media_raw = json.loads(z.read("media"))
    assert isinstance(media_raw, dict)
    media = {str(key): str(value) for key, value in media_raw.items()}
    return rows, media, z


def test_one_moment_carries_quote_link_and_frame(client):
    r = client.get(f"/api/anki?video={VID}&t=58")
    assert r.status_code == 200
    assert 'filename="8kedu-abcdefghijk-58s.apkg"' in r.headers["content-disposition"]
    rows, media, z = notes(r.content)
    assert len(rows) == 1
    front, back, quote, link, image, video, at = rows[0]
    assert front == "Softmax &lt;temperature&gt;"
    assert "flattens" in back
    assert "temperature divides the logits" in quote
    assert link == f"https://www.youtube.com/watch?v={VID}&t=58s"
    assert at == "0:58"
    assert list(media.values()) == ["8kedu_abcdefghijk_0000582.jpg"]
    assert f'src="{media["0"]}"' in image
    assert z.read("0")[:2] == b"\xff\xd8"


def test_no_time_exports_every_moment_and_a_missing_frame_still_makes_a_card(client):
    rows, media, _ = notes(client.get(f"/api/anki?video={VID}").content)
    assert [r[0] for r in rows] == ["Softmax &lt;temperature&gt;", "Masked attention"]
    assert rows[1][4] == ""
    assert rows[1][6] == "57:11"
    assert len(media) == 1


def test_repeated_t_picks_each_moment_once(client):
    rows, _, _ = notes(client.get(f"/api/anki?video={VID}&t=3431&t=58.2&t=58").content)
    assert [r[0] for r in rows] == ["Masked attention", "Softmax &lt;temperature&gt;"]


def test_bad_requests_are_client_errors(client):
    assert client.get("/api/anki?video=../../etc").status_code == 400
    assert client.get(f"/api/anki?video={VID}&t=999").status_code == 404
    assert client.get("/api/anki?video=zzzzzzzzzzz").status_code == 404


def test_guids_are_stable_so_a_reimport_updates_instead_of_duplicating():
    one = anki.build_deck(VID, "x", CONCEPTS[:1], lambda t: "", lambda c: None)
    two = anki.build_deck(VID, "x", CONCEPTS[:1], lambda t: "", lambda c: None)
    # Compare what is inside the zip: genanki stamps each member with the temp file's mtime,
    # so two builds a second apart differ in their headers but not in their notes.
    members = lambda b: {i.filename: zipfile.ZipFile(io.BytesIO(b)).read(i) for i in zipfile.ZipFile(io.BytesIO(b)).infolist()}
    assert members(one) == members(two)


def test_clock_and_tolerance():
    assert anki.clock(3725) == "1:02:05"
    assert anki.pick_moments(CONCEPTS, [59.5]) == [CONCEPTS[0]]
    assert anki.pick_moments(CONCEPTS, [60.0]) == []


def test_frame_paths_outside_the_frame_dir_are_skipped(tmp_path):
    frame = tmp_path / "frame.jpg"
    frame.write_bytes(b"\xff\xd8jpeg")
    outside = tmp_path / "sub" / ".." / "frame.jpg"
    deck = anki.build_deck(VID, "x", CONCEPTS[:1], lambda t: "", lambda c: str(outside))
    rows, media, _ = notes(deck)
    assert rows[0][4] == ""
    assert media == {}


def test_video_ids_cannot_traverse_the_media_path(tmp_path):
    frame = tmp_path / "frame.jpg"
    frame.write_bytes(b"\xff\xd8jpeg")
    with pytest.raises(ValueError):
        anki.build_deck("../evil", "x", CONCEPTS[:1], lambda t: "", lambda c: str(frame))
