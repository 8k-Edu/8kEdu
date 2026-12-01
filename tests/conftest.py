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
