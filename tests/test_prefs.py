import json
import stat

import pytest

import serve


def _identity(monkeypatch, tokens: dict[str, str]) -> None:
    def handle(authorization: str | None) -> str:
        if isinstance(authorization, str) and authorization in tokens:
            return tokens[authorization]
        raise serve.CloudUnavailable("not signed in")

    monkeypatch.setattr(serve, "_authenticated_handle", handle)


def _prefs(*, source: str, engine: str, model: str) -> serve.PrefsReq:
    return serve.PrefsReq(source=source, engine=engine, model=model)


def test_saved_prefs_survive_clearing_memory_and_reloading():
    out = serve.set_prefs(
        _prefs(source="kedu", engine="lmstudio", model="local-model"),
        None, "chrome-extension://abc")
    assert out["ok"] is True

    serve._prefs.clear()
    serve._load_prefs()

    assert serve.get_prefs(None, "chrome-extension://abc") == {
        "source": "kedu", "engine": "lmstudio", "model": "local-model",
    }


def test_prefs_file_has_expected_fields_and_private_mode():
    serve.set_prefs(
        _prefs(source="cloud", engine="lmstudio", model="local-model"),
        None, "http://localhost:5174")

    raw = json.loads(serve._PREFS_FILE.read_text())
    assert raw == {
        serve.LOCAL_HANDLE: {
            "source": "cloud", "engine": "lmstudio", "model": "local-model",
        },
    }
    assert stat.S_IMODE(serve._PREFS_FILE.stat().st_mode) == 0o600
    assert not serve._PREFS_FILE.with_name(serve._PREFS_FILE.name + ".tmp").exists()


def test_prefs_are_isolated_per_handle(monkeypatch):
    _identity(monkeypatch, {"Bearer one": "auth-one", "Bearer two": "auth-two"})

    serve.set_prefs(_prefs(source="local", engine="lmstudio", model="a"), "Bearer one", None)
    serve.set_prefs(_prefs(source="kedu", engine="lmstudio", model="b"), "Bearer two", None)

    assert serve.get_prefs("Bearer one", None) == {
        "source": "local", "engine": "lmstudio", "model": "a",
    }
    assert serve.get_prefs("Bearer two", None) == {
        "source": "kedu", "engine": "lmstudio", "model": "b",
    }

    serve._prefs.clear()
    serve._load_prefs()

    assert serve.get_prefs("Bearer one", None)["model"] == "a"
    assert serve.get_prefs("Bearer two", None)["model"] == "b"
    assert serve.get_prefs(None, "chrome-extension://abc") == {
        "source": "", "engine": "", "model": "",
    }


@pytest.mark.parametrize("content", ["{not json", "[]", '"just a string"', "null"])
def test_corrupt_prefs_file_is_ignored(content):
    serve._PREFS_FILE.parent.mkdir(parents=True, exist_ok=True)
    serve._PREFS_FILE.write_text(content)
    serve._prefs.clear()

    serve._load_prefs()

    assert serve.get_prefs(None, "chrome-extension://abc") == {
        "source": "", "engine": "", "model": "",
    }


def test_invalid_engine_is_refused_and_does_not_persist():
    first = serve.set_prefs(
        _prefs(source="local", engine="lmstudio", model="local-model"),
        None, "chrome-extension://abc")
    assert first["ok"] is True
    before = serve._PREFS_FILE.read_text()

    refused = serve.set_prefs(
        _prefs(source="local", engine="not-a-real-engine", model="bad"),
        None, "chrome-extension://abc")

    assert refused["ok"] is False
    assert serve._PREFS_FILE.read_text() == before
    assert serve.get_prefs(None, "chrome-extension://abc")["engine"] == "lmstudio"


def test_write_failure_keeps_memory_state_and_succeeds(monkeypatch):
    def broken_replace(src: str, dst: str) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(serve.os, "replace", broken_replace)

    out = serve.set_prefs(
        _prefs(source="kedu", engine="lmstudio", model="local-model"),
        None, "chrome-extension://abc")

    assert out["ok"] is True
    assert serve.get_prefs(None, "chrome-extension://abc") == {
        "source": "kedu", "engine": "lmstudio", "model": "local-model",
    }
