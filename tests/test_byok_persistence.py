import json
import stat
from pathlib import Path

import pytest

import serve


TEST_SECRET = "x" * 40


def _configure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, secret: str | None = TEST_SECRET) -> Path:
    path = tmp_path / "data" / ".provider_keys.json"
    monkeypatch.setattr(serve, "_BYOK_FILE", path)
    monkeypatch.delenv("SUPABASE_SECRET_KEY", raising=False)
    if secret is None:
        monkeypatch.delenv("KEDU_BYOK_SECRET", raising=False)
    else:
        monkeypatch.setenv("KEDU_BYOK_SECRET", secret)
    serve._byok_keys.clear()
    serve._byok_models.clear()
    return path


def test_saved_key_survives_restart_encrypted_and_private(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    path = _configure(tmp_path, monkeypatch)
    secret = "sk-live-persist-me"

    serve._store_key("auth-guest", "openai", secret)

    raw = path.read_text()
    assert secret not in raw
    assert json.loads(raw)["auth-guest"]["openai"] != secret
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    serve._byok_keys.clear()

    serve._load_byok_keys()

    assert serve._keys_for("auth-guest") == {"openai": secret}


def test_clearing_a_key_removes_it_from_disk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    path = _configure(tmp_path, monkeypatch)
    serve._store_key("auth-guest", "openai", "sk-live-clear-me")
    serve._store_key("auth-guest", "gemini", "AIzaTestKey")

    serve._store_key("auth-guest", "openai", "")

    assert serve._keys_for("auth-guest") == {"gemini": "AIzaTestKey"}
    assert "openai" not in json.loads(path.read_text())["auth-guest"]

    serve._store_key("auth-guest", "gemini", "")
    assert "auth-guest" not in json.loads(path.read_text())


def test_handles_are_isolated_on_disk_and_after_load(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _configure(tmp_path, monkeypatch)
    serve._store_key("auth-a", "openai", "sk-live-a")
    serve._store_key("auth-b", "openai", "sk-live-b")
    serve._store_key("auth-b", "gemini", "AIzaB")
    serve._byok_keys.clear()

    serve._load_byok_keys()

    assert serve._keys_for("auth-a") == {"openai": "sk-live-a"}
    assert serve._keys_for("auth-b") == {"openai": "sk-live-b", "gemini": "AIzaB"}
    assert serve._keys_for("auth-c") == {}


def test_no_secret_stays_memory_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    path = _configure(tmp_path, monkeypatch, secret=None)

    serve._store_key("auth-guest", "openai", "sk-live-memory-only")

    assert serve._keys_for("auth-guest") == {"openai": "sk-live-memory-only"}
    assert not path.exists()
    serve._load_byok_keys()
    assert serve._keys_for("auth-guest") == {"openai": "sk-live-memory-only"}


def test_supabase_secret_alone_does_not_enable_persistence(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    path = _configure(tmp_path, monkeypatch, secret=None)
    monkeypatch.setenv("SUPABASE_SECRET_KEY", "supabase-test-" + "x" * 24)

    serve._store_key("auth-guest", "openai", "sk-live-no-fallback")

    assert serve._keys_for("auth-guest") == {"openai": "sk-live-no-fallback"}
    assert not path.exists()


def test_short_secret_does_not_persist(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    path = _configure(tmp_path, monkeypatch, secret="too-short-secret")

    serve._store_key("auth-guest", "openai", "sk-live-short-secret")

    assert serve._keys_for("auth-guest") == {"openai": "sk-live-short-secret"}
    assert not path.exists()


def test_corrupt_file_and_wrong_secret_do_not_crash_startup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    path = _configure(tmp_path, monkeypatch)
    path.parent.mkdir(parents=True, exist_ok=True)
    for content in ("not json", "[]", '{"auth-guest": {"openai": "not-a-token"}}'):
        path.write_text(content)
        serve._load_byok_keys()
        assert serve._keys_for("auth-guest") == {}

    serve._byok_keys.clear()
    serve._store_key("auth-guest", "openai", "sk-live-secret-one")
    serve._byok_keys.clear()
    monkeypatch.setenv("KEDU_BYOK_SECRET", "different-" + "x" * 32)

    serve._load_byok_keys()

    assert serve._keys_for("auth-guest") == {}
