from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

import analyze
import serve
from agent import bf16, db, free_models


@pytest.fixture(autouse=True)
def clean_bf16(monkeypatch):
    bf16.reset_state()
    for name in (
        "BF16_API_KEY", "BF16_BASE_URL", "BF16_MODEL", "BF16_FALLBACK_MODELS",
        "BF16_BALANCE_TTL_S", "BF16_EXHAUSTED_RECHECK_S", "BF16_TIMEOUT_S",
    ):
        monkeypatch.delenv(name, raising=False)
    yield
    bf16.reset_state()


class StatusError(Exception):
    def __init__(self, status: int, body: dict[str, Any] | None = None):
        self.status_code = status
        self.body = body or {}
        super().__init__(f"HTTP {status} {self.body}")


class FakeCompletions:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class FakeClient:
    def __init__(self, responses):
        self.completions = FakeCompletions(responses)
        self.chat = SimpleNamespace(completions=self.completions)


def _response(content: str, model: str = "bf16-model"):
    return SimpleNamespace(
        model=model,
        choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
        usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5, total_tokens=15, cost=0.001),
    )


class FakeBackend:
    def __init__(self, name: str, *, result: str = "", error: Exception | None = None,
                 provider: str = "") -> None:
        self.name = name
        self.result = result
        self.error = error
        self.model_name = f"{name}-model"
        self.calls = 0
        self.last_attempts: list[free_models.AttemptLog] = []
        self.final_model = ""
        self.last_provider = provider
        self.last_cost_usd: float | None = None
        self.last_usage: dict[str, Any] = {}
        self.last_cooldown_skips: list[str] = []

    def _answer(self) -> str:
        self.calls += 1
        if self.error is not None:
            raise self.error
        self.final_model = self.model_name
        return self.result

    def ask(self, frame: Path, context: str, max_px: int | None = None,
            system: str | None = None) -> str:
        return self._answer()

    def ask_text(self, prompt: str, system: str | None = None) -> str:
        return self._answer()


def test_available_caches_balance_and_stops_when_exhausted(monkeypatch):
    monkeypatch.setenv("BF16_API_KEY", "sk-bf16-test")
    calls: list[int] = []
    monkeypatch.setattr(bf16, "fetch_balance", lambda: calls.append(1) or 50.2)

    assert bf16.available() is True
    assert bf16.available() is True
    assert calls == [1]

    bf16.mark_exhausted()
    assert bf16.available() is False
    assert calls == [1]


def test_credit_error_recognises_402_and_insufficient_credits():
    assert bf16.credit_error(StatusError(402)) is True
    assert bf16.credit_error(Exception('{"error":{"code":"insufficient_credits"}}')) is True
    assert bf16.credit_error(StatusError(429)) is False


def test_model_chain_uses_bf16_default_and_env_overrides(monkeypatch):
    assert bf16.configured() is False
    assert bf16.model_chain() == [bf16.DEFAULT_MODEL]
    monkeypatch.setenv("BF16_API_KEY", "sk-bf16-test")
    monkeypatch.setenv("BF16_MODEL", "bf16/primary")
    monkeypatch.setenv("BF16_FALLBACK_MODELS", "bf16/backup, bf16/primary")
    assert bf16.configured() is True
    assert bf16.model_chain() == ["bf16/primary", "bf16/backup"]


def test_platform_backend_prefers_bf16_then_hidden_opencode(monkeypatch):
    monkeypatch.setenv("BF16_API_KEY", "sk-bf16-test")
    monkeypatch.setenv("OPENCODE_API_KEY_SHARED", "oc_sk_shared")
    monkeypatch.setattr(bf16, "available", lambda: True)

    platform = analyze.platform_backend()

    assert isinstance(platform, analyze.PlatformBackend)
    assert isinstance(platform.primary, analyze.BF16Backend)
    assert isinstance(platform.fallback, analyze.OpenCodeBackend)
    assert platform.model_name == analyze.opencode_model_chain()[0]


def test_platform_backend_falls_back_when_bf16_credits_run_out(monkeypatch):
    state = {"exhausted": False}
    monkeypatch.setattr(bf16, "configured", lambda: True)
    monkeypatch.setattr(bf16, "available", lambda: not state["exhausted"])
    monkeypatch.setattr(bf16, "mark_exhausted",
                        lambda: state.__setitem__("exhausted", True))
    primary = FakeBackend("bf16", error=StatusError(402, {"error": {"code": "insufficient_credits"}}),
                          provider="bf16")
    fallback = FakeBackend("fallback", result="from fallback", provider="opencode-go")
    platform = analyze.PlatformBackend(cast(Any, primary), cast(Any, fallback))

    assert platform.ask(Path("frame.jpg"), "context") == "from fallback"
    assert primary.calls == 1
    assert fallback.calls == 1
    assert platform.final_model == "fallback-model"
    assert platform.last_provider == "opencode-go"
    assert state["exhausted"] is True

    assert platform.ask_text("question") == "from fallback"
    assert primary.calls == 1
    assert fallback.calls == 2


def test_bf16_backend_stops_on_402_and_marks_balance_exhausted(monkeypatch):
    backend = analyze.BF16Backend("sk-bf16-test", ["bf16-model"])
    fake = FakeClient([StatusError(402, {"error": {"code": "insufficient_credits"}})])
    backend.client = cast(Any, fake)
    marked: list[int] = []
    monkeypatch.setattr(bf16, "mark_exhausted", lambda: marked.append(1))

    with pytest.raises(bf16.CreditsExhausted):
        backend.ask_text("hello")

    assert marked == [1]
    assert backend.last_provider == "bf16"
    assert backend.last_attempts[-1]["status"] == "http_402"


def test_engine_catalogue_hides_bf16_provider(monkeypatch):
    monkeypatch.setenv("BF16_API_KEY", "sk-bf16-test")
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    monkeypatch.setenv("OPENCODE_API_KEY_SHARED", "oc_sk_shared")
    monkeypatch.setattr(bf16, "available", lambda: True)

    assert serve._platform_provider() == "bf16"
    entries = serve.engine_catalogue()

    assert "bf16" not in repr(entries).lower()
    assert not any(e["id"] == "bf16" for e in entries)


def test_default_engine_label_and_metering_match_platform(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    monkeypatch.delenv("OPENCODE_API_KEY", raising=False)
    monkeypatch.setitem(serve.info, "backend", "openrouter")

    monkeypatch.setenv("OPENCODE_API_KEY_SHARED", "oc_sk_shared")
    entries = {e["id"]: e for e in serve.engine_catalogue()}
    assert entries["default"]["label"] == "server default · OpenCode Go"
    assert entries["default"]["metered"] is True
    assert entries["default"]["auth"] is True
    assert entries["openrouter"]["label"] == "OpenCode Go · metered"

    monkeypatch.delenv("OPENCODE_API_KEY_SHARED")
    entries = {e["id"]: e for e in serve.engine_catalogue()}
    assert entries["default"]["label"] == "server default · OpenRouter"
    assert entries["openrouter"]["label"] == "OpenRouter · metered"


def test_brain_uses_bf16_primary_and_falls_back_on_error(monkeypatch):
    monkeypatch.setenv("BF16_API_KEY", "sk-bf16-test")
    monkeypatch.setenv("BF16_MODEL", "bf16/brain")
    monkeypatch.setenv("NEMOTRON_BASE_URL", "http://localhost:1234/v1")
    monkeypatch.setenv("NEMOTRON_MODEL", "local-model")
    monkeypatch.setattr(db, "load_env", lambda: None)
    monkeypatch.setattr(bf16, "available", lambda: True)
    marked: list[int] = []
    monkeypatch.setattr(bf16, "mark_exhausted", lambda: marked.append(1))
    seen: list[dict[str, Any]] = []

    class FakeOpenAI:
        def __init__(self, **kwargs: Any):
            self.kwargs = kwargs
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

        def _create(self, **kwargs: Any):
            seen.append({"client": self.kwargs, **kwargs})
            if self.kwargs["base_url"] == "https://api.bf16.ai/v1":
                raise StatusError(402, {"error": {"code": "insufficient_credits"}})
            return _response('{"query":"transformers"}', model=kwargs["model"])

    monkeypatch.setattr("agent.brain.OpenAI", FakeOpenAI)
    from agent import brain
    result = brain.decide("system", "user")

    assert result == {"query": "transformers"}
    assert seen[0]["client"]["base_url"] == "https://api.bf16.ai/v1"
    assert seen[0]["model"] == "bf16/brain"
    assert seen[0]["response_format"] == {"type": "json_object"}
    assert seen[1]["client"]["base_url"] == "http://localhost:1234/v1"
    assert seen[1]["model"] == "local-model"
    assert marked == [1]
