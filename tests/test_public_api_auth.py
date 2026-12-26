"""Authorization decisions on the public API: who a publish/fork/vote/operator action
belongs to, and which dashboard reads stay anonymous."""
from fastapi import FastAPI
from fastapi.testclient import TestClient

from agent import api, loop
from catalog import api as catalog_api

SIGNED_IN = {"uid": "u1", "handle": "auth-u1", "email": "ops@example.com",
             "is_anonymous": False}


def _session(monkeypatch, identity=SIGNED_IN):
    monkeypatch.setattr(api.identity, "verify",
                        lambda authorization, timeout=10:
                        identity if authorization == "Bearer good" else None)


def _client():
    return TestClient(api.app)


def test_publish_uses_the_verified_owner_not_the_body(monkeypatch):
    _session(monkeypatch)
    seen = {}

    def publish(owner, *args):
        seen["owner"] = owner
        return 7

    monkeypatch.setattr(api.db, "publish_artifact", publish)
    body = {"video_id": "vid", "spec": {}, "owner": "somebody-else"}
    response = _client().post("/pub/artifact", json=body,
                              headers={"Authorization": "Bearer good"})
    assert response.status_code == 200
    assert response.json() == {"ok": True, "id": 7}
    assert seen["owner"] == "auth-u1"


def test_publish_without_a_session_uses_the_servers_anonymous_owner(monkeypatch):
    seen = {}

    def publish(owner, *args):
        seen["owner"] = owner
        return 8

    monkeypatch.setattr(api.db, "publish_artifact", publish)
    response = _client().post("/pub/artifact",
                              json={"video_id": "vid", "spec": {}, "owner": "auth-u1"})
    assert response.status_code == 200
    assert seen["owner"] == "anon"


def test_publish_rejects_an_unverified_token(monkeypatch):
    _session(monkeypatch)
    monkeypatch.setattr(api.db, "publish_artifact",
                        lambda *args: (_ for _ in ()).throw(AssertionError("reached db")))
    response = _client().post("/pub/artifact", json={"video_id": "vid", "spec": {}},
                              headers={"Authorization": "Bearer forged"})
    assert response.status_code == 401


def test_fork_uses_the_verified_owner(monkeypatch):
    _session(monkeypatch)
    seen = {}

    def fork(artifact_id, owner):
        seen["owner"] = owner
        return 9

    monkeypatch.setattr(api.db, "fork_artifact", fork)
    response = _client().post("/pub/fork", json={"artifact_id": 1, "owner": "somebody-else"},
                              headers={"Authorization": "Bearer good"})
    assert response.json() == {"ok": True, "id": 9}
    assert seen["owner"] == "auth-u1"


def test_vote_binds_to_the_verified_uid(monkeypatch):
    _session(monkeypatch)
    seen = {}

    def vote(artifact_id, voter):
        seen["voter"] = voter
        return 3

    monkeypatch.setattr(api.db, "vote", vote)
    response = _client().post("/pub/vote", json={"artifact_id": 1, "voter": "somebody-else"},
                              headers={"Authorization": "Bearer good"})
    assert response.json() == {"ok": True, "votes": 3}
    assert seen["voter"] == "u1"


def test_anonymous_votes_are_namespaced_by_the_server(monkeypatch):
    seen = {}

    def vote(artifact_id, voter):
        seen["voter"] = voter
        return 1

    monkeypatch.setattr(api.db, "vote", vote)
    response = _client().post("/pub/vote", json={"artifact_id": 1, "voter": "auth-u1"})
    assert response.status_code == 200
    assert seen["voter"] == "anon:auth-u1"


def test_vote_rejects_an_unverified_token(monkeypatch):
    _session(monkeypatch)
    response = _client().post("/pub/vote", json={"artifact_id": 1},
                              headers={"Authorization": "Bearer forged"})
    assert response.status_code == 401


def test_tick_requires_a_signed_in_operator(monkeypatch):
    monkeypatch.setenv("KEDU_TEAM", "")
    monkeypatch.setenv("KEDU_ADMINS", "")
    response = _client().post("/agent/tick")
    assert response.status_code == 401

    _session(monkeypatch)
    response = _client().post("/agent/tick", headers={"Authorization": "Bearer good"})
    assert response.status_code == 403


def test_an_operator_can_fire_the_tick(monkeypatch):
    monkeypatch.setenv("KEDU_TEAM", "ops@example.com")
    _session(monkeypatch)
    monkeypatch.setattr(api.db, "ensure_learner", lambda handle: "u1")
    monkeypatch.setattr(api.db, "active_goal",
                        lambda user_id: {"id": 1, "goal_text": "goal"})
    monkeypatch.setattr(loop, "tick", lambda user_id, goal: {"action": "IDLE"})

    response = _client().post("/agent/tick", headers={"Authorization": "Bearer good"})
    assert response.status_code == 200
    assert response.json()["decision"] == {"action": "IDLE"}


def test_graph_mutations_require_an_operator(monkeypatch):
    for path, body in (("/agent/kg/build", {"topic": "ai_stem", "video_ids": ["vid"]}),
                       ("/agent/recursion/replay", {"topic": "ai_stem"})):
        response = _client().post(path, json=body)
        assert response.status_code == 401


def test_perf_hides_the_global_view_from_anonymous_callers(monkeypatch):
    monkeypatch.setattr(api.db, "recent_widget_events",
                        lambda handle, limit: [])
    response = _client().get("/agent/perf?scope=all")
    assert response.status_code == 401
    response = _client().get("/agent/perf?scope=anything-else")
    assert response.status_code == 401

    response = _client().get("/agent/perf?scope=mine")
    assert response.status_code == 200
    assert response.json()["ok"] is True


def test_dashboard_reads_stay_anonymous(monkeypatch):
    monkeypatch.setattr(api.db, "ensure_learner", lambda handle: "demo-id")
    monkeypatch.setattr(api.db, "dashboard_state", lambda user_id: {"runs": []})
    monkeypatch.setattr(api.db, "library_videos", lambda: [])

    state = _client().get("/agent/state")
    assert state.status_code == 200
    assert state.json()["ok"] is True

    library = _client().get("/agent/library")
    assert library.status_code == 200
    assert library.json() == {"ok": True, "videos": []}


def test_catalog_reserves_the_auth_namespace_for_verified_sessions(monkeypatch):
    monkeypatch.setattr(catalog_api.identity, "verify", lambda *args, **kwargs: None)
    assert catalog_api._me("b12345678", None) == "b12345678"
    assert catalog_api._me("auth-forged", None) == ""


def test_catalog_follow_uses_the_verified_follower(monkeypatch):
    monkeypatch.setattr(catalog_api.identity, "verify",
                        lambda *args, **kwargs: SIGNED_IN)
    calls = []

    def query(sql, params=None, one=False, write=False):
        calls.append(params)
        return {"n": 1} if "count(*)" in sql else []

    monkeypatch.setattr(catalog_api, "_query", query)
    app = FastAPI()
    app.include_router(catalog_api.router)
    response = TestClient(app).post(
        "/api/catalog/follow",
        json={"feed_id": "area:math", "follower": "somebody-else", "on": True},
        headers={"Authorization": "Bearer good"},
    )
    assert response.status_code == 200
    assert calls[0]["m"] == "auth-u1"


def test_catalog_follow_rejects_an_unverified_token(monkeypatch):
    monkeypatch.setattr(catalog_api.identity, "verify", lambda *args, **kwargs: None)
    app = FastAPI()
    app.include_router(catalog_api.router)
    response = TestClient(app).post(
        "/api/catalog/follow",
        json={"feed_id": "area:math", "follower": "b12345678", "on": True},
        headers={"Authorization": "Bearer forged"},
    )
    assert response.status_code == 401
