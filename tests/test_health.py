"""GET /health and GET /agent/health: cheap liveness for the uptime workflow."""
from fastapi.testclient import TestClient

import serve
from agent import api, health


def test_serve_health_omits_missing_sha(monkeypatch, tmp_path):
    monkeypatch.setattr(health, "ROOT", tmp_path)
    for path in ("/health", "/api/health"):
        body = TestClient(serve.app).get(path).json()
        assert body["ok"] is True
        assert body["uptime"] >= 0
        assert "sha" not in body


def test_agent_health_reports_deployed_sha(monkeypatch, tmp_path):
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / ".deployed-sha").write_text("abc123\n")
    monkeypatch.setattr(health, "ROOT", tmp_path)
    body = TestClient(api.app).get("/agent/health").json()
    assert body["ok"] is True
    assert body["sha"] == "abc123"
    assert body["uptime"] >= 0
