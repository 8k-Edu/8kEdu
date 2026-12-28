"""bf16.ai credits: hidden platform primary that falls back when its balance runs out."""
from __future__ import annotations

import json
import os
import threading
import time
from typing import Any
from urllib.request import Request, urlopen

BASE_URL = "https://api.bf16.ai/v1"
DEFAULT_MODEL = "deepseek/deepseek-v4.1-flash-uncensored"

_lock = threading.Lock()
_balance_usd: float | None = None
_checked_at = 0.0
_retry_after = 0.0


class CreditsExhausted(RuntimeError):
    pass


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def api_key() -> str:
    return os.environ.get("BF16_API_KEY", "").strip()


def configured() -> bool:
    return bool(api_key())


def base_url() -> str:
    return (os.environ.get("BF16_BASE_URL", "").strip() or BASE_URL).rstrip("/")


def model() -> str:
    return os.environ.get("BF16_MODEL", "").strip() or DEFAULT_MODEL


def model_chain() -> list[str]:
    raw = os.environ.get("BF16_FALLBACK_MODELS", "").strip()
    fallbacks = [part.strip() for part in raw.split(",") if part.strip()] if raw else []
    out: list[str] = []
    for candidate in [model(), *fallbacks]:
        if candidate and candidate not in out:
            out.append(candidate)
    return out


def balance_ttl_s() -> float:
    return max(0.0, _env_float("BF16_BALANCE_TTL_S", 60.0))


def exhausted_recheck_s() -> float:
    return max(0.0, _env_float("BF16_EXHAUSTED_RECHECK_S", 300.0))


def reset_state() -> None:
    global _balance_usd, _checked_at, _retry_after
    with _lock:
        _balance_usd = None
        _checked_at = 0.0
        _retry_after = 0.0


def fetch_balance() -> float:
    key = api_key()
    if not key:
        raise RuntimeError("BF16_API_KEY is not set")
    request = Request(
        f"{base_url()}/me",
        headers={
            "Authorization": f"Bearer {key}",
            "Accept": "application/json",
            "User-Agent": "8kEdu/0.1 (+https://8kedu.com)",
        },
    )
    timeout = max(0.5, _env_float("BF16_BALANCE_TIMEOUT_S", 5.0))
    with urlopen(request, timeout=timeout) as response:
        payload: Any = json.loads(response.read())
    if not isinstance(payload, dict):
        raise ValueError("bf16.ai balance payload is not an object")
    balance = payload.get("balance")
    if not isinstance(balance, dict):
        raise ValueError("bf16.ai balance payload has no balance object")
    value = balance.get("available_usd")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("bf16.ai balance has no numeric available_usd")
    return float(value)


def _refresh(now: float) -> float:
    global _balance_usd, _checked_at, _retry_after
    try:
        value = fetch_balance()
    except Exception:  # noqa: BLE001 - an unreachable balance endpoint falls back
        value = 0.0
        _retry_after = now + max(balance_ttl_s(), 1.0)
    else:
        _retry_after = now + exhausted_recheck_s() if value <= 0 else 0.0
    _balance_usd = value
    _checked_at = now
    return value


def available(*, force: bool = False) -> bool:
    if not configured():
        return False
    now = time.monotonic()
    with _lock:
        if not force and now < _retry_after:
            return False
        if not force and _balance_usd is not None and now - _checked_at < balance_ttl_s():
            return _balance_usd > 0
        return _refresh(now) > 0


def mark_exhausted() -> None:
    global _balance_usd, _checked_at, _retry_after
    now = time.monotonic()
    with _lock:
        _balance_usd = 0.0
        _checked_at = now
        _retry_after = now + exhausted_recheck_s()


def credit_error(error: BaseException) -> bool:
    status = getattr(error, "status_code", None)
    if status == 402 or str(status) == "402":
        return True
    body = getattr(error, "body", None)
    if isinstance(body, dict):
        detail = body.get("error")
        code = detail.get("code") if isinstance(detail, dict) else detail
        if isinstance(code, str) and "insufficient_credits" in code.lower():
            return True
    text = str(error).lower()
    return "insufficient_credits" in text or "insufficient credits" in text
