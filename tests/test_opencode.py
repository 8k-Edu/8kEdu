import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

import analyze
import serve
from agent import free_models


def _response(content: str, model: str = "glm-5.3-flash"):
    return SimpleNamespace(
        model=model,
        choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
        usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5, total_tokens=15, cost=0),
    )


class _FakeCompletions:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class _FakeClient:
    def __init__(self, responses):
        self.completions = _FakeCompletions(responses)
        self.chat = SimpleNamespace(completions=self.completions)


def _with_client(monkeypatch, responses, models=("model-a", "model-b")):
    monkeypatch.setenv("OPENCODE_API_KEY_SHARED", "oc_sk_test")
    monkeypatch.delenv("OPENCODE_API_KEY", raising=False)
    backend = analyze.OpenCodeBackend("oc_sk_test", list(models))
    fake = _FakeClient(responses)
    backend.client = cast(Any, fake)
    return backend, fake


def test_opencode_env_and_model_chain_defaults(monkeypatch):
    for name in ("OPENCODE_API_KEY", "OPENCODE_API_KEY_SHARED", "OPENCODE_MODEL", "OPENCODE_FALLBACK_MODELS"):
        monkeypatch.delenv(name, raising=False)
    assert analyze.opencode_key() == ""
    assert not analyze.opencode_configured()
    assert analyze.opencode_model_chain() == list(analyze.OPENCODE_DEFAULT_MODELS)

    monkeypatch.setenv("OPENCODE_API_KEY_SHARED", "oc_sk_shared")
    assert analyze.opencode_key() == "oc_sk_shared"
    assert analyze.opencode_configured()
    monkeypatch.setenv("OPENCODE_MODEL", "model-a")
    monkeypatch.setenv("OPENCODE_FALLBACK_MODELS", "model-b, model-c, model-a")
    assert analyze.opencode_model_chain() == ["model-a", "model-b", "model-c"]
    monkeypatch.setenv("OPENCODE_FALLBACK_MODELS", "  ")
    assert analyze.opencode_model_chain() == ["model-a", *analyze.OPENCODE_DEFAULT_MODELS[1:]]


def test_platform_backend_prefers_opencode_and_byok_openrouter_stays_free(monkeypatch):
    monkeypatch.setattr(analyze, "load_dotenv", lambda: None)  # a local .env re-injects the Go key
    monkeypatch.setenv("KEDU_ALLOW_CLOUD", "1")
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    monkeypatch.setenv("OPENCODE_API_KEY_SHARED", "oc_sk_shared")
    monkeypatch.delenv("OPENCODE_API_KEY", raising=False)

    platform = analyze.make_backend("openrouter")
    assert isinstance(platform, analyze.OpenCodeBackend)
    assert platform.model_name in analyze.opencode_model_chain()

    byok = analyze.openrouter_backend("sk-or-learner")
    assert isinstance(byok, analyze.OpenAIBackend)
    assert not isinstance(byok, analyze.OpenCodeBackend)
    assert byok.free_chain is True

    monkeypatch.delenv("OPENCODE_API_KEY_SHARED")
    fallback = analyze.make_backend("openrouter")
    assert type(fallback) is analyze.OpenAIBackend
    assert fallback.free_chain is True


def test_opencode_backend_falls_back_across_models_and_formats(monkeypatch):
    monkeypatch.setattr(analyze, "_jpeg_bytes", lambda frame, max_px: b"jpeg")
    backend, fake = _with_client(monkeypatch, [
        RuntimeError("json_schema not supported"),
        _response("   "),
        _response("not json"),
        _response('{"widget":"none"}', model="model-b"),
    ])

    raw = backend.ask(Path("frame.jpg"), "softmax")

    assert raw == '{"widget":"none"}'
    assert backend.call_count == 4
    assert backend.final_model == "model-b"
    assert backend.last_provider == "opencode-go"
    assert backend.last_cost_usd == 0.0
    assert [a["status"] for a in backend.last_attempts] == ["error", "empty", "invalid_json", "ok"]
    assert all(a.get("final_model") == "model-b" for a in backend.last_attempts)
    assert fake.completions.calls[0]["model"] == "model-a"
    assert fake.completions.calls[3]["model"] == "model-b"
    for call in fake.completions.calls:
        assert call["messages"][1]["content"][1]["type"] == "text"


def test_opencode_backend_ask_text_uses_chain(monkeypatch):
    backend, _fake = _with_client(monkeypatch, [
        _response("", model="model-a"),
        _response("answer", model="model-b"),
    ])

    assert backend.ask_text("question", "system prompt") == "answer"
    assert backend.final_model == "model-b"
    assert backend.last_provider == "opencode-go"
    assert [a["status"] for a in backend.last_attempts] == ["empty", "ok"]


def test_opencode_backend_all_models_failing_records_attempts(monkeypatch):
    backend, _fake = _with_client(monkeypatch, [
        RuntimeError("upstream 503"),
        _response("not json"),
        RuntimeError("upstream 503"),
        RuntimeError("upstream 503"),
        RuntimeError("upstream 503"),
        RuntimeError("upstream 503"),
    ], models=("model-a", "model-b"))
    monkeypatch.setattr(analyze, "_jpeg_bytes", lambda frame, max_px: b"jpeg")

    with pytest.raises(free_models.AllModelsFailedError) as caught:
        backend.ask(Path("frame.jpg"), "context")

    assert "OpenCode Go" in str(caught.value)
    assert backend.last_provider == "opencode-go"
    assert len(backend.last_attempts) == 6
    assert backend.last_attempts[-1]["final_model"] == "model-b"


def test_run_with_timeout_returns_value_and_times_out():
    assert analyze.run_with_timeout(lambda: "ok", 1.0) == "ok"
    with pytest.raises(TimeoutError):
        analyze.run_with_timeout(lambda: time.sleep(1.0), 0.01)


def test_opencode_backend_rejects_error_payload_and_retries(monkeypatch):
    backend, fake = _with_client(monkeypatch, [
        _response('{"error": true, "message": "upstream"}'),
        _response('{"has_concept": false}'),
    ])
    raw = backend.complete_json("question", "system", max_tokens=100)
    assert analyze.extract_json(raw) == {"has_concept": False}
    assert backend.call_count == 2


def test_serve_reports_opencode_provider_when_configured(monkeypatch):
    monkeypatch.setenv("OPENCODE_API_KEY_SHARED", "oc_sk_shared")
    monkeypatch.delenv("OPENCODE_API_KEY", raising=False)
    assert serve._inference_meta(SimpleNamespace(engine="", cloud=True), True) == (
        "platform_free", "opencode-go")
    assert serve._inference_meta(SimpleNamespace(engine="openrouter", cloud=True), True) == (
        "platform_free", "opencode-go")
    assert serve._backend_inference("openrouter") == ("platform_free", "opencode-go")
    assert serve._free_model_error_message(
        free_models.AllModelsFailedError("all OpenCode Go models failed")) == (
        "the platform model failed — try again later")
