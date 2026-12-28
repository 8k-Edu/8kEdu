"""Any handler test that reaches a widget-saving path would otherwise write into the repo's
own data/ dir, so every test gets a throwaway store root unless it patches one itself."""
import pytest

from agent import flags, widget_store


@pytest.fixture(autouse=True)
def isolated_widget_store(monkeypatch, tmp_path):
    monkeypatch.setattr(widget_store, "DATA", tmp_path / "data")
    monkeypatch.setattr(flags, "DATA", tmp_path / "data")


@pytest.fixture(autouse=True)
def no_catalog_transcripts(monkeypatch):
    """serve.py asks the catalog database before the grabber; tests must not reach one."""
    from catalog import api as catalog_api
    monkeypatch.setattr(catalog_api, "transcript", lambda vid: None)


@pytest.fixture(autouse=True)
def fresh_catalog_cache():
    from catalog import api as catalog_api
    catalog_api.clear_cache()
    yield
    catalog_api.clear_cache()


@pytest.fixture(autouse=True)
def fresh_byok_limiters(monkeypatch):
    """Rate-limit state must not leak between tests, the same way held keys do not."""
    import serve
    monkeypatch.setattr(
        serve, "_byok_key_limiter",
        serve._WindowLimiter(serve.BYOK_KEY_LIMIT, serve.BYOK_KEY_WINDOW))
    monkeypatch.setattr(
        serve, "_byok_analysis_limiter",
        serve._WindowLimiter(serve.BYOK_ANALYSIS_LIMIT, serve.BYOK_ANALYSIS_WINDOW))


@pytest.fixture(autouse=True)
def isolated_byok_file(monkeypatch, tmp_path):
    """Held keys may be persisted encrypted; never write into the repo's data/ dir."""
    import serve
    monkeypatch.setattr(serve, "_BYOK_FILE", tmp_path / "data" / ".provider_keys.json")


@pytest.fixture(autouse=True)
def isolated_prefs_file(monkeypatch, tmp_path):
    """Inference prefs persist server-side; never write into the repo's data/ dir."""
    import serve
    monkeypatch.setattr(serve, "_PREFS_FILE", tmp_path / "data" / ".prefs.json")
    monkeypatch.setattr(serve, "_prefs", {})
