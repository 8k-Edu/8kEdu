import importlib.util
import json
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest

from agent import brain, db, free_models

ROOT = Path(__file__).resolve().parent.parent


class ApiError(Exception):
    def __init__(self, status: int, body: dict[str, Any] | None = None,
                 headers: dict[str, str] | None = None, message: str = ""):
        self.status_code = status
        self.body = body or {}
        self.response = SimpleNamespace(status_code=status, headers=headers or {})
        summary = message or json.dumps(self.body) if self.body else message or f"HTTP {status}"
        super().__init__(summary)


class FakeCompletions:
    def __init__(self, handler):
        self.handler = handler
        self.calls: list[dict[str, Any]] = []

    def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        content = self.handler(kwargs)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])


class FakeClient:
    def __init__(self, handler):
        self.chat = SimpleNamespace(completions=FakeCompletions(handler))


def row(model_id: str, *, prompt: str = "0", completion: str = "0", image: str = "0",
        modalities: tuple[str, ...] = ("text", "image")) -> dict[str, Any]:
    return {
        "id": model_id,
        "pricing": {
            "prompt": prompt,
            "completion": completion,
            "image": image,
            "audio": "0",
            "request": "0",
            "internal_reasoning": "0",
        },
        "architecture": {"input_modalities": list(modalities)},
    }


def complete(client: FakeClient, **kwargs: Any) -> free_models.Completion:
    return free_models.complete(
        client, [{"role": "user", "content": "hi"}], max_tokens=100, **kwargs)


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    free_models.clear_catalog_cache()
    free_models.reset_health()
    monkeypatch.setenv("OPENROUTER_MODEL", "free/a:free")
    monkeypatch.setenv("OPENROUTER_FALLBACK_MODELS", "free/b:free")
    monkeypatch.setenv("OPENROUTER_BACKOFF_BASE_S", "0")
    monkeypatch.setenv("OPENROUTER_BACKOFF_CAP_S", "0")
    monkeypatch.setenv("OPENROUTER_PLATFORM_MAX_WAIT_S", "0")
    monkeypatch.setattr(db, "load_env", lambda: None)


def catalog_for(models: list[str]) -> list[dict[str, Any]]:
    return [row(model) for model in models]


def test_paid_model_is_never_requested_and_certified_free_fallback_is_used(monkeypatch):
    monkeypatch.setenv("OPENROUTER_MODEL", "paid/model:free")
    monkeypatch.setenv("OPENROUTER_FALLBACK_MODELS", "free/b:free")
    catalog = [row("paid/model:free", prompt="0.001"), row("free/b:free")]
    monkeypatch.setattr(free_models, "fetch_catalog", lambda force=False: catalog)
    client = FakeClient(lambda _: '{"ok": true}')

    result = complete(client, validate=lambda text: True)

    assert result.model == "free/b:free"
    assert [call["model"] for call in client.chat.completions.calls] == ["free/b:free"]
    assert "paid/model:free" not in json.dumps(client.chat.completions.calls)


def test_request_sends_only_certified_free_fallbacks_without_provider_routing(monkeypatch):
    monkeypatch.setenv("OPENROUTER_MODEL", "free/a:free")
    monkeypatch.setenv("OPENROUTER_FALLBACK_MODELS",
                       "free/b:free,paid/c:free,text/only:free")
    catalog = [
        row("free/a:free"),
        row("free/b:free"),
        row("paid/c:free", prompt="1"),
        row("text/only:free", modalities=("text",)),
    ]
    monkeypatch.setattr(free_models, "fetch_catalog", lambda force=False: catalog)
    client = FakeClient(lambda _: '{"ok": true}')

    complete(client, validate=lambda text: True)

    call = client.chat.completions.calls[0]
    assert call["model"] == "free/a:free"
    assert call["extra_body"] == {"models": ["free/b:free"]}
    assert "provider" not in call


def test_models_fallback_array_never_exceeds_openrouter_limit(monkeypatch):
    monkeypatch.setenv("OPENROUTER_MODEL", "free/a:free")
    monkeypatch.setenv("OPENROUTER_FALLBACK_MODELS",
                       "free/b:free,free/c:free,free/d:free,free/e:free")
    catalog = catalog_for(["free/a:free", "free/b:free", "free/c:free", "free/d:free", "free/e:free"])
    monkeypatch.setattr(free_models, "fetch_catalog", lambda force=False: catalog)
    client = FakeClient(lambda _: '{"ok": true}')

    complete(client, validate=lambda _: True)

    assert len(client.chat.completions.calls[0]["extra_body"]["models"]) == 3


def test_missing_or_stale_catalog_fails_closed_without_a_request(monkeypatch):
    calls: list[Any] = []

    def fail_urlopen(*_args, **_kwargs):
        calls.append(1)
        raise OSError("offline")

    monkeypatch.setattr(free_models, "urlopen", fail_urlopen)
    client = FakeClient(lambda _: '{"ok": true}')
    with pytest.raises(free_models.NoCertifiedModelError, match="catalog unavailable"):
        complete(client)
    assert client.chat.completions.calls == []

    catalog = [row("free/a:free")]
    monkeypatch.setattr(free_models, "_catalog_rows", catalog)
    monkeypatch.setattr(free_models, "_catalog_at", 0.0)
    monkeypatch.setenv("OPENROUTER_CATALOG_TTL_S", "0")
    with pytest.raises(free_models.NoCertifiedModelError, match="catalog unavailable"):
        complete(client)
    assert client.chat.completions.calls == []


def test_missing_model_fails_closed_without_a_request(monkeypatch):
    catalog = [row("free/a:free")]
    monkeypatch.setattr(free_models, "fetch_catalog", lambda force=False: catalog)
    monkeypatch.setenv("OPENROUTER_MODEL", "free/missing:free")
    monkeypatch.setenv("OPENROUTER_FALLBACK_MODELS", "")
    client = FakeClient(lambda _: '{"ok": true}')
    with pytest.raises(free_models.NoCertifiedModelError, match="not in catalog"):
        complete(client)
    assert client.chat.completions.calls == []


def test_platform_cap_short_reset_retries_same_model_not_a_fallback(monkeypatch):
    catalog = catalog_for(["free/a:free", "free/b:free"])
    monkeypatch.setattr(free_models, "fetch_catalog", lambda force=False: catalog)
    monkeypatch.setenv("OPENROUTER_PLATFORM_MAX_WAIT_S", "5")
    monkeypatch.setattr(free_models, "_wait", lambda delay, _deadline: True)
    calls = {"count": 0}

    def handler(_kwargs):
        calls["count"] += 1
        if calls["count"] == 1:
            reset = int((time.time() + 0.01) * 1000)
            raise ApiError(429, body={"error": {
                "message": "Rate limit exceeded: free-models-per-day",
                "metadata": {"limit_source": "free-models-per-day"},
            }}, headers={"X-RateLimit-Reset": str(reset)})
        return '{"ok": true}'

    client = FakeClient(handler)
    result = complete(client, formats=[{"type": "json_object"}], validate=lambda _: True)
    assert result.model == "free/a:free"
    assert [call["model"] for call in client.chat.completions.calls] == ["free/a:free", "free/a:free"]
    assert [call["response_format"] for call in client.chat.completions.calls] == [
        {"type": "json_object"}, {"type": "json_object"}]


def test_response_format_falls_back_from_schema_to_json_object(monkeypatch):
    catalog = catalog_for(["free/a:free"])
    monkeypatch.setattr(free_models, "fetch_catalog", lambda force=False: catalog)
    monkeypatch.setenv("OPENROUTER_FALLBACK_MODELS", "")

    def handler(kwargs):
        if "response_format" in kwargs and kwargs["response_format"]["type"] == "json_schema":
            raise ApiError(400, body={"error": {"message": "response_format unsupported"}})
        return '{"ok": true}'

    client = FakeClient(handler)
    attempts: list[free_models.AttemptLog] = []
    result = complete(client, formats=[
        {"type": "json_schema", "json_schema": {"name": "x", "schema": {}}},
        {"type": "json_object"}, None,
    ], validate=lambda _: True, on_attempt=attempts.append)
    assert result.model == "free/a:free"
    assert attempts[0]["status"] == "format_rejected"
    assert client.chat.completions.calls[-1]["response_format"] == {"type": "json_object"}


def test_platform_cap_429_does_not_loop_fallbacks(monkeypatch):
    catalog = catalog_for(["free/a:free", "free/b:free"])
    monkeypatch.setattr(free_models, "fetch_catalog", lambda force=False: catalog)
    reset = int((time.time() + 3600) * 1000)
    error = ApiError(429, body={"error": {
        "message": "Rate limit exceeded: free-models-per-day",
        "metadata": {"limit_source": "free-models-per-day"},
    }}, headers={"X-RateLimit-Reset": str(reset)})

    def handler(_kwargs):
        raise error

    client = FakeClient(handler)
    with pytest.raises(free_models.FreeTierBusyError, match="free models busy — try again"):
        complete(client)
    assert [call["model"] for call in client.chat.completions.calls] == ["free/a:free"]


def test_upstream_429_fails_over_and_cools_down_the_model(monkeypatch):
    catalog = catalog_for(["free/a:free", "free/b:free"])
    monkeypatch.setattr(free_models, "fetch_catalog", lambda force=False: catalog)
    waited: list[float] = []
    monkeypatch.setattr(free_models, "_wait", lambda delay, _deadline: waited.append(delay) or True)

    def handler(kwargs):
        if kwargs["model"] == "free/a:free":
            raise ApiError(429, body={"error": {
                "message": "temporarily rate-limited upstream",
                "metadata": {"provider_code": "provider"},
            }}, headers={"Retry-After": "3"}, message="upstream rate limited")
        return '{"ok": true}'

    client = FakeClient(handler)
    attempts: list[free_models.AttemptLog] = []
    result = complete(client, on_attempt=attempts.append, validate=lambda _: True)
    assert result.model == "free/b:free"
    assert [call["model"] for call in client.chat.completions.calls] == ["free/a:free", "free/b:free"]
    assert waited == [3.0]
    assert attempts[0]["status"] == "upstream_429"
    assert attempts[-1]["final_model"] == "free/b:free"

    client2 = FakeClient(lambda _: '{"ok": true}')
    complete(client2)
    assert client2.chat.completions.calls[0]["model"] == "free/b:free"


def test_retry_headers_and_backoff_are_parsed(monkeypatch):
    assert free_models.parse_retry_after("7") == 7.0
    assert free_models.parse_retry_after("not-a-date") is None
    assert free_models._retry_delay({"retry-after": "7"}, 1) == 7.0
    reset = (time.time() + 4) * 1000
    delay = free_models._retry_delay({"x-ratelimit-reset": str(reset)}, 1)
    assert 3.0 <= delay <= 4.1
    both = free_models._retry_delay(
        {"retry-after": "2", "x-ratelimit-reset": str(reset)}, 1)
    assert both == 2.0
    monkeypatch.setenv("OPENROUTER_BACKOFF_BASE_S", "0.5")
    monkeypatch.setenv("OPENROUTER_BACKOFF_CAP_S", "1.0")
    assert 0.25 <= free_models._retry_delay({}, 1) <= 0.5


def test_empty_or_invalid_json_moves_to_next_free_model(monkeypatch):
    monkeypatch.setenv("OPENROUTER_FALLBACK_MODELS", "free/b:free,free/c:free")
    catalog = catalog_for(["free/a:free", "free/b:free", "free/c:free"])
    monkeypatch.setattr(free_models, "fetch_catalog", lambda force=False: catalog)
    responses = {"free/a:free": "", "free/b:free": "not json", "free/c:free": '{"ok": true}'}
    client = FakeClient(lambda kwargs: responses[kwargs["model"]])
    attempts: list[free_models.AttemptLog] = []

    result = complete(client, validate=lambda text: text.startswith("{"), on_attempt=attempts.append)

    assert result.model == "free/c:free"
    assert [a["status"] for a in attempts] == ["empty", "invalid_json", "ok"]


def test_x_should_retry_false_stops_without_falling_back(monkeypatch):
    catalog = catalog_for(["free/a:free", "free/b:free"])
    monkeypatch.setattr(free_models, "fetch_catalog", lambda force=False: catalog)

    def handler(_kwargs):
        raise ApiError(503, body={"error": {"message": "provider down"}},
                       headers={"X-Should-Retry": "false"})

    client = FakeClient(handler)
    with pytest.raises(free_models.AllModelsFailedError):
        complete(client)
    assert [call["model"] for call in client.chat.completions.calls] == ["free/a:free"]


def test_all_models_failing_raises_with_attempt_log(monkeypatch):
    catalog = catalog_for(["free/a:free", "free/b:free"])
    monkeypatch.setattr(free_models, "fetch_catalog", lambda force=False: catalog)

    def handler(_kwargs):
        raise ApiError(500, body={"error": {"message": "boom"}})

    client = FakeClient(handler)
    with pytest.raises(free_models.AllModelsFailedError) as failed:
        complete(client)
    assert [a["model"] for a in failed.value.attempts] == ["free/a:free", "free/b:free"]
    assert all(a["status"] == "http_500" for a in failed.value.attempts)


def test_check_script_exits_nonzero_for_a_paid_model(monkeypatch, capsys):
    spec = importlib.util.spec_from_file_location(
        "check_openrouter_free", ROOT / "scripts" / "check_openrouter_free.py")
    assert spec is not None and spec.loader is not None
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    monkeypatch.setattr(free_models, "fetch_catalog",
                        lambda force=False: [row("paid/model:free", prompt="0.5")])
    monkeypatch.setattr(free_models, "configured_chain", lambda: ["paid/model:free"])

    assert script.run() == 1
    assert "FAIL paid/model:free" in capsys.readouterr().err

    monkeypatch.setattr(free_models, "fetch_catalog",
                        lambda force=False: [row("free/a:free")])
    monkeypatch.setattr(free_models, "configured_chain", lambda: ["free/a:free"])
    assert script.run() == 0


def test_brain_reads_env_lazily_and_loads_dotenv_before_use(monkeypatch):
    for name in ("NEMOTRON_BASE_URL", "NEMOTRON_MODEL", "NEMOTRON_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(name, raising=False)

    loads = 0

    def load_env():
        nonlocal loads
        if loads == 0:
            monkeypatch.setenv("NEMOTRON_BASE_URL", "openrouter.ai")
            monkeypatch.setenv("NEMOTRON_MODEL", "free/a:free")
            monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
        loads += 1

    monkeypatch.setattr(db, "load_env", load_env)
    target = brain._target()
    assert target.base_url == "https://openrouter.ai/api/v1"
    assert target.model == "free/a:free"
    assert target.openrouter is True

    monkeypatch.setenv("NEMOTRON_BASE_URL", "http://localhost:1234/v1")
    monkeypatch.setenv("NEMOTRON_MODEL", "local-model")
    local = brain._target()
    assert local.base_url == "http://localhost:1234/v1"
    assert local.model == "local-model"
    assert local.openrouter is False


def test_brain_decide_uses_configured_openrouter_endpoint(monkeypatch):
    monkeypatch.setenv("NEMOTRON_BASE_URL", "https://openrouter.ai/api/v1")
    monkeypatch.setenv("NEMOTRON_MODEL", "free/a:free")
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    monkeypatch.delenv("NEMOTRON_API_KEY", raising=False)
    monkeypatch.setenv("OPENROUTER_MODEL", "free/a:free")
    monkeypatch.setenv("OPENROUTER_FALLBACK_MODELS", "")
    monkeypatch.setattr(free_models, "fetch_catalog",
                        lambda force=False: [row("free/a:free", modalities=("text",))])
    seen: dict[str, Any] = {}
    completions = FakeCompletions(lambda kwargs: (seen.update(kwargs) or '{"query":"transformers"}'))

    class FakeOpenAI:
        def __init__(self, **kwargs: Any):
            seen["client"] = kwargs
            self.chat = SimpleNamespace(completions=completions)

    monkeypatch.setattr(brain, "OpenAI", FakeOpenAI)
    attempts: list[free_models.AttemptLog] = []
    result = brain.decide("system", "user", attempts=attempts)

    assert result == {"query": "transformers"}
    assert seen["client"]["base_url"] == "https://openrouter.ai/api/v1"
    assert seen["client"]["api_key"] == "sk-or-test"
    assert seen["model"] == "free/a:free"
    assert seen["response_format"] == {"type": "json_object"}
    assert attempts[-1]["status"] == "ok"


def test_completion_reports_the_model_that_actually_answered(monkeypatch):
    catalog = catalog_for(["free/a:free", "free/b:free"])
    monkeypatch.setattr(free_models, "fetch_catalog", lambda force=False: catalog)

    class ServedClient(FakeClient):
        def __init__(self):
            super().__init__(lambda _: '{"ok": true}')
            self.chat.completions.create = self._create

        def _create(self, **kwargs):
            self.chat.completions.calls.append(kwargs)
            return SimpleNamespace(
                model="free/b:free",
                choices=[SimpleNamespace(message=SimpleNamespace(content='{"ok": true}'))])

    attempts: list[free_models.AttemptLog] = []
    result = complete(ServedClient(), on_attempt=attempts.append, validate=lambda _: True)

    assert result.model == "free/b:free"
    assert attempts[-1]["model"] == "free/b:free"
    assert attempts[-1]["final_model"] == "free/b:free"


def test_no_stale_gemini_flash_references_remain():
    stale = "google/" + "gemini-2.5-flash"
    paths = [
        "analyze.py", "serve.py", ".env.example", "docs/DEPLOY_ON_SERVER.md",
        "app/src/byok.js", "extension/src/popup.js",
        "deploy/containment/analyze-contained.sh", "deploy/containment/contain-analyze-cloud.sh",
        "devtools/panel/server.mjs", "extension/tests/harness.js",
    ]
    for path in paths:
        assert stale not in (ROOT / path).read_text(), path

def test_default_total_timeout_covers_slow_free_vision_models(monkeypatch):
    monkeypatch.delenv("OPENROUTER_TOTAL_TIMEOUT_S", raising=False)
    assert free_models.total_timeout_s() >= 120.0
