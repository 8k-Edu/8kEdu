from datetime import datetime, timezone

from fastapi import FastAPI
from fastapi.testclient import TestClient

from catalog import api as catalog_api


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(catalog_api.router)
    return TestClient(app)


def test_video_loads_card_and_nested_fields_in_one_query(monkeypatch):
    calls: list[str] = []

    def query(sql, params=None, one=False, write=False):
        calls.append(sql)
        assert one is True
        return {
            "vid": "fNk_zzaMoSs",
            "title": "Vectors",
            "published": datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc),
            "mentions": [{"author": "a", "stance": "rec", "body": "b"}],
            "related": [{"vid": "NEWSNEWSNEW", "shared": 2}],
            "job": {"state": "done", "attempts": 1},
        }

    monkeypatch.setattr(catalog_api, "_query", query)
    response = _client().get("/api/catalog/video?vid=fNk_zzaMoSs")
    assert response.status_code == 200
    assert len(calls) == 1
    sql = calls[0]
    assert "json_agg" in sql and "row_to_json" in sql
    assert "catalog_related" in sql and "hn_mention" in sql
    assert "catalog_video_category" not in sql and "ch.blurb" not in sql
    body = response.json()
    assert body["title"] == "Vectors"
    assert body["published"].startswith("2026-01-02T03:04:05")
    assert "categories" not in body and "channel" not in body
    assert body["mentions"] == [{"author": "a", "stance": "rec", "body": "b"}]
    assert body["related"] == [{"vid": "NEWSNEWSNEW", "shared": 2}]
    assert body["job"] == {"state": "done", "attempts": 1}


def test_repeat_catalog_request_hits_cache_without_queries(monkeypatch):
    calls: list[str] = []

    def query(sql, params=None, one=False, write=False):
        calls.append(sql)
        return {"vid": "fNk_zzaMoSs", "title": "Vectors"} if one else []

    monkeypatch.setattr(catalog_api, "_query", query)
    client = _client()
    first = client.get("/api/catalog/video?vid=fNk_zzaMoSs")
    assert first.status_code == 200
    assert len(calls) == 1
    second = client.get("/api/catalog/video?vid=fNk_zzaMoSs")
    assert second.status_code == 200
    assert second.json() == first.json()
    assert second.headers["etag"] == first.headers["etag"]
    assert len(calls) == 1


def test_catalog_get_sets_etag_and_honours_if_none_match(monkeypatch):
    calls: list[str] = []

    def query(sql, params=None, one=False, write=False):
        calls.append(sql)
        return [{"id": "ch1", "name": "Applied Science"}]

    monkeypatch.setattr(catalog_api, "_query", query)
    client = _client()
    first = client.get("/api/catalog/channels")
    assert first.status_code == 200
    etag = first.headers["etag"]
    assert etag.startswith('"') and etag.endswith('"')
    cache_control = first.headers["cache-control"]
    assert cache_control.startswith("public,")
    assert "max-age=600" in cache_control
    assert "stale-while-revalidate=" in cache_control

    not_modified = client.get("/api/catalog/channels", headers={"If-None-Match": etag})
    assert not_modified.status_code == 304
    assert not_modified.content == b""
    assert not_modified.headers["etag"] == etag
    assert not_modified.headers["cache-control"] == cache_control
    assert len(calls) == 1

    changed = client.get("/api/catalog/channels", headers={"If-None-Match": '"other"'})
    assert changed.status_code == 200
    assert changed.json() == [{"id": "ch1", "name": "Applied Science"}]


def test_anonymous_feed_queries_share_cards_result_across_follower_ids(monkeypatch):
    calls: list[str] = []

    def query(sql, params=None, one=False, write=False):
        calls.append(sql)
        if "from catalog_follow where follower" in sql:
            return [{"feeds": [], "owns_custom": False}]
        return [{"vid": "fNk_zzaMoSs", "title": "Vectors"}]

    monkeypatch.setattr(catalog_api, "_query", query)
    client = _client()
    first = client.get("/api/catalog/feed?follower=aaaaaaaa")
    assert first.status_code == 200
    assert first.headers["cache-control"].startswith("private,")
    assert first.json() == [{"vid": "fNk_zzaMoSs", "title": "Vectors"}]
    assert len([s for s in calls if "from catalog_video v" in s]) == 1

    before = len(calls)
    again = client.get("/api/catalog/feed?follower=aaaaaaaa")
    assert again.status_code == 200
    assert len(calls) == before

    other = client.get("/api/catalog/feed?follower=bbbbbbbb")
    assert other.status_code == 200
    assert other.json() == first.json()
    new_sql = calls[before:]
    assert len(new_sql) == 1
    assert "from catalog_follow where follower" in new_sql[0]


def test_personalized_feed_responses_revalidate_in_browser(monkeypatch):
    calls: list[str] = []

    def query(sql, params=None, one=False, write=False):
        calls.append(sql)
        return [{"id": "area:math", "kind": "area", "name": "Math",
                 "owner": "HackerTube", "description": "", "videos": 1,
                 "followers": 0, "following": False}]

    monkeypatch.setattr(catalog_api, "_query", query)
    client = _client()
    first = client.get("/api/catalog/feeds?follower=zfeedcache1")
    assert first.status_code == 200
    assert first.headers["cache-control"].startswith("private,")
    assert "no-cache" in first.headers["cache-control"]
    assert "max-age" not in first.headers["cache-control"]

    revalidated = client.get(
        "/api/catalog/feeds?follower=zfeedcache1",
        headers={"If-None-Match": first.headers["etag"]},
    )
    assert revalidated.status_code == 304
    assert revalidated.headers["cache-control"] == first.headers["cache-control"]
    assert len(calls) == 1


def test_empty_mine_feeds_skips_the_expensive_feed_list_query(monkeypatch):
    calls: list[str] = []

    def query(sql, params=None, one=False, write=False):
        calls.append(sql)
        if "from catalog_follow where follower" in sql:
            return [{"feeds": [], "owns_custom": False}]
        raise AssertionError("should not query the full feed catalog")

    monkeypatch.setattr(catalog_api, "_query", query)
    client = _client()
    first = client.get("/api/catalog/feeds?follower=aaaaaaaa&mine=true")
    assert first.status_code == 200
    assert first.json() == []
    second = client.get("/api/catalog/feeds?follower=bbbbbbbb&mine=true")
    assert second.status_code == 200
    assert second.json() == []
    assert len(calls) == 2


def test_catalog_writes_clear_cached_catalog_responses(monkeypatch):
    calls: list[str] = []

    def query(sql, params=None, one=False, write=False):
        calls.append(sql)
        if "count(*)" in sql:
            return {"n": 1}
        if "from catalog_channel" in sql:
            return [{"id": "c1"}]
        if "returning id" in sql:
            return {"id": 9}
        return []

    monkeypatch.setattr(catalog_api, "_query", query)
    client = _client()

    def channel_queries():
        return len([s for s in calls if "from catalog_channel" in s])

    assert client.get("/api/catalog/channels").status_code == 200
    assert client.get("/api/catalog/channels").status_code == 200
    assert channel_queries() == 1

    assert client.post("/api/catalog/follow", json={
        "feed_id": "area:math", "follower": "b12345678"}).status_code == 200
    assert client.get("/api/catalog/channels").status_code == 200
    assert channel_queries() == 2

    assert client.post("/api/catalog/feeds", json={
        "name": "Math", "keywords": "linear algebra", "follower": "b12345678"}).status_code == 200
    assert client.get("/api/catalog/channels").status_code == 200
    assert channel_queries() == 3


def test_catalog_errors_are_not_cached(monkeypatch):
    calls: list[str] = []

    def query(sql, params=None, one=False, write=False):
        calls.append(sql)
        return None

    monkeypatch.setattr(catalog_api, "_query", query)
    client = _client()
    missing = client.get("/api/catalog/video?vid=fNk_zzaMoSs")
    assert missing.status_code == 404
    assert missing.headers.get("etag") is None
    assert client.get("/api/catalog/video?vid=fNk_zzaMoSs").status_code == 404
    assert len(calls) == 2
    assert client.get("/api/catalog/video?vid=bad").status_code == 400
    assert len(calls) == 2


def test_large_catalog_json_is_gzipped(monkeypatch):
    from serve import app as serve_app

    rows = [{"id": f"ch{i}", "name": "x" * 20} for i in range(50)]
    monkeypatch.setattr(catalog_api, "_query", lambda *a, **k: rows)
    response = TestClient(serve_app).get(
        "/api/catalog/channels", headers={"Accept-Encoding": "gzip"})
    assert response.status_code == 200
    assert response.headers.get("content-encoding") == "gzip"
    assert response.json() == rows


def test_video_returns_offline_payload_when_catalog_db_is_not_configured(monkeypatch):
    from catalog import store

    def query(*_args, **_kwargs):
        raise store.NotConfigured("KEDU_CATALOG_DB_URL is not set")

    monkeypatch.setattr(catalog_api, "_query", query)
    response = _client().get("/api/catalog/video?vid=fNk_zzaMoSs")

    assert response.status_code == 200
    assert response.json() == {"error": "catalog offline", "vid": "fNk_zzaMoSs"}


def test_explore_feed_rankings_bias_toward_newer_uploads(monkeypatch):
    calls: list[str] = []

    def query(sql, params=None, one=False, write=False):
        calls.append(sql)
        if "from catalog_follow where follower" in sql:
            return [{"feeds": [], "owns_custom": False}]
        return []

    monkeypatch.setattr(catalog_api, "_query", query)
    client = _client()

    assert client.get("/api/catalog/feed?tab=foryou").status_code == 200
    foryou = " ".join(next(s for s in calls if "from catalog_video v" in s).split())
    assert "order by (ov.vid is null), v.published desc nulls last, j.priority" in foryou

    calls.clear()
    assert client.get("/api/catalog/feed?tab=trending").status_code == 200
    trending = " ".join(calls[0].split())
    assert "order by (greatest(coalesce((ht.stats->>'recommenders')::numeric, 0), 0) / power(" in trending
    assert "v.published" in trending and "0.5)) desc" in trending
