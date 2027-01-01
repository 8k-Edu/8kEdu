"""Language decks: Card kinds become lean Anki notes, media rides along best-effort, and
GET /api/anki/deck packages a detected language video from its transcript and frames."""
import io
import json
import sqlite3
import subprocess
import tempfile
import zipfile
from pathlib import Path
from typing import TypedDict, cast

import pytest
from fastapi.testclient import TestClient
from PIL import Image

import anki
import serve
from agent import decisions
from agent.subjects.language import media as language_media
from agent.subjects.language.cards import (
    ClozeCard,
    PatternCard,
    SentenceMiningCard,
    VocabularyCard,
)
from agent.subjects.language.types import Card, ConjugationRule, Form
from agent.video_meta import Frame, load_frames
from agent.video_meta import write_video_meta


class NoteRow(TypedDict):
    mid: int
    guid: str
    fields: list[str]
    tags: list[str]


class ModelRow(TypedDict):
    kind: int
    fields: list[str]
    qfmt: str
    afmt: str


def read_package(
    apkg: bytes,
) -> tuple[list[NoteRow], dict[int, ModelRow], dict[str, str], zipfile.ZipFile]:
    archive = zipfile.ZipFile(io.BytesIO(apkg))
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "collection.anki2"
        db.write_bytes(archive.read("collection.anki2"))
        con = sqlite3.connect(db)
        raw_notes = con.execute(
            "select mid, guid, flds, tags from notes order by id"
        ).fetchall()
        models_raw = con.execute("select models from col").fetchone()[0]
        con.close()
    notes: list[NoteRow] = [
        {
            "mid": int(mid),
            "guid": str(guid),
            "fields": str(flds).split("\x1f"),
            "tags": str(tags).split(),
        }
        for mid, guid, flds, tags in raw_notes
    ]
    parsed = cast(dict[str, dict[str, object]], json.loads(str(models_raw)))
    models: dict[int, ModelRow] = {}
    for key, raw in parsed.items():
        fields_raw = cast(list[dict[str, object]], raw["flds"])
        templates_raw = cast(list[dict[str, object]], raw["tmpls"])
        template = templates_raw[0]
        models[int(key)] = {
            "kind": int(cast(int, raw["type"])),
            "fields": [str(field["name"]) for field in fields_raw],
            "qfmt": str(template["qfmt"]),
            "afmt": str(template["afmt"]),
        }
    media_raw = cast(dict[str, str], json.loads(archive.read("media")))
    media = {str(key): str(value) for key, value in media_raw.items()}
    return notes, models, media, archive


def simple_cards(source: str = "abcdefghijk") -> list[Card]:
    rule = ConjugationRule(
        lemma="hablar",
        language="Spanish",
        pattern_name="presente",
        forms=[Form("yo", "hablo"), Form("tú", "hablas")],
    )
    return [
        ClozeCard(sentence="El gato duerme.", word="gato", source=source, time=4.0).build(),
        SentenceMiningCard(
            sentence="El gato duerme.",
            translation="The cat sleeps.",
            word="gato",
            source=source,
            time=5.0,
        ).build(),
        VocabularyCard(
            word="gato",
            definition="cat",
            sentence="El gato duerme.",
            source=source,
            time=6.0,
        ).build(),
        PatternCard(rule, source=source, time=7.0).build(),
        Card(
            kind="listening",
            front="Listen",
            back="El gato duerme.",
            word="gato",
            source=source,
            time=8.0,
        ),
    ]


def test_each_card_kind_maps_to_its_model_and_front_hides_the_answer() -> None:
    apkg = anki.build_language_deck(
        simple_cards(), "Spanish", media_for=lambda _card: (None, None),
    )
    notes, models, media, _ = read_package(apkg)
    assert media == {}
    assert set(models) == {anki.LANGUAGE_CLOZE_MODEL_ID, anki.LANGUAGE_BASIC_MODEL_ID}
    assert models[anki.LANGUAGE_CLOZE_MODEL_ID]["kind"] == 1
    assert models[anki.LANGUAGE_CLOZE_MODEL_ID]["fields"] == anki.LANGUAGE_CLOZE_FIELDS
    assert "{{cloze:Text}}" in models[anki.LANGUAGE_CLOZE_MODEL_ID]["qfmt"]
    assert models[anki.LANGUAGE_BASIC_MODEL_ID]["kind"] == 0
    assert models[anki.LANGUAGE_BASIC_MODEL_ID]["fields"] == anki.LANGUAGE_BASIC_FIELDS
    assert "{{Back}}" not in models[anki.LANGUAGE_BASIC_MODEL_ID]["qfmt"]
    assert "{{Audio}}" not in models[anki.LANGUAGE_BASIC_MODEL_ID]["qfmt"]
    assert "{{Image}}" not in models[anki.LANGUAGE_BASIC_MODEL_ID]["qfmt"]

    assert len(notes) == 5
    cloze, sentence, vocab, pattern, listening = notes
    assert cloze["mid"] == anki.LANGUAGE_CLOZE_MODEL_ID
    assert cloze["fields"][0] == "El {{c1::gato}} duerme."
    assert cloze["fields"][1] == "gato"
    assert cloze["fields"][4] == "https://www.youtube.com/watch?v=abcdefghijk&t=4s"
    assert cloze["fields"][5] == "0:04"
    assert "8kedu" in cloze["tags"] and "abcdefghijk" in cloze["tags"]

    assert sentence["mid"] == anki.LANGUAGE_BASIC_MODEL_ID
    assert sentence["fields"][0] == "El ____ duerme."
    assert "gato" not in sentence["fields"][0]
    assert sentence["fields"][1] == "gato<br>The cat sleeps.<br>El gato duerme."

    assert vocab["mid"] == anki.LANGUAGE_BASIC_MODEL_ID
    assert vocab["fields"][0] == "gato"
    assert vocab["fields"][1] == "cat<br>El gato duerme."

    assert pattern["mid"] == anki.LANGUAGE_BASIC_MODEL_ID
    assert pattern["fields"][0] == "Conjugate hablar (presente)"
    assert pattern["fields"][1] == "yo: hablo<br>tú: hablas"
    assert "Spanish" in pattern["tags"] and "presente" in pattern["tags"]

    assert listening["mid"] == anki.LANGUAGE_BASIC_MODEL_ID
    assert listening["fields"][0] == "Listen"
    assert listening["fields"][1] == "El gato duerme."


def test_deck_packages_audio_and_image_with_stable_guids(tmp_path: Path) -> None:
    audio = tmp_path / "clip.mp3"
    audio.write_bytes(b"ID3fake-mp3")
    image = tmp_path / "frame.jpg"
    image.write_bytes(b"\xff\xd8jpeg")
    cards = [simple_cards()[2], simple_cards()[0]]

    def media_for(card: Card) -> tuple[Path | None, Path | None]:
        return (audio, image) if card.kind == "vocab" else (None, None)

    first = anki.build_language_deck(cards, "Spanish", media_for=media_for)
    second = anki.build_language_deck(cards, "Spanish", media_for=media_for)
    rows, _, media, archive = read_package(first)
    again, _, _, _ = read_package(second)
    assert [row["guid"] for row in rows] == [row["guid"] for row in again]
    assert media == {
        "0": "8kedu_abcdefghijk_0000060_vocab.mp3",
        "1": "8kedu_abcdefghijk_0000060_vocab.jpg",
    }
    assert rows[0]["fields"][2] == f"[sound:{media['0']}]"
    assert rows[0]["fields"][3] == f'<img src="{media["1"]}">'
    assert archive.read("0") == b"ID3fake-mp3"
    assert archive.read("1") == b"\xff\xd8jpeg"
    assert rows[1]["fields"][2] == ""
    assert rows[1]["fields"][3] == ""


def test_missing_media_files_leave_the_note_text_only(tmp_path: Path) -> None:
    missing = tmp_path / "nope.mp3"
    outside = tmp_path / "sub" / ".." / "nope.jpg"
    apkg = anki.build_language_deck(
        simple_cards()[:1],
        "Spanish",
        media_for=lambda _card: (missing, outside),
    )
    rows, _, media, _ = read_package(apkg)
    assert media == {}
    assert rows[0]["fields"][2] == ""
    assert rows[0]["fields"][3] == ""


def test_clip_audio_is_best_effort(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    video = tmp_path / "video.mp4"
    assert language_media.clip_audio(video, 0.0, 1.0) is None
    video.write_bytes(b"not really a video")
    assert language_media.clip_audio(video, 2.0, 2.0) is None

    def no_ffmpeg(*_args: object, **_kwargs: object) -> None:
        raise FileNotFoundError("ffmpeg")

    monkeypatch.setattr(language_media.subprocess, "run", no_ffmpeg)
    assert language_media.clip_audio(video, 1.0, 2.0, dest=tmp_path / "out.mp3") is None

    def fake_ffmpeg(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        Path(cmd[-1]).write_bytes(b"ID3clip")
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(language_media.subprocess, "run", fake_ffmpeg)
    clip = language_media.clip_audio(video, 1.0, 2.5, dest=tmp_path / "clip.mp3")
    assert clip is not None
    assert clip == tmp_path / "clip.mp3"
    assert clip.read_bytes() == b"ID3clip"


def test_nearest_frame_picks_the_closest_and_handles_missing(tmp_path: Path) -> None:
    frames: list[Frame] = [
        {"time": 10.0, "file": "f_000010.jpg"},
        {"time": 30.0, "file": "f_000030.jpg"},
    ]
    (tmp_path / "frames.json").write_text(json.dumps(frames))
    loaded = load_frames(tmp_path)
    assert language_media.nearest_frame(loaded, 27.0) == frames[1]
    assert language_media.nearest_frame(loaded, 0.0) == frames[0]
    assert language_media.nearest_frame([], 5.0) is None
    assert language_media.nearest_frame(None, 5.0) is None


VID = "langvid1234"
CUES = [
    {"start": 1.0, "end": 4.0, "text": "Le chat noir dort sur le tapis."},
    {"start": 5.0, "end": 8.0, "text": "Le chat mange une pomme."},
]
FRAMES = [
    {"time": 1.0, "file": "f_000001.jpg"},
    {"time": 5.0, "file": "f_000005.jpg"},
]


def _fake_clip(
    _video: Path, _start: float, _end: float, *, dest: Path | None = None,
) -> Path | None:
    if dest is None:
        return None
    dest.write_bytes(b"ID3fake-mp3")
    return dest


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> TestClient:
    root = tmp_path / "data"
    video_dir = root / VID
    (video_dir / "frames").mkdir(parents=True)
    (video_dir / "transcript.json").write_text(json.dumps(CUES))
    (video_dir / "frames.json").write_text(json.dumps(FRAMES))
    write_video_meta(video_dir, {"title": "Learn French: past tense conjugation", "language": "fr"})
    (video_dir / "video.mp4").write_bytes(b"fake video")
    Image.new("RGB", (64, 36), "white").save(video_dir / "frames" / "f_000001.jpg")
    monkeypatch.setattr(serve, "DATA", root)
    monkeypatch.setattr(serve, "_frames_cache", {})
    monkeypatch.setattr(
        serve, "resolve_frame",
        lambda path, _vid: (path, "local" if path.exists() else "off", 0),
    )
    monkeypatch.setattr(serve, "clip_audio", _fake_clip)

    def no_decision_client() -> None:
        raise AssertionError("request path must not construct the decision client")

    monkeypatch.setattr(decisions, "default_client", no_decision_client)
    return TestClient(serve.app)


def test_detect_subject_heuristic_only_never_touches_default_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from agent.subjects.language.detect import detect_subject
    from agent.video_meta import VideoMeta

    def no_decision_client() -> None:
        raise AssertionError("heuristic_only must not construct the decision client")

    monkeypatch.setattr(decisions, "default_client", no_decision_client)
    result = detect_subject(
        VideoMeta(title="Learn French: past tense conjugation"), heuristic_only=True,
    )
    assert result.subject == "language_lesson"
    assert result.target_language == "fr"
    assert result.detection is not None
    assert result.detection.model_dump()["source"] == "heuristic"


def test_language_endpoint_returns_an_apkg_with_cards_and_media(client: TestClient) -> None:
    r = client.get(f"/api/anki/deck?video={VID}")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/apkg")
    assert f'filename="8kedu-{VID}-language.apkg"' in r.headers["content-disposition"]
    notes, models, media, archive = read_package(r.content)
    assert notes
    assert anki.LANGUAGE_BASIC_MODEL_ID in models
    assert anki.LANGUAGE_CLOZE_MODEL_ID in models
    assert any(value.endswith(".mp3") for value in media.values())
    assert any(value.endswith(".jpg") for value in media.values())
    assert any("[sound:" in note["fields"][2] for note in notes)
    assert any("<img src=" in note["fields"][3] for note in notes)
    assert any(
        note["fields"][4].startswith(f"https://www.youtube.com/watch?v={VID}&t=")
        for note in notes
    )
    assert archive.read("collection.anki2")


def test_language_endpoint_exports_text_only_without_video_or_transcript(
    client: TestClient, tmp_path: Path,
) -> None:
    video_dir = tmp_path / "data" / VID
    (video_dir / "video.mp4").unlink()
    r = client.get(f"/api/anki/deck?video={VID}")
    assert r.status_code == 200
    notes, _, media, _ = read_package(r.content)
    assert notes
    assert not any(value.endswith(".mp3") for value in media.values())
    assert all(note["fields"][2] == "" for note in notes)

    (video_dir / "transcript.json").write_text("[]")
    r = client.get(f"/api/anki/deck?video={VID}")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/apkg")
    empty_notes, _, _, _ = read_package(r.content)
    assert empty_notes == []


def test_language_endpoint_rejects_bad_and_non_language_videos(
    client: TestClient, tmp_path: Path,
) -> None:
    assert client.get("/api/anki/deck?video=../../etc").status_code == 400
    write_video_meta(tmp_path / "data" / VID, {"title": "Softmax lecture", "language": "en"})
    assert client.get(f"/api/anki/deck?video={VID}").status_code == 404
