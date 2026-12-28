"""The agent's brain — Nemotron Omni via a local OpenAI-compatible server (LM Studio or vllm-mlx).
One model: vision (reads video frames) + reasoning + tool-calling. Local, $0.
Endpoint: NEMOTRON_BASE_URL / NEMOTRON_MODEL (default LM Studio on :1234).
"""
import json
import os
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse

from openai import OpenAI

from agent import bf16, free_models
from agent.redact import redact

if TYPE_CHECKING:
    from openai.types.chat import ChatCompletionMessageParam


@dataclass(frozen=True)
class _Target:
    base_url: str
    api_key: str
    model: str
    openrouter: bool
    bf16: bool = False


def _load_env() -> None:
    from agent import db
    db.load_env()


def _normalize_base_url(raw: str) -> str:
    value = raw.strip()
    if not value:
        return "http://localhost:1234/v1"
    if "://" not in value:
        host = value.split("/", 1)[0].split(":", 1)[0]
        scheme = "http" if host in ("localhost", "127.0.0.1", "0.0.0.0") else "https"
        value = f"{scheme}://{value}"
    parsed = urlparse(value)
    if parsed.hostname == "openrouter.ai" and parsed.path in ("", "/"):
        value = value.rstrip("/") + "/api/v1"
    return value


def _legacy_target() -> _Target:
    base_url = _normalize_base_url(os.environ.get("NEMOTRON_BASE_URL", ""))
    openrouter = urlparse(base_url).hostname == "openrouter.ai"
    model = os.environ.get("NEMOTRON_MODEL", "").strip()
    if openrouter:
        api_key = (os.environ.get("NEMOTRON_API_KEY", "").strip()
                   or os.environ.get("OPENROUTER_API_KEY", "").strip())
        if not api_key:
            raise free_models.NoCertifiedModelError(
                "OpenRouter brain needs NEMOTRON_API_KEY or OPENROUTER_API_KEY")
        return _Target(base_url, api_key, model or free_models.primary_model(), True)
    api_key = os.environ.get("NEMOTRON_API_KEY", "").strip() or "lm-studio"
    return _Target(base_url, api_key, model or "nvidia/nemotron-3-nano-omni", False)


def _target() -> _Target:
    _load_env()
    if bf16.configured() and bf16.available():
        return _Target(bf16.base_url(), bf16.api_key(), bf16.model(), False, True)
    return _legacy_target()


def _extract_json(text: str) -> dict[str, Any] | None:
    m = re.search(r"\{.*\}", text, re.DOTALL)
    if not m:
        return None
    try:
        parsed = json.loads(m.group(0))
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _call_target(target: _Target, system: str, user: str, max_tokens: int,
                 temperature: float, *, json_mode: bool,
                 attempts: list[free_models.AttemptLog] | None) -> str:
    timeout = free_models.total_timeout_s() if target.openrouter else float(
        os.environ.get("KEDU_TIMEOUT", "60"))
    client = OpenAI(base_url=target.base_url, api_key=target.api_key, timeout=timeout, max_retries=0)
    messages: list[ChatCompletionMessageParam] = [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]
    if target.openrouter:
        def record(entry: free_models.AttemptLog) -> None:
            if attempts is not None:
                attempts.append(entry)
        try:
            done = free_models.complete(
                client, messages, requested_model=target.model, vision=False,
                formats=[{"type": "json_object"}, None] if json_mode else [None],
                validate=(lambda text: _extract_json(text) is not None) if json_mode else None,
                max_tokens=max_tokens, temperature=temperature, on_attempt=record)
        except Exception as error:
            print(f"[brain] OpenRouter free chain failed: {redact(error, 180)}")
            raise
        return done.text
    kwargs: dict[str, Any] = {
        "model": target.model, "messages": messages,
        "max_tokens": max_tokens, "temperature": temperature,
    }
    if target.bf16 and json_mode:
        kwargs["response_format"] = {"type": "json_object"}
    try:
        response = client.chat.completions.create(**kwargs)
    except Exception as error:
        if target.bf16 and attempts is not None:
            status = getattr(error, "status_code", None)
            attempts.append({
                "model": target.model, "attempt": len(attempts) + 1,
                "status": f"http_{status}" if isinstance(status, int) else "error",
                "error": str(error)[:240],
            })
        print(f"[brain] model call failed: {redact(error, 180)}")
        raise
    served = getattr(response, "model", None)
    final_model = served if isinstance(served, str) and served else target.model
    if target.bf16 and attempts is not None:
        attempts.append({"model": final_model, "attempt": len(attempts) + 1,
                         "status": "ok", "final_model": final_model})
    raw: object = response.choices[0].message.content
    if not isinstance(raw, str):
        return ""
    return raw.strip()


def _think(system: str, user: str, max_tokens: int, temperature: float, *,
           json_mode: bool = False, attempts: list[free_models.AttemptLog] | None = None) -> str:
    target = _target()
    try:
        return _call_target(target, system, user, max_tokens, temperature,
                            json_mode=json_mode, attempts=attempts)
    except Exception as error:
        if not target.bf16:
            raise
        if bf16.credit_error(error):
            bf16.mark_exhausted()
        print(f"[brain] bf16.ai failed: {redact(error, 180)}")
        return _call_target(_legacy_target(), system, user, max_tokens, temperature,
                            json_mode=json_mode, attempts=attempts)


def think(system: str, user: str, max_tokens: int = 4000, temperature: float = 0.2, *,
          json_mode: bool = False, attempts: list[free_models.AttemptLog] | None = None) -> str:
    """Plain reasoning call. Returns the answer text (reasoning_content is discarded)."""
    return _think(system, user, max_tokens, temperature, json_mode=json_mode, attempts=attempts)


def decide(system: str, user: str, max_tokens: int = 4000, *,
           attempts: list[free_models.AttemptLog] | None = None) -> dict[str, Any]:
    """Reasoning call that must return a JSON object."""
    raw = think(system + "\n\nReply with ONLY a JSON object.", user, max_tokens, temperature=0.1,
                json_mode=True, attempts=attempts)
    return _extract_json(raw) or {"_raw": raw[:400], "_parse_error": True}
