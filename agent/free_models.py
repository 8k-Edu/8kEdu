import json
import os
import random
import re
import threading
import time
from dataclasses import dataclass, field
from email.utils import parsedate_to_datetime
from typing import Any, Callable, Mapping, Sequence, TypedDict
from urllib.request import Request, urlopen

CATALOG_URL = "https://openrouter.ai/api/v1/models"
DEFAULT_MODEL = "nvidia/nemotron-3.5-super-vl:free"
DEFAULT_FALLBACK_MODELS = (
    "particle-ai/particle-1:free",
    "google/gemma-4-31b-it:free",
    "google/gemma-4-26b-a4b-it:free",
    "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
)


class AttemptLog(TypedDict, total=False):
    model: str
    attempt: int
    status: str
    error: str
    final_model: str


class FreeModelError(RuntimeError):
    def __init__(self, message: str, attempts: list[AttemptLog] | None = None, *,
                 cooldown_skips: tuple[str, ...] = ()):
        super().__init__(message)
        self.attempts: list[AttemptLog] = attempts or []
        self.cooldown_skips: tuple[str, ...] = cooldown_skips


class NoCertifiedModelError(FreeModelError):
    pass


class FreeTierBusyError(FreeModelError):
    pass


class AllModelsFailedError(FreeModelError):
    pass


@dataclass(frozen=True)
class Completion:
    text: str
    model: str
    attempts: list[AttemptLog]
    provider: str = ""
    usage: dict[str, Any] = field(default_factory=dict)
    cost_usd: float | None = None
    cooldown_skips: tuple[str, ...] = ()


_catalog_lock = threading.Lock()
_catalog_rows: list[dict[str, Any]] | None = None
_catalog_at = 0.0
_health_lock = threading.Lock()
_cooldowns: dict[str, float] = {}


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def catalog_ttl_s() -> float:
    return max(0.0, _env_float("OPENROUTER_CATALOG_TTL_S", 3600.0))


def total_timeout_s() -> float:
    return max(1.0, _env_float("OPENROUTER_TOTAL_TIMEOUT_S", 120.0))


def max_attempts() -> int:
    return max(1, _env_int("OPENROUTER_MAX_ATTEMPTS", 12))


def cooldown_s() -> float:
    return max(0.0, _env_float("OPENROUTER_COOLDOWN_S", 45.0))


def _failure_cooldown_s() -> float:
    return max(0.0, _env_float("OPENROUTER_FAILURE_COOLDOWN_S", 15.0))


def primary_model() -> str:
    return os.environ.get("OPENROUTER_MODEL", "").strip() or DEFAULT_MODEL


def configured_chain() -> list[str]:
    raw = os.environ.get("OPENROUTER_FALLBACK_MODELS")
    if raw is None:
        fallbacks = list(DEFAULT_FALLBACK_MODELS)
    else:
        fallbacks = [part.strip() for part in raw.split(",") if part.strip()]
    return _unique([primary_model(), *fallbacks])


def _unique(models: Sequence[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for model in models:
        model = model.strip()
        if model and model not in seen:
            seen.add(model)
            out.append(model)
    return out


def clear_catalog_cache() -> None:
    global _catalog_rows, _catalog_at
    with _catalog_lock:
        _catalog_rows = None
        _catalog_at = 0.0


def reset_health() -> None:
    with _health_lock:
        _cooldowns.clear()


def fetch_catalog(*, force: bool = False) -> list[dict[str, Any]]:
    global _catalog_rows, _catalog_at
    now = time.monotonic()
    with _catalog_lock:
        if not force and _catalog_rows is not None and now - _catalog_at < catalog_ttl_s():
            return _catalog_rows
    try:
        request = Request(CATALOG_URL, headers={
            "Accept": "application/json",
            "User-Agent": "8kEdu/0.1 (+https://8kedu.com)",
        })
        with urlopen(request, timeout=max(1.0, _env_float("OPENROUTER_CATALOG_TIMEOUT_S", 8.0))) as response:
            payload: Any = json.loads(response.read())
        rows = payload.get("data") if isinstance(payload, Mapping) else None
        if not isinstance(rows, list):
            raise ValueError("catalog payload has no data list")
        catalog = [dict(row) for row in rows if isinstance(row, Mapping)]
    except Exception as exc:
        raise NoCertifiedModelError(
            f"OpenRouter model catalog unavailable — cannot verify free models ({type(exc).__name__})"
        ) from exc
    with _catalog_lock:
        _catalog_rows = catalog
        _catalog_at = time.monotonic()
    return catalog


def _is_zero(value: object) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, (int, float)):
        return value == 0
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return False
        try:
            return float(text) == 0.0
        except ValueError:
            return False
    return False


def _free_problem(row: Mapping[str, Any]) -> str | None:
    ident = row.get("id")
    if not isinstance(ident, str) or not ident:
        return "missing model id"
    if not ident.endswith(":free") and ident != "openrouter/free":
        return "not a :free model"
    pricing = row.get("pricing")
    if not isinstance(pricing, Mapping):
        return "missing pricing"
    if "prompt" not in pricing or "completion" not in pricing:
        return "missing pricing fields"
    for field, value in pricing.items():
        if not _is_zero(value):
            return f"non-zero pricing {field}"
    return None


def _accepts_image(row: Mapping[str, Any]) -> bool:
    architecture = row.get("architecture")
    if not isinstance(architecture, Mapping):
        return False
    modalities = architecture.get("input_modalities")
    if not isinstance(modalities, Sequence) or isinstance(modalities, (str, bytes)):
        return False
    return any(str(mode).lower() == "image" for mode in modalities)


def _model_problem(model: str, row: Mapping[str, Any] | None, *, vision: bool) -> str | None:
    if row is None:
        return "not in catalog"
    free_problem = _free_problem(row)
    if free_problem is not None:
        return free_problem
    if vision and not _accepts_image(row):
        return "no image input"
    return None


def validate_chain(models: Sequence[str], *, vision: bool = True,
                   catalog: Sequence[Mapping[str, Any]] | None = None) -> list[tuple[str, str]]:
    rows = catalog if catalog is not None else fetch_catalog()
    by_id = {str(row.get("id")): row for row in rows if isinstance(row.get("id"), str)}
    problems: list[tuple[str, str]] = []
    for model in models:
        problem = _model_problem(model, by_id.get(model), vision=vision)
        if problem is not None:
            problems.append((model, problem))
    return problems


def requested_chain(requested_model: str | None = None) -> list[str]:
    first = [requested_model] if requested_model is not None and requested_model.strip() else []
    return _unique([*first, *configured_chain()])


def resolve_certified_chain(requested_model: str | None = None, *, vision: bool = True,
                            catalog: Sequence[Mapping[str, Any]] | None = None) -> tuple[list[str], list[tuple[str, str]]]:
    rows = catalog if catalog is not None else fetch_catalog()
    by_id = {str(row.get("id")): row for row in rows if isinstance(row.get("id"), str)}
    certified: list[str] = []
    rejected: list[tuple[str, str]] = []
    for model in requested_chain(requested_model):
        problem = _model_problem(model, by_id.get(model), vision=vision)
        if problem is None:
            certified.append(model)
        else:
            rejected.append((model, problem))
    if not certified:
        detail = "; ".join(f"{model}: {reason}" for model, reason in rejected) or "empty model chain"
        raise NoCertifiedModelError(f"no certified free OpenRouter model available — {detail}")
    return certified, rejected


def mark_cooldown(model: str, seconds: float | None = None) -> None:
    duration = cooldown_s() if seconds is None else seconds
    if duration <= 0:
        return
    with _health_lock:
        _cooldowns[model] = time.monotonic() + duration


def _healthy_order(models: Sequence[str]) -> list[str]:
    now = time.monotonic()
    with _health_lock:
        for model, until in list(_cooldowns.items()):
            if until <= now:
                del _cooldowns[model]
        healthy = [model for model in models if model not in _cooldowns]
        cooling = [model for model in models if model in _cooldowns]
    return [*healthy, *cooling]


def _cooling(models: Sequence[str]) -> tuple[str, ...]:
    now = time.monotonic()
    with _health_lock:
        return tuple(model for model in models if _cooldowns.get(model, 0.0) > now)


def _usage_from_response(response: Any) -> dict[str, Any]:
    raw = getattr(response, "usage", None)
    if raw is None and isinstance(response, Mapping):
        raw = response.get("usage")
    if raw is None:
        return {}
    if isinstance(raw, Mapping):
        source: Mapping[str, Any] = raw
    else:
        dump = getattr(raw, "model_dump", None)
        dumped = dump() if callable(dump) else None
        if isinstance(dumped, Mapping):
            source = dumped
        else:
            source = {key: getattr(raw, key) for key in (
                "prompt_tokens", "completion_tokens", "total_tokens", "cost")
                if hasattr(raw, key)}
    out: dict[str, Any] = {}
    for key in ("prompt_tokens", "completion_tokens", "total_tokens", "cost"):
        value = source.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            out[key] = value
    return out


_SECRET_RE = re.compile(r"\b(?:sk-or-v1-|sk-or-|sk-ant-|sk-proj-|sk-)[A-Za-z0-9._-]{4,}")


def _safe_error(exc: BaseException) -> str:
    text = str(exc).strip() or type(exc).__name__
    return _SECRET_RE.sub("[redacted]", text)[:200]


def _status_code(exc: BaseException) -> int | None:
    value = getattr(exc, "status_code", None)
    if isinstance(value, int):
        return value
    response = getattr(exc, "response", None)
    value = getattr(response, "status_code", None)
    if isinstance(value, int):
        return value
    code = getattr(exc, "code", None)
    return code if isinstance(code, int) else None


def _headers(exc: BaseException) -> dict[str, str]:
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None)
    if headers is None:
        headers = getattr(exc, "headers", None)
    if headers is None:
        return {}
    try:
        return {str(name).lower(): str(value) for name, value in headers.items()}
    except Exception:
        return {}


def _body_dict(exc: BaseException) -> dict[str, Any]:
    body = getattr(exc, "body", None)
    if isinstance(body, Mapping):
        return dict(body)
    response = getattr(exc, "response", None)
    parser = getattr(response, "json", None)
    if callable(parser):
        try:
            parsed: Any = parser()
            if isinstance(parsed, Mapping):
                return dict(parsed)
        except Exception:
            pass
    text = getattr(response, "text", None)
    if isinstance(text, str) and text.strip():
        try:
            parsed = json.loads(text)
            if isinstance(parsed, Mapping):
                return dict(parsed)
        except ValueError:
            pass
    return {}


def _error_details(exc: BaseException) -> tuple[dict[str, Any], str, dict[str, Any]]:
    body = _body_dict(exc)
    error = body.get("error")
    if isinstance(error, Mapping):
        message = str(error.get("message") or "")
        metadata = error.get("metadata")
        return dict(error), message or str(exc), dict(metadata) if isinstance(metadata, Mapping) else {}
    message = str(body.get("message") or "") or str(exc)
    metadata = body.get("metadata")
    return body, message, dict(metadata) if isinstance(metadata, Mapping) else {}


def _is_platform_cap(exc: BaseException) -> bool:
    if _status_code(exc) != 429:
        return False
    body, message, metadata = _error_details(exc)
    raw_error = body.get("error")
    error: Mapping[str, Any] = raw_error if isinstance(raw_error, Mapping) else body
    provider_code = metadata.get("provider_code") or error.get("provider_code")
    limit_source = metadata.get("limit_source") or error.get("limit_source") or body.get("limit_source")
    if provider_code:
        return False
    text = message.lower()
    if "temporarily rate-limited upstream" in text or "upstream" in text and "rate" in text:
        return False
    if isinstance(limit_source, str) and limit_source.strip():
        return True
    return any(needle in text for needle in (
        "free-models-per-day", "free-models", "free models", "free-model",
        "credits to unlock more free", "free tier",
    ))


def parse_retry_after(value: str) -> float | None:
    text = value.strip()
    if not text:
        return None
    try:
        return max(0.0, float(text))
    except ValueError:
        pass
    try:
        parsed = parsedate_to_datetime(text)
        if parsed.tzinfo is None:
            from datetime import timezone
            parsed = parsed.replace(tzinfo=timezone.utc)
        return max(0.0, parsed.timestamp() - time.time())
    except Exception:
        return None


def parse_ratelimit_reset(value: str) -> float | None:
    text = value.strip()
    if not text:
        return None
    try:
        reset_ms = float(text)
    except ValueError:
        return None
    if reset_ms <= 0:
        return None
    return max(0.0, reset_ms / 1000.0 - time.time())


def _should_retry(headers: Mapping[str, str]) -> bool:
    raw = headers.get("x-should-retry")
    if raw is None:
        return True
    return raw.strip().lower() not in ("false", "0", "no", "off")


def _retry_delay(headers: Mapping[str, str], attempt: int) -> float:
    retry_after = headers.get("retry-after")
    if retry_after is not None and retry_after != "":
        parsed = parse_retry_after(retry_after)
        if parsed is not None:
            return parsed
    reset = headers.get("x-ratelimit-reset")
    if reset is not None and reset != "":
        parsed = parse_ratelimit_reset(reset)
        if parsed is not None:
            return parsed
    base = max(0.0, _env_float("OPENROUTER_BACKOFF_BASE_S", 0.25))
    cap = max(base, _env_float("OPENROUTER_BACKOFF_CAP_S", 4.0))
    ceiling = min(cap, base * (2 ** max(0, attempt - 1)))
    return float(ceiling * random.uniform(0.5, 1.0))


def _is_timeout(exc: BaseException) -> bool:
    if isinstance(exc, TimeoutError):
        return True
    name = type(exc).__name__.lower()
    if "timeout" in name:
        return True
    reason = getattr(exc, "reason", None)
    if isinstance(reason, TimeoutError):
        return True
    text = str(exc).lower()
    return "timed out" in text or "timeout" in text


def _is_connection(exc: BaseException) -> bool:
    if isinstance(exc, (ConnectionError, TimeoutError)):
        return True
    name = type(exc).__name__.lower()
    if "connection" in name:
        return True
    return getattr(exc, "reason", None) is not None


def _content(response: Any) -> str:
    try:
        choices = response.choices
        if not choices:
            return ""
        content = getattr(choices[0].message, "content", None)
        return content if isinstance(content, str) else ""
    except Exception:
        return ""


def _busy_message(delay: float | None = None) -> str:
    if delay is not None and delay > 0:
        return f"free models busy — try again in {int(delay + 0.999)}s"
    return "free models busy — try again later"


def _wait(delay: float, deadline: float) -> bool:
    if delay <= 0:
        return time.monotonic() < deadline
    if time.monotonic() + delay >= deadline:
        return False
    time.sleep(delay)
    return True


def complete(
    client: Any,
    messages: Any,
    *,
    requested_model: str | None = None,
    vision: bool = True,
    formats: Sequence[Mapping[str, Any] | None] = (None,),
    validate: Callable[[str], bool] | None = None,
    max_tokens: int | None = None,
    temperature: float | None = 0.1,
    on_attempt: Callable[[AttemptLog], None] | None = None,
    catalog: Sequence[Mapping[str, Any]] | None = None,
) -> Completion:
    certified, _rejected = resolve_certified_chain(requested_model, vision=vision, catalog=catalog)
    ordered = _healthy_order(certified)
    cooldown_skips = _cooling(certified)
    attempts: list[AttemptLog] = []
    deadline = time.monotonic() + total_timeout_s()
    attempt_limit = max_attempts()
    platform_retries = 0

    def record(model: str, status: str, error: str = "") -> None:
        entry: AttemptLog = {"model": model, "attempt": len(attempts) + 1, "status": status}
        if error:
            entry["error"] = error
        attempts.append(entry)
        if on_attempt is not None:
            on_attempt(entry)

    def finalize(final_model: str) -> None:
        for entry in attempts:
            entry["final_model"] = final_model

    def fail(message: str, error_type: type[FreeModelError] = AllModelsFailedError) -> None:
        finalize(attempts[-1].get("model", "") if attempts else "")
        raise error_type(message, attempts=attempts, cooldown_skips=cooldown_skips)

    for model_index, model in enumerate(ordered):
        fallback = ordered[model_index + 1:]
        format_index = 0
        while format_index < len(formats):
            fmt = formats[format_index]
            if len(attempts) >= attempt_limit:
                fail(f"all certified free OpenRouter models failed after {len(attempts)} attempts")
            if time.monotonic() >= deadline:
                fail("OpenRouter free-model request timed out")
            kwargs: dict[str, Any] = {
                "model": model,
                "messages": list(messages),
                "temperature": temperature,
                "max_tokens": max_tokens,
            }
            if fmt is not None:
                kwargs["response_format"] = dict(fmt)
            if fallback:
                kwargs["extra_body"] = {"models": fallback[:3]}
            try:
                response = client.chat.completions.create(**kwargs)
            except Exception as exc:
                status = _status_code(exc)
                headers = _headers(exc)
                summary = _safe_error(exc)
                if status == 429 and _is_platform_cap(exc):
                    record(model, "platform_limit", summary)
                    reset_raw = headers.get("x-ratelimit-reset", "")
                    reset = parse_ratelimit_reset(reset_raw) if reset_raw else None
                    max_wait = max(0.0, _env_float("OPENROUTER_PLATFORM_MAX_WAIT_S", 5.0))
                    allowed = max(0, _env_int("OPENROUTER_PLATFORM_MAX_RETRIES", 1))
                    if reset is not None and reset <= max_wait and platform_retries < allowed:
                        if not _wait(reset, deadline):
                            fail(_busy_message(reset), FreeTierBusyError)
                        platform_retries += 1
                        continue
                    fail(_busy_message(reset), FreeTierBusyError)
                if status == 429:
                    record(model, "upstream_429", summary)
                    mark_cooldown(model, cooldown_s())
                    if not _should_retry(headers):
                        fail(f"OpenRouter asked not to retry: {summary}")
                    if not _wait(_retry_delay(headers, len(attempts)), deadline):
                        fail(f"OpenRouter rate limited and retry window exceeded: {summary}")
                    break
                if status in (400, 422) and fmt is not None and format_index + 1 < len(formats):
                    record(model, "format_rejected", summary)
                    format_index += 1
                    continue
                if status in (401, 403):
                    record(model, "auth_error", summary)
                    fail("OpenRouter rejected the API key or request", FreeModelError)
                if status is not None:
                    record(model, f"http_{status}", summary)
                    if status == 404 or status >= 500:
                        mark_cooldown(model, _failure_cooldown_s())
                    if not _should_retry(headers):
                        fail(f"OpenRouter asked not to retry: {summary}")
                    if status == 404 or status >= 500:
                        if not _wait(_retry_delay(headers, len(attempts)), deadline):
                            fail(f"OpenRouter retries exhausted: {summary}")
                    break
                if _is_timeout(exc):
                    record(model, "timeout", summary)
                    mark_cooldown(model, _failure_cooldown_s())
                    if not _wait(_retry_delay(headers, len(attempts)), deadline):
                        fail(f"OpenRouter free-model request timed out: {summary}")
                    break
                if _is_connection(exc):
                    record(model, "connection", summary)
                    mark_cooldown(model, _failure_cooldown_s())
                    if not _wait(_retry_delay(headers, len(attempts)), deadline):
                        fail(f"OpenRouter connection failed and retries exhausted: {summary}")
                    break
                record(model, "error", summary)
                break
            content = _content(response).strip()
            if not content:
                record(model, "empty", "empty response")
                break
            if validate is not None and not validate(content):
                record(model, "invalid_json", "response was not valid JSON")
                break
            served = getattr(response, "model", None)
            served_model = served if isinstance(served, str) and served else model
            provider = getattr(response, "provider", None)
            provider_name = provider if isinstance(provider, str) else ""
            usage = _usage_from_response(response)
            cost = usage.get("cost")
            cost_usd = float(cost) if isinstance(cost, (int, float)) and not isinstance(cost, bool) else None
            record(served_model, "ok")
            finalize(served_model)
            return Completion(text=content, model=served_model, attempts=attempts,
                              provider=provider_name, usage=usage, cost_usd=cost_usd,
                              cooldown_skips=cooldown_skips)
    fail(f"all certified free OpenRouter models failed after {len(attempts)} attempts")
    raise AssertionError("unreachable")
