"""8KE-148: Supabase-first usage observability — event shape, privacy, aggregates, auth."""
import contextlib
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any, override
from unittest.mock import patch

from fastapi.testclient import TestClient

import serve
from agent import api, db, free_models, usage

SPEC = ('{"has_concept":true,"widget":"softmax","title":"Softmax",'
        '"explanation":"Normalize logits","params":{"logits":[1,2]}}')


class SinkDB:
    def __init__(self):
        self.widget_events: list[dict[str, object]] = []
        self.usage_events: list[dict[str, object]] = []

    def enqueue_widget_event(self, payload: dict[str, object]) -> None:
        self.widget_events.append(payload)

    def enqueue_usage_event(self, payload: dict[str, object]) -> None:
        self.usage_events.append(payload)

    def record_auth_method(self, handle: str, method: str) -> None:
        pass

    def user_billing(self, handle: str) -> dict[str, object]:
        return {"handle": handle, "credits": 4, "has_own_key": False}

    def spend_credit(self, _handle: str, _model: str, _n: int) -> int:
        return 3

    def refund_credit(self, _handle: str, _model: str, _n: int) -> int:
        return 4


class CostedBackend:
    last_attempts = [
        {"model": "free/a:free", "attempt": 1, "status": "upstream_429",
         "final_model": "free/b:free"},
        {"model": "free/b:free", "attempt": 2, "status": "ok",
         "final_model": "free/b:free"},
    ]
    final_model = "free/b:free"
    last_provider = "Nvidia"
    last_cost_usd = 0.0
    last_usage = {"prompt_tokens": 10, "completion_tokens": 5, "cost": 0.0}
    last_cooldown_skips = ["free/c:free"]

    @staticmethod
    def ask(*_args: Any, **_kwargs: Any) -> str:
        return SPEC


class AnswerBackend:
    last_attempts: list[dict[str, object]] = []
    final_model = "llama-local"
    last_provider = ""
    last_cost_usd = None
    last_usage: dict[str, object] = {}

    @staticmethod
    def ask_text(*_args: Any, **_kwargs: Any) -> str:
        return "the answer"

    @staticmethod
    def ask(*_args: Any, **_kwargs: Any) -> str:
        return SPEC


def _payload(result: object) -> dict[str, object]:
    assert isinstance(result, dict), result
    return {str(key): value for key, value in result.items()}


class EventShapeTests(unittest.TestCase):
    def _widget(self, sink: SinkDB, backend: object) -> dict[str, object]:
        with contextlib.ExitStack() as stack:
            stack.enter_context(patch.object(serve, "_db", sink))
            stack.enter_context(patch.object(
                serve, "_pick_engine",
                return_value=(backend, True, "free/a:free", "auth-alice")))
            stack.enter_context(patch.object(serve, "_collect_transcript", lambda *_: None))
            stack.enter_context(patch.object(serve, "nearest_frame",
                                             return_value={"file": "f.jpg", "time": 1.0}))
            stack.enter_context(patch.object(serve, "resolve_frame",
                                             return_value=(Path("f.jpg"), "off", 0)))
            stack.enter_context(patch.object(serve, "_genre_for", return_value="general"))
            stack.enter_context(patch.object(serve, "_cache_get_first", return_value=None))
            stack.enter_context(patch.object(serve, "_cache_put"))
            stack.enter_context(patch.object(serve, "_owner_for", return_value="auth-alice"))
            result = serve.make_widget(
                serve.Ask(text="the secret lecture prompt", time=1.0, video="kCc8FmEb1nY",
                          engine="openrouter"),
                "Bearer t", None, "us", None)
        return _payload(result)

    def test_widget_event_carries_method_country_model_cost_and_attempts(self):
        sink = SinkDB()
        self._widget(sink, CostedBackend())
        event = sink.widget_events[-1]
        self.assertEqual(event["kind"], "widget")
        self.assertEqual(event["inference_method"], "platform_free")
        self.assertEqual(event["country_code"], "US")
        self.assertEqual(event["provider"], "Nvidia")
        self.assertEqual(event["final_model"], "free/b:free")
        self.assertEqual(event["cost_usd"], 0.0)
        self.assertEqual(event["cooldown_skips"], 1)
        self.assertEqual(event["model_attempts"], CostedBackend.last_attempts)
        self.assertEqual(event["usage"], {"prompt_tokens": 10, "completion_tokens": 5, "cost": 0.0})

    def test_event_has_no_raw_ip_prompt_or_key_fields(self):
        sink = SinkDB()
        self._widget(sink, CostedBackend())
        event = sink.widget_events[-1]
        self.assertEqual(event["country_code"], "US")
        for forbidden in ("ip", "raw_ip", "prompt", "text", "key", "authorization"):
            self.assertNotIn(forbidden, event)
        self.assertNotIn("1.2.3.4", repr(event))
        self.assertNotIn("the secret lecture prompt", repr(event))

    def test_invalid_country_header_falls_back_to_unknown(self):
        sink = SinkDB()
        with contextlib.ExitStack() as stack:
            stack.enter_context(patch.object(serve, "_db", sink))
            stack.enter_context(patch.object(
                serve, "_pick_engine",
                return_value=(CostedBackend(), True, "free/a:free", "auth-alice")))
            stack.enter_context(patch.object(serve, "_collect_transcript", lambda *_: None))
            stack.enter_context(patch.object(serve, "nearest_frame",
                                             return_value={"file": "f.jpg", "time": 1.0}))
            stack.enter_context(patch.object(serve, "resolve_frame",
                                             return_value=(Path("f.jpg"), "off", 0)))
            stack.enter_context(patch.object(serve, "_genre_for", return_value="general"))
            stack.enter_context(patch.object(serve, "_cache_get_first", return_value=None))
            stack.enter_context(patch.object(serve, "_cache_put"))
            serve.make_widget(serve.Ask(text="x", time=1, video="kCc8FmEb1nY"),
                              "Bearer t", None, "not-an-iso-code", None)
        self.assertEqual(sink.widget_events[-1]["country_code"], "unknown")

    def test_transcript_answer_emits_its_own_answer_event(self):
        sink = SinkDB()
        cues: list[serve._Cue] = [{"start": 0.0, "end": 5.0, "text": "Today we begin."}]
        with contextlib.ExitStack() as stack:
            stack.enter_context(patch.object(serve, "_db", sink))
            stack.enter_context(patch.object(
                serve, "_pick_engine",
                return_value=(AnswerBackend(), False, "llama-local", "auth-alice")))
            stack.enter_context(patch.object(serve, "_collect_transcript", lambda *_: None))
            stack.enter_context(patch.object(serve, "_ensure_transcript", return_value=cues))
            stack.enter_context(patch.object(serve, "nearest_frame",
                                             return_value={"file": "f.jpg", "time": 1.0}))
            result = serve.make_widget(
                serve.Ask(text="", time=1.0, ask="what is this?", answer=True,
                          video="kCc8FmEb1nY", engine="lmstudio"),
                "Bearer t", None, None, "FR")
        self.assertEqual(_payload(result)["grounded"], "transcript")
        event = sink.widget_events[-1]
        self.assertEqual(event["kind"], "answer")
        self.assertEqual(event["widget_kind"], "answer")
        self.assertEqual(event["inference_method"], "local")
        self.assertEqual(event["provider"], "lmstudio")
        self.assertEqual(event["country_code"], "FR")
        self.assertEqual(event["final_model"], "llama-local")

    def test_identify_records_provider_method_and_falls_back_to_unknown(self):
        serve._auth_cache.clear()
        serve._auth_methods_recorded.clear()
        calls: list[tuple[str, str]] = []

        class DB:
            @staticmethod
            def record_auth_method(handle: str, method: str) -> None:
                calls.append((handle, method))

        google = contextlib.nullcontext(type("R", (), {
            "read": staticmethod(lambda: b'{"id":"u1","email":"a@example.com",'
                                  b'"app_metadata":{"provider":"google"}}')})())
        env = {"SUPABASE_URL": "https://x.supabase.co", "SUPABASE_PUBLISHABLE_KEY": "k"}
        with patch.dict(os.environ, env), patch.object(serve, "urlopen", return_value=google), \
                patch.object(serve, "_db", DB()):
            identity = serve._identify("Bearer tok-google")
        self.assertEqual(identity["auth_method"], "google")
        self.assertEqual(calls, [("auth-u1", "google")])

        serve._auth_cache.clear()
        unknown = contextlib.nullcontext(type("R", (), {
            "read": staticmethod(lambda: b'{"id":"u2","email":"b@example.com"}')})())
        with patch.dict(os.environ, env), patch.object(serve, "urlopen", return_value=unknown), \
                patch.object(serve, "_db", DB()):
            identity = serve._identify("Bearer tok-unknown")
        self.assertEqual(identity["auth_method"], "unknown")
        self.assertEqual(calls, [("auth-u1", "google")])

    def test_widget_events_whitelist_columns_on_insert(self):
        values = db._event_values(db._WIDGET_EVENT_KEYS, {
            "kind": "widget", "country_code": "US", "raw_ip": "1.2.3.4",
            "prompt": "secret", "api_key": "sk-secret",
        })
        cols = dict(zip(db._WIDGET_EVENT_KEYS, values))
        self.assertEqual(cols["country_code"], "US")
        self.assertNotIn("raw_ip", cols)
        self.assertNotIn("prompt", cols)
        self.assertNotIn("api_key", cols)
        self.assertNotIn("1.2.3.4", repr(cols))


class IngestEventTests(unittest.TestCase):
    def test_ingest_records_started_and_done_with_country_frames_and_duration(self):
        sink = SinkDB()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vid_dir = root / "data" / "aaaaaaaaaaa"
            (vid_dir / "frames").mkdir(parents=True)
            (vid_dir / "frames.json").write_text('[{"time":0,"file":"a.jpg"},{"time":10,"file":"b.jpg"}]')
            with contextlib.ExitStack() as stack:
                stack.enter_context(patch.object(serve, "_db", sink))
                stack.enter_context(patch.object(serve, "ROOT", root))
                stack.enter_context(patch.object(serve, "_track_video", lambda *a, **k: None))
                stack.enter_context(patch.object(serve, "_ingest_and_analyze", return_value=True))
                # deterministic free tier: a local .env would otherwise resolve opencode-go
                stack.enter_context(patch.object(serve, "_platform_provider", return_value="openrouter"))
                stack.enter_context(patch.object(
                    serve, "_ingest_meta",
                    {"aaaaaaaaaaa": {"handle": "auth-alice", "country_code": "de"}}))
                serve._run_ingest("aaaaaaaaaaa", "u", 8, "openrouter",
                                  owner="0b3f0c2e-8f0e-4c55-9d7c-3a1e2b4c5d6e",
                                  source="upload")
        kinds = [e["kind"] for e in sink.usage_events]
        self.assertEqual(kinds, ["ingest_started", "ingest_done"])
        done = sink.usage_events[-1]
        self.assertEqual(done["handle"], "auth-alice")
        self.assertEqual(done["country_code"], "DE")
        self.assertEqual(done["status"], "ok")
        self.assertEqual(done["frames"], 2)
        self.assertIsInstance(done["duration_ms"], int)
        self.assertEqual(done["inference_method"], "platform_free")
        self.assertEqual(done["provider"], "openrouter")


def _usage_rows() -> dict[str, list[dict[str, Any]]]:
    return {
        "accounts": [
            {"day": "2026-12-24", "method": "google", "handle": "auth-a"},
            {"day": "2026-12-25", "method": "email", "handle": "auth-b"},
            {"day": "2026-12-25", "method": "unknown", "handle": "auth-c"},
            {"day": "2026-12-25", "method": "anonymous", "handle": "auth-anon"},
        ],
        "widget_events": [
            {"handle": "auth-a", "kind": "widget", "model": "free/a:free",
             "final_model": "free/b:free", "provider": "Nvidia", "inference_method": "platform_free",
             "country_code": "US", "cache_hit": False, "error": None, "t_total_ms": 100,
             "cost_usd": 0.0, "cooldown_skips": 1,
             "model_attempts": [{"status": "upstream_429"}, {"status": "ok"}],
             "created_at": "2026-12-25T10:00:00+00:00"},
            {"handle": "auth-b", "kind": "answer", "model": "gpt-5",
             "final_model": "gpt-5", "provider": "openai", "inference_method": "byok",
             "country_code": "DE", "cache_hit": False, "error": None, "t_total_ms": 300,
             "cost_usd": 0.02, "model_attempts": [], "created_at": "2026-12-25T11:00:00+00:00"},
            {"handle": "auth-a", "kind": "region", "model": "llama",
             "final_model": "llama", "provider": "lmstudio", "inference_method": "local",
             "country_code": "FR", "cache_hit": True, "error": None, "t_total_ms": 200,
             "cost_usd": 0.0, "model_attempts": [], "created_at": "2026-12-24T09:00:00+00:00"},
            {"handle": "auth-a", "kind": "capture", "model": "free/a:free",
             "final_model": "", "provider": "openrouter", "inference_method": "platform_free",
             "country_code": "US", "cache_hit": False, "error": "free models busy",
             "t_total_ms": 400, "cost_usd": 0.001, "cooldown_skips": 0,
             "model_attempts": [{"status": "platform_limit"}],
             "created_at": "2026-12-25T12:00:00+00:00"},
        ],
        "credit_ledger": [
            {"handle": "auth-a", "day": "2026-12-25", "credits_spent": 2},
        ],
        "balances": [{"handle": "auth-a", "credits": 3}],
        "usage_events": [
            {"kind": "ingest_started", "handle": "auth-a", "status": "started",
             "country_code": "US", "created_at": "2026-12-25T13:00:00+00:00"},
            {"kind": "ingest_done", "handle": "auth-a", "status": "ok", "frames": 8,
             "duration_ms": 1200, "inference_method": "platform_free",
             "provider": "openrouter", "country_code": "US",
             "created_at": "2026-12-25T13:01:00+00:00"},
            {"kind": "ingest_done", "handle": "auth-b", "status": "error", "frames": 0,
             "duration_ms": 800, "error": "timed out",
             "created_at": "2026-12-25T13:02:00+00:00"},
        ],
    }


class AggregationTests(unittest.TestCase):
    def test_accounts_methods_mix_countries_and_per_account_usage(self):
        report = usage.aggregate_usage(_usage_rows(), 7)

        self.assertEqual(report["new_accounts_total"], 3)
        self.assertEqual(report["new_accounts_by_method"],
                         {"google": 1, "email": 1, "unknown": 1})
        self.assertEqual(report["new_accounts_by_day"], [
            {"day": "2026-12-24", "count": 1, "methods": {"google": 1}},
            {"day": "2026-12-25", "count": 2, "methods": {"email": 1, "unknown": 1}},
        ])
        self.assertEqual({row["method"]: row["count"] for row in report["inference_method_totals"]},
                         {"platform_free": 2, "byok": 1, "local": 1})
        self.assertEqual(report["countries"][0], {"country_code": "US", "count": 4, "share": 0.5714})
        day_mix = [row for row in report["inference_method_mix"] if row["day"] == "2026-12-25"]
        self.assertAlmostEqual(sum(float(row["share"]) for row in day_mix), 1.0)

        accounts = {row["handle"]: row for row in report["per_account"]}
        a = accounts["auth-a"]
        self.assertEqual(a["widget_generations"], 3)
        self.assertEqual(a["transcript_answers"], 0)
        self.assertEqual(a["video_analyses_started"], 1)
        self.assertEqual(a["video_analyses_done"], 1)
        self.assertEqual(a["frames_analyzed"], 8)
        self.assertEqual(a["credits_spent"], 2)
        self.assertEqual(a["credits_remaining"], 3)
        self.assertEqual(a["cache_hits"], 1)
        self.assertEqual(a["upstream_429"], 1)
        self.assertEqual(a["platform_429"], 1)
        self.assertEqual(a["cooldown_skips"], 1)
        self.assertEqual(a["busy"], 1)
        self.assertEqual(a["errors"], 1)
        b = accounts["auth-b"]
        self.assertEqual(b["transcript_answers"], 1)
        self.assertEqual(b["video_analyses_failed"], 1)

    def test_routing_latency_and_cost_summary_with_free_model_alert(self):
        report = usage.aggregate_usage(_usage_rows(), 7)

        routing = report["model_routing"]
        self.assertEqual(routing["attempts"], 3)
        self.assertEqual(routing["fallback_events"], 1)
        self.assertEqual(routing["fallback_attempts"], 1)
        self.assertEqual(routing["upstream_429"], 1)
        self.assertEqual(routing["platform_429"], 1)
        self.assertEqual(routing["cooldown_skips"], 1)
        self.assertEqual(routing["busy"], 1)
        self.assertEqual(routing["errors"], 1)
        self.assertIn({"model": "free/a:free", "count": 2}, routing["requested_models"])
        self.assertIn({"final_model": "free/b:free", "provider": "Nvidia", "count": 1},
                      routing["served_models"])

        latency = report["latency"]
        self.assertEqual(latency["overall"], {"count": 4, "p50_ms": 300.0,
                                              "p90_ms": 400.0, "p99_ms": 400.0})
        self.assertEqual([row["inference_method"] for row in latency["by_method"]],
                         ["byok", "local", "platform_free"])
        self.assertEqual(latency["ingest"]["count"], 2)
        self.assertEqual(latency["ingest"]["p50_ms"], 800.0)

        cost = report["cost"]
        self.assertAlmostEqual(cost["total_usd"], 0.021)
        self.assertEqual(cost["nonzero_cost_requests"], 2)
        self.assertEqual(cost["free_model_nonzero_cost_requests"], 1)
        self.assertEqual([a["code"] for a in report["alerts"]], ["free_model_nonzero_cost"])
        self.assertEqual(report["alerts"][0]["count"], 1)

    def test_free_model_zero_cost_does_not_alert(self):
        rows = _usage_rows()
        rows["widget_events"] = [rows["widget_events"][0]]
        report = usage.aggregate_usage(rows, 7)
        self.assertEqual(report["alerts"], [])
        self.assertEqual(report["cost"]["free_model_nonzero_cost_requests"], 0)

    def test_percentiles_use_nearest_rank_positions(self):
        self.assertEqual(usage.percentiles([10, 20, 30, 40, 50]),
                         {"count": 5, "p50_ms": 30.0, "p90_ms": 50.0, "p99_ms": 50.0})

    def test_auth_method_comes_from_supabase_payload_providers(self):
        self.assertEqual(usage.auth_method_from_user({"app_metadata": {"provider": "google"}}),
                         "google")
        self.assertEqual(usage.auth_method_from_user({"identities": [{"provider": "email"}]}),
                         "email")
        self.assertEqual(usage.auth_method_from_user({"is_anonymous": True}), "anonymous")
        self.assertEqual(usage.auth_method_from_user({}), "unknown")


class FreeModelTelemetryTests(unittest.TestCase):
    def test_free_model_completion_captures_provider_usage_and_cost(self):
        response = SimpleNamespace(
            model="free/b:free", provider="Nvidia",
            usage=SimpleNamespace(prompt_tokens=12, completion_tokens=3, cost=0.0),
            choices=[SimpleNamespace(message=SimpleNamespace(content='{"ok": true}'))])
        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(
            create=lambda **_kwargs: response)))
        with patch.object(free_models, "fetch_catalog",
                          lambda force=False: [{
                              "id": "free/a:free",
                              "pricing": {"prompt": "0", "completion": "0"},
                              "architecture": {"input_modalities": ["text"]},
                          }]):
            with patch.dict("os.environ", {
                "OPENROUTER_MODEL": "free/a:free",
                "OPENROUTER_FALLBACK_MODELS": "",
            }):
                completion = free_models.complete(client, [{"role": "user", "content": "hi"}],
                                                  vision=False, validate=lambda _: True)
        self.assertEqual(completion.provider, "Nvidia")
        self.assertEqual(completion.cost_usd, 0.0)
        self.assertEqual(completion.usage["prompt_tokens"], 12)
        self.assertEqual(completion.usage["cost"], 0.0)


def _session(monkeypatch: Any, identity_data: dict[str, Any]) -> None:
    monkeypatch.setattr(api.identity, "verify",
                        lambda authorization, timeout=10:
                        identity_data if authorization == "Bearer good" else None)


def test_usage_refuses_anonymous_and_non_operator_callers(monkeypatch):
    monkeypatch.setenv("KEDU_TEAM", "")
    monkeypatch.setenv("KEDU_ADMINS", "")
    client = TestClient(api.app)
    assert client.get("/agent/usage").status_code == 401
    _session(monkeypatch, {"uid": "u1", "handle": "auth-u1",
                           "email": "learner@example.com", "is_anonymous": False})
    assert client.get("/agent/usage", headers={"Authorization": "Bearer good"}).status_code == 403
    monkeypatch.setattr(api.db, "usage_rows",
                        lambda _days: (_ for _ in ()).throw(AssertionError("reached db")))
    assert client.get("/agent/usage", headers={"Authorization": "Bearer good"}).status_code == 403


def test_operator_gets_aggregates_for_requested_window(monkeypatch):
    monkeypatch.setenv("KEDU_TEAM", "ops@example.com")
    _session(monkeypatch, {"uid": "u1", "handle": "auth-u1",
                           "email": "ops@example.com", "is_anonymous": False})
    seen: list[int] = []

    def rows(days: int) -> dict[str, list[dict[str, Any]]]:
        seen.append(days)
        return _usage_rows()

    monkeypatch.setattr(api.db, "usage_rows", rows)
    response = TestClient(api.app).get("/agent/usage?days=30",
                                       headers={"Authorization": "Bearer good"})
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["days"] == 30
    assert seen == [30]
    assert body["new_accounts_total"] == 3
    assert body["alerts"][0]["code"] == "free_model_nonzero_cost"


def test_ops_usage_aggregates_deploys_and_image_builds():
    rows = {
        "accounts": [], "widget_events": [], "credit_ledger": [], "balances": [],
        "usage_events": [
            {"kind": "deploy", "status": "ok", "duration_ms": 120000,
             "metadata": {"sha": "abc1234", "branch": "main",
                          "steps_ms": {"update": 1000, "build": 40000}},
             "created_at": "2026-12-26T01:00:00+00:00"},
            {"kind": "deploy", "status": "failed", "duration_ms": 80000,
             "metadata": {"sha": "bad0000", "branch": "main", "steps_ms": {"build": 10000}},
             "created_at": "2026-12-26T02:00:00+00:00"},
            {"kind": "image_build", "status": "ok", "duration_ms": 5000,
             "metadata": {"image": "kedu-analyze-sandbox", "size_bytes": 314572800},
             "created_at": "2026-12-26T01:01:00+00:00"},
            {"kind": "image_build", "status": "ok", "duration_ms": 3000,
             "metadata": {"image": "kedu-analyze-sandbox", "size_bytes": 314572800},
             "created_at": "2026-12-26T02:01:00+00:00"},
            {"kind": "image_build", "status": "ok", "duration_ms": 700,
             "metadata": {"image": "kedu-egress-gw", "size_bytes": 221249536},
             "created_at": "2026-12-26T02:02:00+00:00"},
        ],
    }
    ops = usage.aggregate_usage(rows, 7)["ops"]
    deploys = ops["deploys"]
    assert deploys["count"] == 2
    assert deploys["failures"] == 1
    assert deploys["p50_ms"] == 80000.0
    assert deploys["p90_ms"] == 120000.0
    assert deploys["last"]["sha"] == "bad0000"
    assert deploys["last"]["status"] == "failed"
    assert deploys["last"]["steps_ms"] == {"build": 10000}
    images = {row["image"]: row for row in ops["image_builds"]}
    sandbox = images["kedu-analyze-sandbox"]
    assert sandbox["builds"] == 2
    assert sandbox["size_bytes"] == 314572800
    assert sandbox["size_mb"] == 300.0
    assert sandbox["p90_ms"] == 5000.0
    assert images["kedu-egress-gw"]["size_mb"] == 211.0


def test_event_values_defaults_not_null_cooldown_skips_to_zero():
    idx = db._WIDGET_EVENT_KEYS.index("cooldown_skips")
    values = db._event_values(db._WIDGET_EVENT_KEYS, {"video_id": "v"})
    assert values[idx] == 0
    values = db._event_values(db._WIDGET_EVENT_KEYS, {"cooldown_skips": 2})
    assert values[idx] == 2


if __name__ == "__main__":
    unittest.main()
