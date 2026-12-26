"""A failed agent endpoint tells the client what broke, never how.

Exception text carries DSNs, SQL and provider payloads; clients get a fixed message
and the redacted detail stays on the server.
"""
import json

import psycopg2
import pytest
from fastapi.testclient import TestClient

from agent import api, loop

DETAIL = 'psycopg2.errors.UndefinedTable: relation "private_runs" does not exist'
OPERATOR = {"uid": "u1", "handle": "ops", "email": "ops@example.com", "is_anonymous": False}


def _boom(*_args, **_kwargs):
    raise psycopg2.OperationalError(DETAIL)


CASES = [
    pytest.param("get", "/agent/state", None, "db.ensure_learner",
                 "dashboard state unavailable", {}, False, id="state"),
    pytest.param("get", "/agent/library", None, "db.library_videos",
                 "library unavailable", {"videos": []}, False, id="library"),
    pytest.param("get", "/agent/perf?scope=mine", None, "db.recent_widget_events",
                 "performance data unavailable", {"events": [], "aggregates": {}}, False, id="perf"),
    pytest.param("get", "/agent/graph?topic=ai_stem", None, "kg.graph_snapshot",
                 "knowledge graph unavailable",
                 {"nodes": [], "edges": [], "summary": {}}, False, id="graph"),
    pytest.param("get", "/agent/recursion?topic=ai_stem", None, "kg.recursion_runs",
                 "recursion runs unavailable", {"runs": []}, False, id="recursion"),
    pytest.param("get", "/agent/usage", None, "db.usage_rows",
                 "usage data unavailable", {}, True, id="usage"),
    pytest.param("post", "/agent/kg/build", {"topic": "ai_stem"}, "kg.build_graph",
                 "graph build failed", {}, True, id="kg-build"),
    pytest.param("post", "/agent/recursion/replay", {"topic": "ai_stem"}, "kg.replay_benchmark",
                 "replay failed", {}, True, id="recursion-replay"),
    pytest.param("post", "/agent/learn/propose", {"subject": "transformers"}, "db.ensure_learner",
                 "could not propose a course", {}, False, id="learn-propose"),
    pytest.param("post", "/agent/learn/choose", {"goal_id": 1, "path_id": 2}, "db.choose_path",
                 "could not choose a path", {}, False, id="learn-choose"),
    pytest.param("post", "/pub/artifact", {"video_id": "vid", "spec": {}}, "db.publish_artifact",
                 "could not publish", {}, False, id="pub-publish"),
    pytest.param("get", "/pub/feed", None, "db.feed",
                 "feed unavailable", {"items": []}, False, id="pub-feed"),
    pytest.param("post", "/pub/vote", {"artifact_id": 1}, "db.vote",
                 "could not record vote", {}, False, id="pub-vote"),
    pytest.param("post", "/pub/fork", {"artifact_id": 1}, "db.fork_artifact",
                 "could not fork", {}, False, id="pub-fork"),
]


@pytest.mark.parametrize("method,path,body,target,message,shape,operator", CASES)
def test_a_failed_endpoint_returns_a_fixed_message_and_keeps_the_detail(
        monkeypatch, capsys, method, path, body, target, message, shape, operator):
    monkeypatch.setenv("KEDU_TEAM", "ops@example.com")
    monkeypatch.setattr(api.identity, "verify", lambda authorization, timeout=10: OPERATOR)
    module, attr = target.split(".")
    monkeypatch.setattr(getattr(api, module), attr, _boom)

    client = TestClient(api.app)
    headers = {"Authorization": "Bearer good"} if operator else {}
    request = getattr(client, method)
    response = (request(path, headers=headers) if body is None
                else request(path, json=body, headers=headers))

    payload = response.json()
    assert payload["ok"] is False
    assert payload["error"] == message
    assert {k: payload[k] for k in shape} == shape
    assert DETAIL not in json.dumps(payload)

    logged = capsys.readouterr().err
    assert path.split("?")[0] in logged
    assert "private_runs" in logged


def _operator_tick(monkeypatch):
    monkeypatch.setenv("KEDU_TEAM", "ops@example.com")
    monkeypatch.setattr(api.identity, "verify", lambda authorization, timeout=10: OPERATOR)
    monkeypatch.setattr(api.db, "ensure_learner", lambda handle: "u1")
    monkeypatch.setattr(api.db, "active_goal", lambda user_id: {"id": 1, "goal_text": "goal"})


def test_a_failed_tick_returns_a_fixed_message(monkeypatch, capsys):
    _operator_tick(monkeypatch)
    monkeypatch.setattr(loop, "tick", _boom)

    payload = TestClient(api.app).post(
        "/agent/tick", headers={"Authorization": "Bearer good"}).json()

    assert payload == {"ok": False, "error": "heartbeat failed"}
    assert "private_runs" in capsys.readouterr().err


def test_a_brain_failure_keeps_the_detail_out_of_the_decision(monkeypatch, capsys):
    monkeypatch.setattr(loop.db, "curriculum", lambda goal_id: [{"state": "planned"}])
    monkeypatch.setattr(loop.db, "monitored_channels", lambda user_id: [])
    monkeypatch.setattr(loop.db, "next_unprocessed", lambda goal_id: None)
    monkeypatch.setattr(loop.db, "log_run", lambda *args: {"woke_at": "2026-01-01T00:00:00"})
    monkeypatch.setattr(loop.brain, "decide", _boom)

    decision = loop.tick("u1", {"id": 1, "goal_text": "goal"})

    assert decision["action"] == "PROCESS_VIDEO"
    assert decision["fallback_reason"] == "model unavailable — heuristic decision"
    assert DETAIL not in json.dumps(decision)
    assert "private_runs" in capsys.readouterr().out


def test_a_broken_sandbox_lookup_does_not_echo_the_exception(monkeypatch, capsys):
    monkeypatch.setitem(api._containment_cache, "data", None)
    monkeypatch.setattr(api.subprocess, "run", _boom)

    payload = TestClient(api.app).get("/agent/containment").json()

    assert payload["active"] is False
    assert payload["error"] == "containment status unavailable"
    assert DETAIL not in json.dumps(payload)
    assert "private_runs" in capsys.readouterr().err
