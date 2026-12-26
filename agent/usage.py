"""Pure aggregation over usage telemetry rows (8KE-148). No DB or network access."""
import json
import re
from collections import defaultdict
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any, Mapping, Sequence, cast

INFERENCE_METHODS = ("platform_free", "byok", "local", "custom", "unknown")
AUTH_METHODS = ("google", "email", "unknown")
_ACCOUNT_EVENT_FIELDS = (
    "widget_generations", "transcript_answers",
    "video_analyses_started", "video_analyses_done", "video_analyses_failed",
    "frames_analyzed", "credits_spent", "cache_hits",
    "platform_429", "upstream_429", "cooldown_skips", "busy", "errors",
)


def sanitize_country(value: Any) -> str:
    if not isinstance(value, str):
        return "unknown"
    code = value.strip().upper()
    if not re.fullmatch(r"[A-Z]{2}", code) or code in ("XX", "ZZ"):
        return "unknown"
    return cast(str, code)


def country_from_headers(*values: Any) -> str:
    """X-Country-Code / CF-IPCountry as set by nginx/edge; only ISO-2 is kept, never raw IP."""
    for value in values:
        code = sanitize_country(value)
        if code != "unknown":
            return code
    return "unknown"


def auth_method_from_user(user: Mapping[str, Any]) -> str:
    if bool(user.get("is_anonymous")):
        return "anonymous"
    providers: list[str] = []
    app = user.get("app_metadata")
    if isinstance(app, Mapping):
        provider = app.get("provider")
        if isinstance(provider, str):
            providers.append(provider)
        listed = app.get("providers")
        if isinstance(listed, Sequence) and not isinstance(listed, (str, bytes)):
            providers.extend(item for item in listed if isinstance(item, str))
    top = user.get("provider")
    if isinstance(top, str):
        providers.append(top)
    identities = user.get("identities")
    if isinstance(identities, Sequence) and not isinstance(identities, (str, bytes)):
        for identity in identities:
            if isinstance(identity, Mapping):
                provider = identity.get("provider")
                if isinstance(provider, str):
                    providers.append(provider)
    for provider in providers:
        low = provider.lower()
        if low == "google":
            return "google"
        if low == "email":
            return "email"
        if low in ("anonymous", "anon"):
            return "anonymous"
    return "unknown"


def normalize_method(value: Any) -> str:
    if isinstance(value, str) and value in INFERENCE_METHODS:
        return value
    return "unknown"


def _day(value: Any) -> str:
    if isinstance(value, datetime):
        stamp = value.astimezone(timezone.utc) if value.tzinfo else value
        return stamp.strftime("%Y-%m-%d")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, str) and len(value) >= 10:
        return value[:10]
    return "unknown"


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float, Decimal)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return None
    return None


def _integer(value: Any) -> int:
    number = _number(value)
    return int(number) if number is not None else 0


def _attempts(value: Any) -> list[Mapping[str, Any]]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return []
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, Mapping)]


def _mapping(value: Any) -> Mapping[str, Any]:
    if isinstance(value, Mapping):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except ValueError:
            return {}
        return parsed if isinstance(parsed, Mapping) else {}
    return {}


def _day_rows(rows: Mapping[str, Any], key: str) -> list[Mapping[str, Any]]:
    raw = rows.get(key)
    if not isinstance(raw, list):
        return []
    return [item for item in raw if isinstance(item, Mapping)]


def _pct(values: list[float], p: int) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    idx = min(len(ordered) - 1, int(round((p / 100.0) * (len(ordered) - 1))))
    return round(ordered[idx], 1)


def percentiles(values: Sequence[float]) -> dict[str, float | None]:
    clean = [float(v) for v in values]
    return {
        "count": len(clean),
        "p50_ms": _pct(clean, 50),
        "p90_ms": _pct(clean, 90),
        "p99_ms": _pct(clean, 99),
    }


def _share(count: int, total: int) -> float:
    return round(count / total, 4) if total else 0.0


def _account_totals(handle: str) -> dict[str, Any]:
    return {"handle": handle, **{field: 0 for field in _ACCOUNT_EVENT_FIELDS}}


def _account_day() -> dict[str, int]:
    return {field: 0 for field in _ACCOUNT_EVENT_FIELDS}


def aggregate_usage(rows: Mapping[str, Any], days: int) -> dict[str, Any]:
    account_rows = _day_rows(rows, "accounts")
    event_rows = _day_rows(rows, "widget_events")
    ledger_rows = _day_rows(rows, "credit_ledger")
    balance_rows = _day_rows(rows, "balances")
    usage_rows = _day_rows(rows, "usage_events")

    accounts_by_day: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    account_methods: dict[str, int] = {method: 0 for method in AUTH_METHODS}
    for row in account_rows:
        method = str(row.get("method") or "unknown").lower()
        if method == "anonymous":
            continue
        if method not in account_methods:
            account_methods[method] = 0
        account_methods[method] += 1
        accounts_by_day[_day(row.get("day") or row.get("created_at"))][method] += 1
    new_accounts_by_day = [
        {"day": day, "count": sum(methods.values()), "methods": dict(sorted(methods.items()))}
        for day, methods in sorted(accounts_by_day.items())
    ]
    new_accounts_total = sum(account_methods.values())

    method_day: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    country_counts: dict[str, int] = defaultdict(int)
    acct_totals: dict[str, dict[str, Any]] = {}
    acct_days: dict[str, dict[str, dict[str, int]]] = defaultdict(dict)
    latency_overall: list[float] = []
    latency_by_method: dict[str, list[float]] = defaultdict(list)
    latency_by_model: dict[tuple[str, str], list[float]] = defaultdict(list)
    requested_models: dict[str, int] = defaultdict(int)
    served_models: dict[tuple[str, str], int] = defaultdict(int)
    providers: dict[str, int] = defaultdict(int)
    routing = {
        "attempts": 0, "fallback_attempts": 0, "fallback_events": 0,
        "upstream_429": 0, "platform_429": 0, "cooldown_skips": 0,
        "busy": 0, "errors": 0,
    }
    cost_total = 0.0
    costed_requests = 0
    nonzero_cost = 0
    free_nonzero = 0
    free_nonzero_total = 0.0
    cost_by_day: dict[str, dict[str, float | int]] = defaultdict(
        lambda: {"requests": 0, "costed_requests": 0, "total_usd": 0.0,
                 "nonzero_cost_requests": 0, "free_model_nonzero_cost_requests": 0})

    def account(handle: str) -> tuple[dict[str, Any], dict[str, dict[str, int]]]:
        if handle not in acct_totals:
            acct_totals[handle] = _account_totals(handle)
        return acct_totals[handle], acct_days[handle]

    def bump(handle: str, day: str, field: str, amount: int = 1) -> None:
        total, by_day = account(handle)
        total[field] += amount
        slot = by_day.setdefault(day, _account_day())
        slot[field] += amount

    for row in event_rows:
        handle = str(row.get("handle") or "unknown")
        day = _day(row.get("created_at"))
        kind = str(row.get("kind") or "unknown")
        method = normalize_method(row.get("inference_method"))
        country = sanitize_country(row.get("country_code"))
        requested_model = str(row.get("model") or "unknown")
        attempts = _attempts(row.get("model_attempts"))
        platform = sum(1 for item in attempts if item.get("status") == "platform_limit")
        upstream = sum(1 for item in attempts if item.get("status") == "upstream_429")
        cooldown = _integer(row.get("cooldown_skips"))
        error = row.get("error")
        has_error = isinstance(error, str) and bool(error.strip())
        busy = has_error and "busy" in str(error).lower()
        cache_hit = row.get("cache_hit") is True

        method_day[day][method] += 1
        country_counts[country] += 1

        if kind == "answer":
            bump(handle, day, "transcript_answers")
        elif kind in ("widget", "region", "capture"):
            bump(handle, day, "widget_generations")
        if cache_hit:
            bump(handle, day, "cache_hits")
        if platform:
            bump(handle, day, "platform_429", platform)
        if upstream:
            bump(handle, day, "upstream_429", upstream)
        if cooldown:
            bump(handle, day, "cooldown_skips", cooldown)
        if busy:
            bump(handle, day, "busy")
        if has_error:
            bump(handle, day, "errors")

        latency = _number(row.get("t_total_ms"))
        if latency is not None:
            latency_overall.append(latency)
            latency_by_method[method].append(latency)
            latency_by_model[(method, requested_model)].append(latency)

        requested_models[requested_model] += 1
        provider = str(row.get("provider") or "unknown")
        providers[provider] += 1
        final_model = row.get("final_model")
        if not isinstance(final_model, str) or not final_model:
            final_model = None if has_error else requested_model
        if final_model is not None:
            served_models[(final_model, provider)] += 1

        routing["attempts"] += len(attempts)
        if len(attempts) > 1:
            routing["fallback_events"] += 1
            routing["fallback_attempts"] += len(attempts) - 1
        routing["upstream_429"] += upstream
        routing["platform_429"] += platform
        routing["cooldown_skips"] += cooldown
        if busy:
            routing["busy"] += 1
        if has_error:
            routing["errors"] += 1

        cost_bucket = cost_by_day[day]
        cost_bucket["requests"] = int(cost_bucket["requests"]) + 1
        cost = _number(row.get("cost_usd"))
        if cost is not None:
            cost_bucket["costed_requests"] = int(cost_bucket["costed_requests"]) + 1
            cost_bucket["total_usd"] = float(cost_bucket["total_usd"]) + cost
            cost_total += cost
            costed_requests += 1
            if cost != 0:
                nonzero_cost += 1
                cost_bucket["nonzero_cost_requests"] = int(cost_bucket["nonzero_cost_requests"]) + 1
                if method == "platform_free":
                    free_nonzero += 1
                    free_nonzero_total += cost
                    cost_bucket["free_model_nonzero_cost_requests"] = (
                        int(cost_bucket["free_model_nonzero_cost_requests"]) + 1)

    ingest_durations: list[float] = []
    deploy_durations: list[float] = []
    deploy_failures = 0
    last_deploy: dict[str, Any] | None = None
    image_counts: dict[str, int] = defaultdict(int)
    image_durations: dict[str, list[float]] = defaultdict(list)
    image_sizes: dict[str, int] = {}
    image_last: dict[str, str] = {}
    for row in usage_rows:
        handle = str(row.get("handle") or "unknown")
        day = _day(row.get("created_at"))
        kind = str(row.get("kind") or "unknown")
        status = str(row.get("status") or "")
        country = sanitize_country(row.get("country_code"))
        country_counts[country] += 1
        if kind == "ingest_started":
            bump(handle, day, "video_analyses_started")
        elif kind == "ingest_done":
            duration = _number(row.get("duration_ms"))
            if duration is not None:
                ingest_durations.append(duration)
            if status == "ok":
                bump(handle, day, "video_analyses_done")
                frames = _integer(row.get("frames"))
                if frames:
                    bump(handle, day, "frames_analyzed", frames)
            else:
                bump(handle, day, "video_analyses_failed")
        elif kind == "deploy":
            duration = _number(row.get("duration_ms"))
            if duration is not None:
                deploy_durations.append(duration)
            if status != "ok":
                deploy_failures += 1
            meta = _mapping(row.get("metadata"))
            steps = meta.get("steps_ms")
            last_deploy = {
                "created_at": row.get("created_at"),
                "status": status or "unknown",
                "duration_ms": duration,
                "sha": meta.get("sha"),
                "branch": meta.get("branch"),
                "steps_ms": dict(steps) if isinstance(steps, Mapping) else {},
            }
        elif kind == "image_build":
            meta = _mapping(row.get("metadata"))
            image = str(meta.get("image") or "unknown")
            image_counts[image] += 1
            duration = _number(row.get("duration_ms"))
            if duration is not None:
                image_durations[image].append(duration)
            size = _number(meta.get("size_bytes"))
            if size is not None and size > 0:
                image_sizes[image] = int(size)
            created = row.get("created_at")
            if created is not None:
                image_last[image] = str(created)
        error = row.get("error")
        if isinstance(error, str) and error.strip():
            bump(handle, day, "errors")
            if "busy" in error.lower():
                bump(handle, day, "busy")

    for row in ledger_rows:
        handle = str(row.get("handle") or "unknown")
        day = _day(row.get("day") or row.get("created_at"))
        spent = _integer(row.get("credits_spent"))
        if spent:
            bump(handle, day, "credits_spent", spent)

    balances = {
        str(row.get("handle")): _integer(row.get("credits"))
        for row in balance_rows if row.get("handle")
    }
    per_account = []
    for handle, total in acct_totals.items():
        total["credits_remaining"] = balances.get(handle)
        total["by_day"] = [{"day": day, **values} for day, values in sorted(acct_days[handle].items())]
        per_account.append(total)
    per_account.sort(key=lambda item: (
        -int(item["widget_generations"]) - int(item["transcript_answers"])
        - int(item["video_analyses_started"]), str(item["handle"])))

    event_total = len(event_rows)
    method_mix = []
    for day in sorted(method_day):
        day_total = sum(method_day[day].values())
        for method in sorted(method_day[day], key=lambda m: (-method_day[day][m], m)):
            count = method_day[day][method]
            method_mix.append({"day": day, "method": method, "count": count,
                               "share": _share(count, day_total)})
    method_totals_counts: dict[str, int] = defaultdict(int)
    for day in method_day:
        for method, count in method_day[day].items():
            method_totals_counts[method] += count
    method_totals = [
        {"method": method, "count": count, "share": _share(count, event_total)}
        for method, count in sorted(method_totals_counts.items(),
                                    key=lambda item: (-item[1], item[0]))
    ]
    countries_total = sum(country_counts.values())
    countries = [
        {"country_code": code, "count": count, "share": _share(count, countries_total)}
        for code, count in sorted(country_counts.items(), key=lambda item: (-item[1], item[0]))
    ]

    by_method = [
        {"inference_method": method, **percentiles(values)}
        for method, values in sorted(latency_by_method.items())
    ]
    by_model = [
        {"model": model, "inference_method": method, **percentiles(values)}
        for (method, model), values in sorted(latency_by_model.items())
    ]
    latency = {
        "overall": percentiles(latency_overall),
        "by_method": by_method,
        "by_model": by_model,
        "ingest": percentiles(ingest_durations),
    }

    cost_days = [
        {
            "day": day,
            "requests": int(bucket["requests"]),
            "costed_requests": int(bucket["costed_requests"]),
            "total_usd": round(float(bucket["total_usd"]), 6),
            "avg_usd_per_request": round(
                float(bucket["total_usd"]) / max(1, int(bucket["costed_requests"])), 6),
            "nonzero_cost_requests": int(bucket["nonzero_cost_requests"]),
            "free_model_nonzero_cost_requests": int(bucket["free_model_nonzero_cost_requests"]),
        }
        for day, bucket in sorted(cost_by_day.items())
    ]
    alerts = []
    if free_nonzero:
        alerts.append({
            "code": "free_model_nonzero_cost",
            "severity": "high",
            "count": free_nonzero,
            "total_usd": round(free_nonzero_total, 6),
            "message": f"{free_nonzero} platform free-model request(s) reported nonzero cost",
        })

    ops_images = [
        {
            "image": image,
            "builds": image_counts[image],
            **percentiles(image_durations[image]),
            "size_bytes": image_sizes.get(image),
            "size_mb": (round(image_sizes[image] / 1048576, 1)
                        if image_sizes.get(image) is not None else None),
            "last_at": image_last.get(image),
        }
        for image in sorted(image_counts, key=lambda name: (-image_counts[name], name))
    ]
    return {
        "days": days,
        "new_accounts_total": new_accounts_total,
        "new_accounts_by_method": account_methods,
        "new_accounts_by_day": new_accounts_by_day,
        "new_accounts_note": (
            "Counted from learners.created_at for auth-* accounts, excluding anonymous sessions. "
            "Auth method comes from the Supabase user payload when seen; older/unseen accounts are unknown."
        ),
        "inference_method_mix": method_mix,
        "inference_method_totals": method_totals,
        "countries": countries,
        "per_account": per_account,
        "model_routing": {
            "requested_models": [
                {"model": model, "count": count}
                for model, count in sorted(requested_models.items(),
                                          key=lambda item: (-item[1], item[0]))
            ],
            "served_models": [
                {"final_model": model, "provider": provider, "count": count}
                for (model, provider), count in sorted(
                    served_models.items(), key=lambda item: (-item[1], item[0]))
            ],
            "providers": [
                {"provider": provider, "count": count}
                for provider, count in sorted(providers.items(),
                                             key=lambda item: (-item[1], item[0]))
            ],
            **routing,
        },
        "latency": latency,
        "cost": {
            "total_usd": round(cost_total, 6),
            "avg_usd_per_request": round(cost_total / max(1, costed_requests), 6),
            "requests": event_total,
            "costed_requests": costed_requests,
            "nonzero_cost_requests": nonzero_cost,
            "free_model_nonzero_cost_requests": free_nonzero,
            "by_day": cost_days,
        },
        "ops": {
            "deploys": {
                "failures": deploy_failures,
                **percentiles(deploy_durations),
                "last": last_deploy,
            },
            "image_builds": ops_images,
        },
        "alerts": alerts,
    }
