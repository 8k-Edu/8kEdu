"""Ask endpoint: selected transcript + user intent → widget spec.

Usage: uv run serve.py [--backend mlx|openai] [--port 8756]
POST /api/widget {"text": "...", "time": 1234.5, "ask": "let me play with the matrix"}
→ concept spec JSON (same shape the offline pipeline emits)
"""

import argparse
import base64
import hashlib
import html
import io
import ipaddress
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from collections import OrderedDict, deque
from pathlib import Path
from typing import Any, Mapping, NotRequired, Protocol, TypedDict, cast, override, runtime_checkable
from urllib.parse import urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

import uvicorn
from fastapi import FastAPI, Header, Query
from fastapi import Request as IncomingRequest  # urllib.request.Request is already `Request` here
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel
from cryptography.fernet import Fernet, InvalidToken

import urllib.error
import urllib.parse

try:
    from agent import db as _db
    _db.load_env()
except Exception:
    _db = None

import anki
import siwc
import transcripts
from agent import bf16, flags, free_models, health, video_page, widget_store
from agent.contracts import WidgetKind
from agent.redact import redact
from agent.subjects.language.detect import (
    SUBJECT_IMMERSION,
    SUBJECT_LESSON,
    detect_subject,
)
from agent.subjects.language.generate import generate_cards
from agent.subjects.language.media import clip_audio, nearest_frame as nearest_manifest_frame
from agent.video_meta import (
    ArtifactError,
    ArtifactInvalid,
    Cue,
    Frame,
    VideoMeta,
    load_cues,
    load_frames,
    load_video_meta,
    normalize_cues,
    write_cues,
)
from agent.usage import auth_method_from_user, country_from_headers, sanitize_country
from catalog import api as catalog_api

from analyze import (BACKEND_CHOICES, CLOUD_BACKENDS, AnthropicBackend, Genre, OpenAIBackend,
                     ResponsesBackend, compose_system, detect_genre, extract_json, make_backend,
                     opencode_configured, opencode_model_chain, openrouter_backend, platform_backend,
                     resolve_frame, valid)

_Frame = Frame
_Cue = Cue


class _ModelRow(TypedDict):
    id: str
    label: str
    loaded: bool


class _ByokProvider(TypedDict):
    id: str
    label: str
    prefix: str
    base_url: str
    default_model: str
    models: list[str]
    vision: bool
    docs: str
    auth: str
    discover: bool
    models_url: NotRequired[str]
    vision_only: NotRequired[bool]
    api: NotRequired[str]


class _Identity(TypedDict, total=False):
    handle: str
    email: str
    is_admin: bool
    is_anonymous: bool
    auth_method: str
    expires_at: float


class _SiwcSession(TypedDict, total=False):
    access_token: str
    refresh_token: str
    expires_at: float
    client_id: str
    models: list[str]
    model: str
    session_token: str
    email: str


class _SiwcTokens(TypedDict, total=False):
    access_token: str
    refresh_token: str
    expires_in: int
    id_token: str


class _PublicCloudCfg(TypedDict):
    configured: bool
    base_url: str
    model: str


class _ServerInfo(TypedDict):
    backend: str
    model: str
    mode: str
    cloud: NotRequired[bool]


class _VisionBackend(Protocol):
    model_name: str

    def ask(self, frame: Path, context: str, max_px: int | None = None,
            system: str | None = None) -> str: ...


@runtime_checkable
class _TextBackend(Protocol):
    def ask_text(self, prompt: str, system: str | None = None) -> str: ...


class _GenRequest(Protocol):
    text: str
    time: float
    ask: str
    video: str
    cloud: bool
    engine: str
    model: str


app = FastAPI()
app.add_middleware(GZipMiddleware, minimum_size=500)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
app.include_router(catalog_api.router)
app.include_router(catalog_api.quality_router)

DATA = Path("data")
DEFAULT_VIDEO = "kCc8FmEb1nY"  # the one lecture that ships under data/; the app opens here


def _safe_data_path(video: str, *parts: str) -> Path:
    base = os.path.realpath(DATA)
    target = os.path.realpath(os.path.join(base, video, *parts))
    if target.startswith(base + os.sep):
        return Path(target)
    raise ValueError("path escapes the data directory")


_BLOCKED_NETWORKS = tuple(ipaddress.ip_network(net) for net in (
    "169.254.0.0/16",
    "100.100.100.200/32",
    "192.0.0.192/32",
    "fd00:ec2::254/128",
    "::ffff:169.254.0.0/112",
    "::ffff:100.100.100.200/128",
))
_BLOCKED_HOSTNAMES = frozenset({
    "metadata.google.internal", "metadata.goog", "metadata", "instance-data",
})
# CodeQL only clears the outbound-URL sink when a regex restriction guard validates the
# URL value itself; _validate_remote_url does the semantic checks, this is the shape guard.
_URL_SHAPE = re.compile(r"https?://\S+")


def _blocked_address(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if address.is_link_local or address.is_unspecified or address.is_multicast:
        return True
    if any(address in network for network in _BLOCKED_NETWORKS):
        return True
    if isinstance(address, ipaddress.IPv6Address):
        embedded = [address.ipv4_mapped, address.sixtofour]
        if address.teredo is not None:
            embedded.extend(address.teredo)
        if any(item is not None and _blocked_address(item) for item in embedded):
            return True
    return False


def _resolve_host_ips(host: str, port: int) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        raw = [str(info[4][0]) for info in infos]
    except OSError:
        raw = [socket.gethostbyname(host)]
    addresses: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = []
    for value in raw:
        try:
            addresses.append(ipaddress.ip_address(value.split("%", 1)[0]))
        except ValueError:
            continue
    if not addresses:
        raise ValueError("host did not resolve to an IP address")
    return addresses


def _validate_remote_url(url: str) -> str:
    """Refuse non-http and link-local/metadata targets; localhost and LAN endpoints stay allowed."""
    if not url or "\r" in url or "\n" in url:
        raise ValueError("invalid URL")
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("URL must use http:// or https://")
    if parsed.username not in (None, "") or parsed.password not in (None, ""):
        raise ValueError("URL credentials are not allowed")
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host or host in _BLOCKED_HOSTNAMES:
        raise ValueError("blocked host")
    try:
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except ValueError as error:
        raise ValueError("invalid port") from error
    try:
        literal = ipaddress.ip_address(host.split("%", 1)[0])
        addresses: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = [literal]
    except ValueError:
        addresses = _resolve_host_ips(host, port)
    if any(_blocked_address(address) for address in addresses):
        raise ValueError("blocked address")
    return url


class _SafeRedirectHandler(HTTPRedirectHandler):
    @override
    def redirect_request(self, req: Request, fp: Any, code: int, msg: str,
                         headers: Any, newurl: str) -> Request | None:
        _validate_remote_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_SAFE_OPENER = build_opener(_SafeRedirectHandler())


def urlopen(request: Request, timeout: float | None = None) -> Any:
    _validate_remote_url(request.full_url)
    return _SAFE_OPENER.open(request, timeout=timeout)


PROMPT_VERSION = "v3"  # bump when SYSTEM/prompt changes → new cache keys, no stale serves
WIDGET_MAX_PX = int(os.environ.get("KEDU_MAX_PX", "768"))
_frames_cache: dict[str, list[Frame]] = {}
backend: _VisionBackend | None = None  # set in main()
info: _ServerInfo = {"backend": "?", "model": "?", "mode": "?"}
# handle -> {provider: key}. Never logged or returned by any endpoint — only which providers
# are held. Persisted encrypted under _BYOK_FILE when KEDU_BYOK_SECRET is configured.
_byok_keys: dict[str, dict[str, str]] = {}
_byok_lock = threading.Lock()
_BYOK_FILE = DATA / ".provider_keys.json"
# handle -> {source, engine, model}. The dashboard and extension are two faces of the same
# local server, so the choice belongs here rather than in either surface's own storage.
_prefs: dict[str, dict[str, str]] = {}
PREF_FIELDS = ("source", "engine", "model")
_PREFS_FILE = DATA / ".prefs.json"

BYOK_PROVIDERS: dict[str, _ByokProvider] = {
    "openai": {"id": "openai", "label": "OpenAI", "prefix": "sk-",
               "base_url": "https://api.openai.com/v1", "default_model": "gpt-5",
               "models": ["gpt-5"], "vision": True,
               "docs": "https://platform.openai.com/api-keys", "auth": "bearer", "discover": True},
    "gemini": {"id": "gemini", "label": "Google Gemini", "prefix": "",
               "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
               "default_model": "gemini-helium", "models": ["gemini-helium"],
               "vision": True, "docs": "https://aistudio.google.com/app/apikey",
               "auth": "bearer", "discover": True},
    "openrouter": {"id": "openrouter", "label": "OpenRouter", "prefix": "sk-or-",
                   "base_url": "https://openrouter.ai/api/v1",
                   "default_model": free_models.primary_model(),
                   "models": free_models.configured_chain(), "vision": True,
                   "docs": "https://openrouter.ai/keys", "auth": "bearer", "discover": True},
    "opencode": {"id": "opencode", "label": "OpenCode Console", "prefix": "",
                 "base_url": "https://opencode.ai/inference/openai/v1",
                 "models_url": "https://opencode.ai/inference/v1/models",
                 # OpenCode's free tier is for its own client; a raw Console key needs a paid
                 # model. DeepSeek V4.1 Flash is open-weight and accepts images.
                 "default_model": "deepseek-v4.1-flash",
                 "models": ["deepseek-v4.1-flash", "qwen3.8-flash", "glm-5.3-flash"],
                 "vision": True, "docs": "https://opencode.ai/console",
                 "auth": "bearer", "discover": True, "vision_only": True},
    # Native Messages API, not the OpenAI-compatible testing shim — see analyze.AnthropicBackend.
    "anthropic": {"id": "anthropic", "label": "Anthropic", "prefix": "sk-ant-",
                  "base_url": "https://api.anthropic.com/v1", "default_model": "claude-sonnet-4-6",
                  "models": ["claude-sonnet-4-6"], "vision": True,
                  "docs": "https://console.anthropic.com/settings/keys",
                  "auth": "x-api-key", "discover": False, "api": "anthropic"},
    "groq": {"id": "groq", "label": "Groq", "prefix": "gsk_",
             "base_url": "https://api.groq.com/openai/v1",
             "default_model": "meta-llama/llama-4-scout-17b-16e-instruct",
             "models": ["meta-llama/llama-4-scout-17b-16e-instruct"], "vision": True,
             "docs": "https://console.groq.com/keys", "auth": "bearer", "discover": True},
    "xai": {"id": "xai", "label": "xAI", "prefix": "xai-",
            "base_url": "https://api.x.ai/v1", "default_model": "grok-4",
            "models": ["grok-4"], "vision": True,
            "docs": "https://console.x.ai", "auth": "bearer", "discover": True},
    "deepseek": {"id": "deepseek", "label": "DeepSeek", "prefix": "sk-",
                 "base_url": "https://api.deepseek.com/v1", "default_model": "deepseek-chat",
                 "models": ["deepseek-chat"], "vision": False,
                 "docs": "https://platform.deepseek.com/api_keys",
                 "auth": "bearer", "discover": True},
    "mistral": {"id": "mistral", "label": "Mistral", "prefix": "",
                "base_url": "https://api.mistral.ai/v1", "default_model": "mistral-large-latest",
                "models": ["mistral-large-latest"], "vision": False,
                "docs": "https://console.mistral.ai/api-keys",
                "auth": "bearer", "discover": True},
    "together": {"id": "together", "label": "Together", "prefix": "",
                 "base_url": "https://api.together.xyz/v1",
                 "default_model": "Qwen/Qwen2.5-VL-72B-Instruct",
                 "models": ["Qwen/Qwen2.5-VL-72B-Instruct"], "vision": True,
                 "docs": "https://api.together.ai/settings/api-keys",
                 "auth": "bearer", "discover": True},
    "fireworks": {"id": "fireworks", "label": "Fireworks", "prefix": "",
                  "base_url": "https://api.fireworks.ai/inference/v1",
                  "default_model": "accounts/fireworks/models/llama-v3p3-70b-instruct",
                  "models": ["accounts/fireworks/models/llama-v3p3-70b-instruct"],
                  "vision": False, "docs": "https://fireworks.ai/account/api-keys",
                  "auth": "bearer", "discover": True},
    "cerebras": {"id": "cerebras", "label": "Cerebras", "prefix": "csk-",
                 "base_url": "https://api.cerebras.ai/v1", "default_model": "llama-3.3-70b",
                 "models": ["llama-3.3-70b"], "vision": False,
                 "docs": "https://cloud.cerebras.ai",
                 "auth": "bearer", "discover": True},
    "perplexity": {"id": "perplexity", "label": "Perplexity", "prefix": "pplx-",
                   "base_url": "https://api.perplexity.ai", "default_model": "sonar",
                   "models": ["sonar"], "vision": False,
                   "docs": "https://www.perplexity.ai/settings/api",
                   "auth": "bearer", "discover": False},
    "ollama": {"id": "ollama", "label": "Ollama", "prefix": "",
               "base_url": "http://localhost:11434/v1", "default_model": "llama3.2-vision",
               "models": ["llama3.2-vision"], "vision": True,
               "docs": "https://ollama.com/library", "auth": "none", "discover": True},
    "lmstudio": {"id": "lmstudio", "label": "LM Studio", "prefix": "",
                 "base_url": "http://localhost:1234/v1", "default_model": "local-model",
                 "models": ["local-model"], "vision": False,
                 "docs": "https://lmstudio.ai/docs/app/api",
                 "auth": "none", "discover": True},
}


_byok_models: dict[str, dict[str, str]] = {}
_byok_models_cache: dict[tuple[str, str], tuple[float, list[str]]] = {}
BYOK_MODELS_TTL = 60
# OpenCode's catalogue changes rarely; a 12h cache keeps the picker stable without hitting
# their API every time. Everything else stays at a minute.
OPENCODE_MODELS_TTL = 12 * 3600


def _keys_for(handle: str) -> dict[str, str]:
    with _byok_lock:
        return dict(_byok_keys.get(handle) or {})


def _byok_fernet() -> Fernet | None:
    """Single dedicated key (KEDU_BYOK_SECRET, >=32 chars); missing/short means memory-only."""
    secret = (os.environ.get("KEDU_BYOK_SECRET") or "").strip()
    if len(secret) < 32:
        return None
    digest = hashlib.sha256(secret.encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def _persist_byok_keys_locked() -> None:
    fernet = _byok_fernet()
    if fernet is None:
        return
    payload: dict[str, dict[str, str]] = {}
    for handle, providers in _byok_keys.items():
        tokens = {provider: fernet.encrypt(key.encode("utf-8")).decode("ascii")
                  for provider, key in providers.items() if key}
        if tokens:
            payload[handle] = tokens
    try:
        _BYOK_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = _BYOK_FILE.with_name(_BYOK_FILE.name + ".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as fh:
            fh.write(json.dumps(payload))
        os.chmod(tmp, 0o600)
        os.replace(tmp, _BYOK_FILE)
        os.chmod(_BYOK_FILE, 0o600)
    except OSError:
        pass


def _load_byok_keys() -> None:
    fernet = _byok_fernet()
    if fernet is None:
        return
    try:
        raw: object = json.loads(_BYOK_FILE.read_text())
    except (OSError, ValueError):
        return
    if not isinstance(raw, dict):
        return
    loaded: dict[str, dict[str, str]] = {}
    for handle, providers in raw.items():
        if not isinstance(handle, str) or not isinstance(providers, dict):
            continue
        held: dict[str, str] = {}
        for provider, token in providers.items():
            if not isinstance(provider, str) or not isinstance(token, str):
                continue
            try:
                key = fernet.decrypt(token.encode("ascii")).decode("utf-8")
            except (InvalidToken, ValueError):
                continue
            if key:
                held[provider] = key
        if held:
            loaded[handle] = held
    with _byok_lock:
        for handle, providers in loaded.items():
            _byok_keys.setdefault(handle, {}).update(providers)
    try:
        os.chmod(_BYOK_FILE, 0o600)
    except OSError:
        pass


def _store_key(handle: str, provider: str, key: str) -> None:
    """An empty key clears that provider. Persisted encrypted when KEDU_BYOK_SECRET is set;
    without it, keys last only for the process."""
    with _byok_lock:
        held = _byok_keys.setdefault(handle, {})
        if key:
            held[provider] = key
        else:
            held.pop(provider, None)
        if not held:
            _byok_keys.pop(handle, None)
        _persist_byok_keys_locked()


_load_byok_keys()


def _persist_prefs_locked() -> None:
    try:
        _PREFS_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = _PREFS_FILE.with_name(_PREFS_FILE.name + ".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as fh:
            fh.write(json.dumps(_prefs))
        os.chmod(tmp, 0o600)
        os.replace(tmp, _PREFS_FILE)
        os.chmod(_PREFS_FILE, 0o600)
    except OSError:
        pass


def _load_prefs() -> None:
    try:
        raw: object = json.loads(_PREFS_FILE.read_text())
    except (OSError, ValueError):
        return
    if not isinstance(raw, dict):
        return
    loaded: dict[str, dict[str, str]] = {}
    for handle, prefs in raw.items():
        if not isinstance(handle, str) or not isinstance(prefs, dict):
            continue
        held = {field: value for field in PREF_FIELDS
                if isinstance(value := prefs.get(field), str)}
        if held:
            loaded[handle] = held
    with _byok_lock:
        for handle, prefs in loaded.items():
            _prefs.setdefault(handle, {}).update(prefs)
    try:
        os.chmod(_PREFS_FILE, 0o600)
    except OSError:
        pass


_load_prefs()


def _env_positive_int(name: str, default: int) -> int:
    try:
        return max(1, int(os.environ.get(name, default)))
    except (TypeError, ValueError):
        return default


class _WindowLimiter:
    """At most `limit` events per identity per `window` seconds. Memory-only: the limit is
    abuse control, not a quota, and a restart is a clean slate."""

    def __init__(self, limit: int, window: float, max_identities: int = 10_000):
        self.limit = max(1, int(limit))
        self.window = max(1.0, float(window))
        self._max_identities = max(1, int(max_identities))
        self._events: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def hit(self, identity: str) -> int | None:
        """Record one event; return seconds to wait when the identity is over the limit."""
        now = time.monotonic()
        cutoff = now - self.window
        with self._lock:
            events = self._events.get(identity)
            if events is None:
                if len(self._events) >= self._max_identities:
                    self._sweep(cutoff)
                events = self._events.setdefault(identity, deque())
            while events and events[0] <= cutoff:
                events.popleft()
            if len(events) >= self.limit:
                return max(1, int(events[0] + self.window - now) + 1)
            events.append(now)
            return None

    def _sweep(self, cutoff: float) -> None:
        for identity, events in list(self._events.items()):
            while events and events[0] <= cutoff:
                events.popleft()
            if not events:
                del self._events[identity]
        if len(self._events) >= self._max_identities:
            self._events.pop(next(iter(self._events)))


BYOK_KEY_LIMIT = _env_positive_int("KEDU_BYOK_KEY_LIMIT", 20)
BYOK_KEY_WINDOW = _env_positive_int("KEDU_BYOK_KEY_WINDOW", 600)
BYOK_ANALYSIS_LIMIT = _env_positive_int("KEDU_BYOK_ANALYSIS_LIMIT", 60)
BYOK_ANALYSIS_WINDOW = _env_positive_int("KEDU_BYOK_ANALYSIS_WINDOW", 600)

_byok_key_limiter = _WindowLimiter(BYOK_KEY_LIMIT, BYOK_KEY_WINDOW)
_byok_analysis_limiter = _WindowLimiter(BYOK_ANALYSIS_LIMIT, BYOK_ANALYSIS_WINDOW)


def _too_many(retry_after: int, what: str) -> JSONResponse:
    return JSONResponse(
        status_code=429,
        content={"ok": False, "error": f"too many {what} — try again in {retry_after}s",
                 "retry_after": retry_after},
        headers={"Retry-After": str(retry_after)},
    )


def _redacted_error(error: Exception, handle: str, limit: int | None = None) -> str:
    """An upstream error can quote the credential it rejected. Replace the exact held key
    before the generic patterns, which cannot know a provider's arbitrary key format."""
    text = str(error)
    for key in _keys_for(handle).values():
        if key:
            text = text.replace(key, "[redacted]")
    return redact(text, limit)

_auth_cache: dict[str, _Identity] = {}
_auth_lock = threading.Lock()
_AUTH_TTL_MAX = 300  # recheck with Supabase at least this often, whatever the JWT claims

_CLOUD_CFG_FILE = DATA / ".cloud_endpoint.json"
_cloud_cfg_lock = threading.Lock()
_cloud_cfg: dict[str, str] = {}


def _cloud_env_key() -> str:
    return os.environ.get("KEDU_CLOUD_API_KEY", "").strip()


def _persist_cloud_cfg(base_url: str, model: str) -> None:
    """Persist only the non-secret endpoint fields; the API key stays in memory or the env."""
    payload = {"base_url": base_url, "model": model} if base_url else {}
    try:
        _CLOUD_CFG_FILE.write_text(json.dumps(payload))
        os.chmod(_CLOUD_CFG_FILE, 0o600)
    except OSError:
        pass


def _load_cloud_cfg() -> None:
    """Load the admin endpoint, reading any API key only from KEDU_CLOUD_API_KEY."""
    global _cloud_cfg
    try:
        raw_text = _CLOUD_CFG_FILE.read_text()
        raw: object = json.loads(raw_text)
    except (OSError, ValueError):
        raw = None
    if isinstance(raw, dict):
        base_raw = raw.get("base_url", "")
        model_raw = raw.get("model", "")
        base_url = base_raw if isinstance(base_raw, str) else ""
        model = model_raw if isinstance(model_raw, str) else ""
        _cloud_cfg = {"base_url": base_url, "model": model, "api_key": _cloud_env_key()}
        if "api_key" in raw:
            _persist_cloud_cfg(base_url, model)
    else:
        _cloud_cfg = {}
    try:
        os.chmod(_CLOUD_CFG_FILE, 0o600)
    except OSError:
        pass


_load_cloud_cfg()


def _public_cloud_cfg() -> _PublicCloudCfg:
    """What the UI may see — endpoint + model, never the key."""
    with _cloud_cfg_lock:
        cfg = dict(_cloud_cfg)
    return {"configured": bool(cfg.get("base_url")),
            "base_url": redact(cfg.get("base_url", "")), "model": cfg.get("model", "")}


# --- Sign in with ChatGPT (BYOS) -----------------------------------------------------------
# A learner spends their own ChatGPT plan instead of anyone's API credits. The OAuth has to
# live here rather than in the extension: the redirect must be HTTP loopback on 127.0.0.1,
# and chrome.identity can only redirect to chromiumapp.org. See siwc.py.
_SIWC_FILE = DATA / ".siwc.json"
_siwc_lock = threading.Lock()
_siwc_refresh_lock = threading.Lock()  # a rotated refresh token makes a concurrent second refresh fail
_siwc_session: _SiwcSession = {}   # tokens — memory only
_siwc_pending: dict[str, object] = {}   # the one in-flight sign-in

def _siwc_enabled() -> bool:
    # Off unless explicitly opted in: a tunnelled server would hand one plan to everyone who
    # can reach it, and the loopback redirect cannot complete off-machine anyway.
    return os.environ.get("KEDU_SIWC", "0") == "1"


BYO_ENABLED = os.environ.get("KEDU_BYO", "1") != "0"
BYO_LOCAL_ORIGINS = {f"http://{host}:{port}"
                      for host in ("localhost", "127.0.0.1")
                      for port in ("5173", "5174", "8756")}


def _byo_origin_ok(origin: str | None) -> bool:
    """CORS here is allow_origins=["*"], so without this any page the learner happens to be
    visiting could drive their paid plan. An installed extension is already trusted code;
    an arbitrary web origin is not. A missing Origin is a non-browser caller (curl, tests),
    which a hostile page cannot forge.
    """
    if origin is None or not origin:
        return True
    return origin.startswith("chrome-extension://") or origin in BYO_LOCAL_ORIGINS


LOCAL_HANDLE = "_this-machine"


def _byo_handle(authorization: str | None, origin: str | None) -> str:
    """Who owns a bring-your-own credential. An 8kEdu account when there is one, otherwise the
    person at this machine — requiring a sign-up before you may use your own key or your own
    subscription is the double sign-in this is meant to remove. The Origin check is what
    stands in for the account, so it is not optional on this path.
    """
    try:
        return _authenticated_handle(authorization)
    except CloudUnavailable:
        if BYO_ENABLED and _byo_origin_ok(origin):
            return LOCAL_HANDLE
        # Not "cloud requires signing in": nothing here is the metered cloud, and naming the
        # wrong cause is what made the earlier gate messages so confusing.
        raise CloudUnavailable(
            "this page may not use the credentials held by your local 8kEdu server") from None


def _safe_return_to(url: str) -> str:
    """Where the browser may be sent after sign-in. The loopback listener will redirect to
    whatever this returns, so an unchecked value here is an open redirect — only origins this
    server already trusts are allowed, and anything else falls back to nothing."""
    if not url:
        return ""
    try:
        parsed = urllib.parse.urlsplit(url)
    except ValueError:
        return ""
    origin = f"{parsed.scheme}://{parsed.netloc}"
    allowed = BYO_LOCAL_ORIGINS | {"https://8kedu.com"}
    return url if parsed.scheme in ("http", "https") and origin in allowed else ""


def _siwc_registration() -> dict[str, str]:
    """client_id and ext_agent_host_id identify this install, not the learner — no secret."""
    try:
        return cast(dict[str, str], json.loads(_SIWC_FILE.read_text()))
    except (OSError, ValueError):
        return {}


def _siwc_save_registration(host_id: str, client_id: str) -> None:
    try:
        _SIWC_FILE.parent.mkdir(parents=True, exist_ok=True)
        _SIWC_FILE.write_text(json.dumps({"ext_agent_host_id": host_id, "client_id": client_id}))
    except OSError:
        pass  # a read-only data dir only costs a re-registration next time


def _siwc_token() -> str:
    """Current access token, refreshed once if it is about to expire. Raises rather than
    returning a stale token so a failed refresh surfaces as signed-out, not as a 401."""
    global _siwc_session
    with _siwc_lock:
        session = _siwc_session.copy()
    if not session.get("access_token", ""):
        raise CloudUnavailable("not signed in to ChatGPT")
    if session.get("expires_at", 0) > time.time() + 60:
        return session["access_token"]
    if not session.get("refresh_token", ""):
        return session["access_token"]
    with _siwc_refresh_lock:
        with _siwc_lock:  # another caller may have refreshed while we waited
            current = _siwc_session.copy()
        if not current.get("access_token", ""):
            raise CloudUnavailable("not signed in to ChatGPT")
        if current.get("expires_at", 0) > time.time() + 60:
            return current["access_token"]
        try:
            fresh = cast(_SiwcTokens, siwc.refresh(current["refresh_token"], current["client_id"]))
        except siwc.SiwcError as error:
            with _siwc_lock:
                _siwc_session = {}
            raise CloudUnavailable("ChatGPT sign-in expired — sign in again") from None
        _siwc_remember(fresh, current["client_id"])
        return fresh["access_token"]


def _siwc_sign_in(tokens: _SiwcTokens) -> str:
    """Mint an 8kEdu session from the ChatGPT identity and return its bearer token.

    The role still comes from the server's own allowlists — a claim inside the id_token never
    grants anything, exactly as with a Supabase sign-in.
    """
    claims = cast(dict[str, object], siwc.claims_of(tokens.get("id_token", "")))
    subject_value = claims.get("sub")
    subject = subject_value if isinstance(subject_value, str) and subject_value else "unknown"
    email_value = claims.get("email")
    email = email_value.lower() if isinstance(email_value, str) else ""
    token = "kedu-chatgpt-" + secrets.token_urlsafe(24)
    identity: _Identity = {"handle": f"auth-chatgpt-{subject}", "email": email,
                           "is_admin": _on_the_list(email, "KEDU_ADMINS"),
                           "expires_at": time.time() + 30 * 24 * 3600}
    with _auth_lock:
        _auth_cache[token] = identity
    with _siwc_lock:
        _siwc_session["session_token"] = token
        _siwc_session["email"] = email
    return token


def _siwc_remember(tokens: _SiwcTokens, client_id: str) -> None:
    with _siwc_lock:
        _siwc_session.update({
            "access_token": tokens["access_token"],
            "refresh_token": tokens.get("refresh_token", _siwc_session.get("refresh_token", "")),
            "expires_at": time.time() + float(tokens.get("expires_in", 3600)),
            "client_id": client_id,
        })


def _siwc_models() -> list[str]:
    """Cached for the session: /api/engines and /api/siwc/status are both polled, and neither
    should mean a round trip to OpenAI."""
    with _siwc_lock:
        cached = _siwc_session.get("models")
    if cached is not None:
        return cached
    try:
        models: list[str] = []
        for row in siwc.list_models(_siwc_token()):
            slug = row.get("slug") or row.get("id")
            if isinstance(slug, str) and slug:
                models.append(slug)
    except Exception:  # noqa: BLE001 - a picker with no list is better than a broken page
        return []
    with _siwc_lock:
        _siwc_session["models"] = models
    return models


def _siwc_default_model(models: list[str]) -> str:
    """Prefer the slug measured to actually read a lecture frame — a model that accepts the
    image but misreads it is the worst way this fails."""
    if siwc.VISION_DEFAULT in models or not models:
        return siwc.VISION_DEFAULT
    return models[0]


def _siwc_await_callback(challenge: dict[str, str], host_id: str, issued: str | None,
                         return_to: str = "") -> None:
    """Runs while the learner authorizes in their browser; the extension polls /status."""
    try:
        back = siwc.capture_callback(redirect_to=return_to or None)
        error = back.get("error")
        if error is not None and error:
            raise siwc.SiwcError(f"{error} {back.get('error_description', '')}".strip())
        if back.get("state") != challenge["state"]:
            raise siwc.SiwcError("state mismatch — refusing the callback")
        client_value = back.get("client_id")
        client_id = client_value if isinstance(client_value, str) and client_value else issued
        if client_id is None or client_id == "":
            raise siwc.SiwcError("registration incomplete: no client_id returned")
        tokens = cast(_SiwcTokens, siwc.exchange(back["code"], challenge, client_id))
        _siwc_save_registration(host_id, client_id)
        _siwc_remember(tokens, client_id)
        _siwc_sign_in(tokens)
        with _siwc_lock:
            _siwc_pending.clear()
    except Exception as error:  # noqa: BLE001 - reported through /status, never raised here
        with _siwc_lock:
            _siwc_pending.clear()
            _siwc_pending["error"] = redact(error, 300)


class SiwcStartReq(BaseModel):
    return_to: str = ""


@app.post("/api/siwc/start")
def siwc_start(req: SiwcStartReq | None = None, origin: str | None = Header(default=None)):
    """Begin the loopback OAuth and hand back the URL for the extension to open."""
    if not _siwc_enabled():
        return {"ok": False, "error": "ChatGPT sign-in is off on this server (set KEDU_SIWC=1 to enable)"}
    if not _byo_origin_ok(origin):
        return {"ok": False, "error": "refused: this page may not start a ChatGPT sign-in"}
    with _siwc_lock:
        live = _siwc_pending.copy()
    # The listener we started is itself holding 1455, so a learner who abandoned the auth tab
    # and clicked again must get that sign-in back rather than "port busy" for five minutes.
    if live.get("url") and not live.get("error"):
        return {"ok": True, "url": live["url"], "resumed": True}
    if not siwc.port_is_free():
        return {"ok": False, "error": f"port {siwc.PORT} is busy — close whatever holds it"}

    registration = _siwc_registration()
    host_id = registration.get("ext_agent_host_id") or siwc.new_host_id()
    issued = registration.get("client_id")
    challenge = siwc.new_challenge()
    url = siwc.authorize_url(challenge, host_id, issued)
    return_to = _safe_return_to((req.return_to if req else "") or "")
    with _siwc_lock:
        _siwc_pending.clear()
        _siwc_pending.update({"started_at": time.time(), "url": url})
    threading.Thread(target=_siwc_await_callback, args=(challenge, host_id, issued, return_to),
                     daemon=True).start()
    return {"ok": True, "url": url}


@app.get("/api/siwc/status")
def siwc_status(origin: str | None = Header(default=None)):
    """Whether this machine holds a ChatGPT session — never the token itself."""
    if not _siwc_enabled():
        return {"enabled": False, "signed_in": False}
    if not _byo_origin_ok(origin):
        return {"enabled": False, "signed_in": False, "error": "refused"}
    with _siwc_lock:
        signed_in = bool(_siwc_session.get("access_token"))
        pending = _siwc_pending.copy()
        chosen = _siwc_session.get("model", "")
    out: dict[str, object] = {"enabled": True, "signed_in": signed_in,
                              "pending": bool(pending.get("started_at")) and not pending.get("error"),
                              "error": pending.get("error", "")}
    if signed_in:
        with _siwc_lock:
            # Only to a trusted origin: this is a bearer token for the 8kEdu account.
            out["token"] = _siwc_session.get("session_token", "")
            out["email"] = _siwc_session.get("email", "")
    if signed_in:
        models = _siwc_models()
        out["models"] = models
        out["model"] = chosen or _siwc_default_model(models)
    return out


class SiwcModelReq(BaseModel):
    model: str = ""


@app.post("/api/siwc/model")
def siwc_model(req: SiwcModelReq, origin: str | None = Header(default=None)):
    if not _byo_origin_ok(origin):
        return {"ok": False, "error": "refused"}
    with _siwc_lock:
        if not _siwc_session.get("access_token", ""):
            return {"ok": False, "error": "not signed in to ChatGPT"}
        _siwc_session["model"] = req.model
    return {"ok": True, "model": req.model}


@app.post("/api/siwc/signout")
def siwc_signout(origin: str | None = Header(default=None)):
    global _siwc_session
    if not _byo_origin_ok(origin):
        return {"ok": False, "error": "refused"}
    with _siwc_lock:
        _siwc_session = {}
        _siwc_pending.clear()
    return {"ok": True}


def _handle() -> str:
    return os.environ.get("AGENT_HANDLE", "demo")


def _token_expiry(token: str) -> float:
    """`exp` out of the JWT payload, capped so a long-lived token still gets rechecked.
    No signature check needed — Supabase already vouched for the token; this only bounds
    how long we trust our own cache after a sign-out or a deleted account."""
    ceiling = time.time() + _AUTH_TTL_MAX
    try:
        payload = token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        return min(float(claims["exp"]), ceiling)
    except Exception:
        return ceiling


def _identify(authorization: str | None) -> _Identity:
    """{handle, email} for a verified Supabase session. Raises CloudUnavailable otherwise."""
    # Handlers called directly in tests still hold FastAPI's unresolved Header default here.
    if not isinstance(authorization, str) or not authorization.startswith("Bearer "):
        raise CloudUnavailable("cloud requires signing in")
    token = authorization.removeprefix("Bearer ").strip()
    with _auth_lock:
        cached = _auth_cache.get(token)
    if cached is not None and cached["expires_at"] > time.time():
        return cached
    base_url = os.environ.get("SUPABASE_URL", "").rstrip("/")
    publishable_key = os.environ.get("SUPABASE_PUBLISHABLE_KEY", "")
    if not base_url or not publishable_key:
        raise CloudUnavailable("cloud identity is not configured")
    request = Request(
        f"{base_url}/auth/v1/user",
        headers={"apikey": publishable_key, "Authorization": f"Bearer {token}"},
    )
    try:
        with urlopen(request, timeout=10) as response:
            user = cast(dict[str, object], json.loads(response.read()))
    except Exception as error:
        with _auth_lock:
            _auth_cache.pop(token, None)
        raise CloudUnavailable("session expired — sign in again") from error
    email_value = user.get("email")
    email = email_value.lower() if isinstance(email_value, str) else ""
    method = auth_method_from_user(user)
    identity: _Identity = {"handle": f"auth-{user.get('id')}", "email": email,
                           "is_admin": _on_the_list(email, "KEDU_ADMINS"),
                           "is_anonymous": bool(user.get("is_anonymous")),
                           "auth_method": method,
                           "expires_at": _token_expiry(token)}
    with _auth_lock:
        _auth_cache[token] = identity
    _remember_auth_method(identity["handle"], method)
    return identity


def _authenticated_handle(authorization: str | None) -> str:
    return _identify(authorization)["handle"]


def _is_guest_session(authorization: str | None) -> bool:
    """Whether the session _identify last vouched for is an anonymous Supabase one. Reads the
    cache rather than asking Supabase again: every caller has just authenticated."""
    if not isinstance(authorization, str):
        return False
    with _auth_lock:
        cached = _auth_cache.get(authorization.removeprefix("Bearer ").strip())
    return bool(cached and cached.get("is_anonymous"))


def _paying_handle(authorization: str | None, what: str) -> str:
    """The account a metered call is charged to. Anonymous sessions are refused: anyone can mint
    unlimited ones with the publishable key, and each would arrive with fresh credits and quota."""
    try:
        handle = _authenticated_handle(authorization)
    except CloudUnavailable:
        raise CloudUnavailable(f"{what} needs you to sign in", account=True) from None
    if _is_guest_session(authorization):
        raise CloudUnavailable(f"{what} needs a signed-in account, not a guest session",
                               account=True)
    return handle


_auth_methods_recorded: set[str] = set()


def _remember_auth_method(handle: str, method: str) -> None:
    if not handle or method not in ("google", "email", "anonymous") or _db is None:
        return
    key = f"{handle}:{method}"
    with _auth_lock:
        if key in _auth_methods_recorded:
            return
        _auth_methods_recorded.add(key)
    record = getattr(_db, "record_auth_method", None)
    if callable(record):
        try:
            record(handle, method)
        except Exception:  # noqa: BLE001 - telemetry never blocks sign-in
            pass


def _record_attempts(ev: dict[str, object], use: object) -> None:
    attempts = getattr(use, "last_attempts", None)
    if isinstance(attempts, list) and attempts:
        ev["model_attempts"] = [dict(item) for item in attempts if isinstance(item, dict)]
    final = getattr(use, "final_model", "")
    if isinstance(final, str) and final:
        ev["final_model"] = final
    provider = getattr(use, "last_provider", "")
    if isinstance(provider, str) and provider:
        ev["provider"] = provider
    cost = getattr(use, "last_cost_usd", None)
    if isinstance(cost, (int, float)) and not isinstance(cost, bool):
        ev["cost_usd"] = float(cost)
    usage = getattr(use, "last_usage", None)
    if isinstance(usage, dict) and usage:
        ev["usage"] = {str(k): v for k, v in usage.items()}
    skips = getattr(use, "last_cooldown_skips", None)
    if isinstance(skips, list) and skips:
        ev["cooldown_skips"] = len(skips)


def _platform_provider() -> str:
    if bf16.configured() and bf16.available():
        return "bf16"
    return "opencode-go" if opencode_configured() else "openrouter"


def _platform_model() -> str:
    return opencode_model_chain()[0] if opencode_configured() else free_models.primary_model()


def _platform_models() -> list[str]:
    return opencode_model_chain() if opencode_configured() else free_models.configured_chain()


def _inference_meta(req: object, metered: bool) -> tuple[str, str]:
    engine = str(getattr(req, "engine", "") or "")
    if engine in ("lmstudio", "ollama"):
        return "local", engine
    if engine == "endpoint":
        return "custom", "custom"
    if engine.startswith("byok:"):
        return "byok", engine.split(":", 1)[1]
    if engine == "siwc":
        return "byok", "chatgpt"
    if engine == "openrouter":
        return "platform_free", _platform_provider()
    if bool(getattr(req, "cloud", False)):
        with _cloud_cfg_lock:
            cfg = dict(_cloud_cfg)
        if cfg.get("base_url", ""):
            return "custom", "custom"
        return ("platform_free", _platform_provider()) if metered else ("byok", "openrouter")
    if _default_is_metered():
        return "platform_free", _platform_provider()
    return "local", str(info.get("backend") or "local")


def _apply_meta(ev: dict[str, object], req: object, metered: bool,
                country: str) -> None:
    method, provider = _inference_meta(req, metered)
    ev["inference_method"] = method
    ev["provider"] = provider
    ev["country_code"] = sanitize_country(country)


def _fire_event(payload: dict[str, object]) -> None:
    if not _db:
        return
    if isinstance(payload.get("error"), str):
        payload = {**payload, "error": redact(payload["error"])}
    _db.enqueue_widget_event(payload)


def _fire_usage(payload: dict[str, object]) -> None:
    if not _db:
        return
    if isinstance(payload.get("error"), str):
        payload = {**payload, "error": redact(payload["error"], 200)}
    enqueue = getattr(_db, "enqueue_usage_event", None)
    if callable(enqueue):
        try:
            enqueue(payload)
        except Exception:  # noqa: BLE001 - observability never breaks the request
            pass


def _owner_for(authorization: str | None) -> str:
    """Who a saved widget belongs to — see agent/widget_store.py.
    Unlike the cloud path this runs on every request, including handlers called directly in
    tests, where `authorization` is still FastAPI's unresolved Header default."""
    if not isinstance(authorization, str):
        return widget_store.GUEST_OWNER
    try:
        return _authenticated_handle(authorization)
    except CloudUnavailable:
        return widget_store.GUEST_OWNER


def _team() -> set[str]:
    return _allowlist("KEDU_TEAM")


def _allowlist(var: str) -> set[str]:
    return {e.strip().lower() for e in os.environ.get(var, "").split(",") if e.strip()}


def _on_the_list(email: str, var: str) -> bool:
    """An entry is either a whole address or a domain written `@example.com`.
    An unset list means nobody qualifies — sign-up is open, so authentication alone is
    never a privilege."""
    email = (email or "").lower()
    if not email:
        return False
    return any(email == entry or (entry.startswith("@") and email.endswith(entry))
               for entry in _allowlist(var))


def _on_the_team(email: str) -> bool:
    return _on_the_list(email, "KEDU_TEAM")


# Identity and what you may do are one ladder now, derived from the single account, instead of
# a Supabase session for saving and a separate operator password for everything privileged.
ROLES = ("guest", "learner", "team", "admin")


def _role(authorization: str | None) -> str:
    try:
        identity = _identify(authorization)
    except CloudUnavailable:
        return "guest"
    if identity.get("is_admin", False):
        return "admin"
    if _on_the_team(identity.get("email", "")):
        return "team"
    return "learner"


def _team_member(authorization: str | None) -> str | None:
    """A signed-in stranger is not a teammate. Supabase sign-up is open, so authentication
    alone can't gate a privileged action — the allowlist is the server's own, out of KEDU_TEAM,
    and an unset one means nobody qualifies."""
    try:
        identity = _identify(authorization)
    except CloudUnavailable:
        return None
    return identity["handle"] if _on_the_team(identity["email"]) else None


def _save_rejection_message(error: Exception) -> str:
    text = str(error)
    if "sign in" in text:
        return "guest widgets aren't being kept — sign in to save this"
    if "switched off" in text:
        return "saving generated widgets is switched off"
    if "notebook" in text:
        return "notebook widgets aren't shared — they execute on open"
    if "no owner" in text:
        return "no owner to save this widget under"
    if "already holds" in text:
        return "this video already holds as many saved widgets as it can"
    if "already saved" in text:
        return "you already saved as many widgets on this video as you can"
    if "only widget specs" in text:
        return "only widget specs are saved, not answers"
    return "this widget couldn't be saved"


def _persisted(spec: dict[str, object], video: str, owner: str | None, ev: dict[str, object],
               replaces: str = "", replaces_key: str = "") -> dict[str, object]:
    """The generated spec plus whether it made it into the store the timeline reloads.
    Answers carry no widget, so they stay ephemeral like they always were."""
    if not spec.get("widget"):
        return spec
    try:
        entry = widget_store.save(video, spec, owner or "", replaces=replaces,
                                  replaces_key=replaces_key)
    except widget_store.SaveRejected as e:
        print(f"! widget save rejected for {video}: {redact(e, 200)}")
        return {**spec, "saved": False, "save_error": _save_rejection_message(e)}
    except (widget_store.StoreUnavailable, OSError) as e:
        # Losing the save must never cost the learner the generation they just waited for.
        _fire_event({**ev, "kind": "save", "error": redact(e, 200)})
        return {**spec, "saved": False, "save_error": "this widget couldn't be saved"}
    return {**spec, "id": entry["id"], "saved": True}


def _ms(t0: float) -> int:
    return int((time.perf_counter() - t0) * 1000)


# The genre segment is appended only for a real lens (not None/"general"), so the legacy call
# (genre omitted) reproduces the pre-genre key byte-for-byte — existing cached widgets still hit.
def _prompt_hash(video: str, frame: str, context: str, genre: str | None = None,
                 model: str | None = None) -> str:
    g = f"|g={genre}" if genre not in (None, "", Genre.GENERAL) else ""
    key = f"{PROMPT_VERSION}|{model or info.get('model','?')}|{video}|{frame}|{context}{g}"
    return hashlib.sha256(key.encode()).hexdigest()


def _region_hash(video: str, frame: str, x: float, y: float, w: float, h: float,
                 genre: str | None = None, model: str | None = None) -> str:
    box = f"{x:.2f},{y:.2f},{w:.2f},{h:.2f}"  # what's in the box drives the result, not the words
    g = f"|g={genre}" if genre not in (None, "", Genre.GENERAL) else ""
    key = f"{PROMPT_VERSION}|region|{model or info.get('model','?')}|{video}|{frame}|{box}{g}"
    return hashlib.sha256(key.encode()).hexdigest()


_lru: OrderedDict[str, dict[str, object]] = OrderedDict()
_LRU_MAX = 256


def _cache_get(h: str) -> dict[str, object] | None:
    hit = _lru.get(h)
    if hit is not None:
        _lru.move_to_end(h)
        return hit
    if not _db:
        return None
    try:
        result = cast(dict[str, object] | None, _db.cache_get(h))
    except Exception:
        return None
    if result is not None:
        _lru_put(h, result)
    return result


def _lru_put(h: str, result: dict[str, object]) -> None:
    _lru[h] = result
    _lru.move_to_end(h)
    while len(_lru) > _LRU_MAX:
        _lru.popitem(last=False)


def _cache_put(h: str, video: str, result: dict[str, object]) -> None:
    _lru_put(h, result)
    if not _db:
        return
    try:
        _db.cache_put(h, video, info.get("model", "?"), result)
    except Exception:
        pass


def _cache_get_first(hashes: list[str]) -> dict[str, object] | None:
    """Try candidate hashes in order (new genre-keyed first, legacy second) and serve the first
    hit — so pre-genre widgets keep serving untouched; only a full miss generates + writes new."""
    for h in hashes:
        r = _cache_get(h)
        if r is not None:
            return r
    return None


_genre_cache: dict[str, Genre | str] = {}


def _genre_for(video: str, text: str) -> Genre | str:
    """Genre lens for this video: curator-assigned (db) if known, else detected from the passage,
    else 'general' (base prompt → legacy cache key). Resolved once per video, then in-process."""
    g = _genre_cache.get(video)
    if g is not None:
        return g
    g = None
    if _db:
        try:
            raw = _db.video_genre(video)
        except Exception:
            raw = None
        if isinstance(raw, str):
            g = raw
    g = g or detect_genre([{"text": text or "", "start": 0.0}])
    _genre_cache[video] = g
    return g


class Ask(BaseModel):
    text: str
    time: float
    ask: str = ""
    video: str = DEFAULT_VIDEO
    cloud: bool = False
    engine: str = ""         # explicit engine beats the cloud flag; see _resolve_engine
    model: str = ""
    replaces: str = ""       # id of the saved widget this refinement supersedes
    replaces_key: str = ""   # pipeline concepts carry no id — see mergeConcepts in timeline.js
    current_spec: dict[str, object] | None = None
    answer: bool = False     # a question wants prose; a selected passage wants a widget


def _db_frames(video: str) -> list[Frame]:
    try:
        rows = _db.frames_manifest(video) if _db else []
        return [Frame(time=float(row["time"]), file=str(row["file"])) for row in rows]
    except Exception:
        return []


def frames_for(video: str) -> list[Frame]:
    """frames.json when it's local, else the frames table — the manifest is only git-tracked
    for some videos, and a bare read_text() here 500s before any frame handling runs."""
    if video in _frames_cache:
        return _frames_cache[video]
    try:
        path = _safe_data_path(video, "frames.json")
    except ValueError:
        path = None
    manifest: list[Frame]
    if path is not None and path.exists():
        try:
            manifest = load_frames(path.parent)
        except (ArtifactError, OSError):
            manifest = _db_frames(video)
    else:
        manifest = _db_frames(video)
    if manifest:  # an empty result may just be a DB blip — don't pin it for the process
        _frames_cache[video] = manifest
    return manifest


def nearest_frame(video: str, t: float) -> Frame | None:
    """None when the video has no manifest anywhere — callers turn that into the same
    keyframes-missing answer a frameless video already gets, not a 500 out of min()."""
    frames = frames_for(video)
    return min(frames, key=lambda f: abs(f["time"] - t)) if frames else None


def _clock(t: float) -> str:
    seconds = max(0, int(float(t or 0)))
    return f"{seconds // 60}:{seconds % 60:02d}"


# Roughly 6k tokens of transcript — comfortable for every router model we ship, and enough to
# hold an hour-long lecture whole. A longer one is centred on the playhead instead.
TRANSCRIPT_BUDGET = 24000


def _transcript_lines(cues: list[Cue], at: float) -> str:
    """The lecture as timestamped lines, with the student's position marked.

    This used to send only the cues within 35s of the playhead, which made "summarize this
    video" summarize about a minute of it — confidently, and with no sign that the rest was
    never read. Questions are rarely about the current sentence, so the whole transcript goes
    unless it cannot fit.
    """
    stamped = [f"[{_clock(c['start'])}] {c['text']}" for c in cues]
    # The marker is what keeps "what is he saying now" answerable once the window is gone.
    # Strictly after: a cue that starts exactly at the playhead is the one being spoken, so the
    # marker belongs below it, not above.
    here = next((i for i, c in enumerate(cues) if float(c["start"]) > at), len(cues))
    stamped.insert(here, f">>> the student is here, at {_clock(at)} <<<")

    whole = "\n".join(stamped)
    if len(whole) <= TRANSCRIPT_BUDGET:
        return whole
    # Too long to send whole: keep the budget centred on where they actually are.
    lo = hi = here
    size = len(stamped[here])
    while size < TRANSCRIPT_BUDGET and (lo > 0 or hi < len(stamped) - 1):
        if lo > 0:
            lo -= 1
            size += len(stamped[lo]) + 1
        if hi < len(stamped) - 1 and size < TRANSCRIPT_BUDGET:
            hi += 1
            size += len(stamped[hi]) + 1
    return "\n".join(stamped[lo:hi + 1])


def _transcript_answer(req: _GenRequest, use: _VisionBackend | _TextBackend, model_name: str,
                       handle: str = "") -> dict[str, object] | None:
    """Answer a question from the transcript alone.

    A lecture nobody has ingested has no keyframes, and every backend's ask() needs a frame —
    so a plain question used to die on "this video hasn't been processed yet" even once its
    transcript had been collected. A question is not a widget: it does not need the picture.
    """
    if not isinstance(use, _TextBackend):
        return None
    cues = _ensure_transcript(req.video)  # bounded: collects now rather than in the background
    if not cues:
        return None
    lines = _transcript_lines(cues, req.time)
    if not lines.strip():
        return None
    question = (req.ask or req.text or "").strip() or "What is being taught here?"
    prompt = (f"The student is watching this lecture and is at {_clock(req.time)} right now.\n\n"
              f"The lecture transcript:\n{lines}\n\n"
              f'Their question: "{question[:500]}"\n\n'
              "Answer only from this transcript. If it does not say, say so.\n"
              # Sending the whole lecture fixed "summarize this video", but it also let "what is
              # he saying now" drift into summarizing everything. The marker needs to be named
              # as the anchor, or it is just another line of text.
              "If they ask about now, here, or this part, answer from the lines right around "
              f"the >>> marker at {_clock(req.time)} and ignore the rest. Otherwise use the "
              "whole transcript.\n"
              "Keep it short. Put each item of a list on its own line starting with \"- \". "
              "No headings, no bold.")
    try:
        answer = use.ask_text(
            prompt,
            system="You answer a student's question about the lecture they are watching, briefly "
                   "and in plain sentences.")
    except Exception as error:  # noqa: BLE001 - fall back to the no-manifest message
        print(f"! transcript answer failed for {req.video}: {_redacted_error(error, handle, 140)}")
        swap = _swap_refused(error, model_name)
        if swap is not None:
            return {"error": swap, "model_locked": True}
        if isinstance(error, free_models.FreeModelError):
            return {"error": _free_model_error_message(error)}
        return None
    answer = (answer or "").strip()
    return {"answer": answer, "time": req.time, "model": model_name,
            "grounded": "transcript"} if answer else None


def _no_manifest(video: str, t: float, kind: str,
                 meta: dict[str, object] | None = None) -> dict[str, object]:
    """Fire an event so widget_events records these misses too; every other error path in
    the handlers does the same. Otherwise 'no manifest anywhere' is invisible to /agent/perf."""
    event: dict[str, object] = {"video_id": video, "t_s": t, "kind": kind, "spec_valid": False,
                                "error": "no manifest"}
    if meta is not None:
        event.update(meta)
    _fire_event(event)
    return {"error": "this video hasn't been processed yet — no keyframe manifest on disk or in Supabase"}


def _no_keyframes(kind: str) -> dict[str, object]:
    return {"error": f"this video's keyframes aren't on disk — reprocess it (⚡ Process this video) to enable {kind} asks"}


_recovering: dict[tuple[str, str], threading.Lock] = {}
_recovering_lock = threading.Lock()


def _fetch_one_frame(video: str, t_s: float, frame_file: str, frames_dir: Path) -> Path | None:
    """Imported lazily so analyze.py stays importable in the contained image, which has
    neither agent/ nor yt-dlp."""
    from ingest import fetch_one_frame
    return fetch_one_frame(video, t_s, frame_file, frames_dir,
                           timeout=int(os.environ.get("KEDU_RECOVER_TIMEOUT", "60")))


def _publish_recovered(video: str, t_s: float, path: Path) -> None:
    """So the next machine reads it out of the bucket instead of downloading it again."""
    from agent import db, storage
    if storage.enabled():
        db.upsert_frames(video, [(t_s, storage.upload_frame(video, path))])


def _recover_frame(video: str, fr: Frame, src: Path) -> tuple[Path, str, int]:
    """Last resort for a frame on no disk and in no bucket: pull that one moment from YouTube.
    Never raises — on failure it returns `src` untouched, so the caller's not-on-disk handling
    fires. Single-flighted per (video, frame): scrubbing must not spawn a yt-dlp per click."""
    if os.environ.get("KEDU_RECOVER_FRAMES", "1") == "0" or video.startswith("up-"):
        return src, "off", 0  # an upload exists nowhere on YouTube to recover from
    with _recovering_lock:
        lock = _recovering.setdefault((video, fr["file"]), threading.Lock())
    t0 = time.perf_counter()
    with lock:
        if src.exists():  # another thread recovered it while we waited
            return src, "recovered", _ms(t0)
        try:
            got = _fetch_one_frame(video, fr["time"], fr["file"], src.parent)
        except Exception:
            return src, "miss", _ms(t0)
        if got is None:
            return src, "miss", _ms(t0)
        try:
            _publish_recovered(video, fr["time"], got)
        except Exception:
            pass  # the learner still gets their widget; the next machine just re-recovers
        return got, "recovered", _ms(t0)


def _frame_path(ev: dict[str, object], video: str, fr: Frame) -> Path:
    """Local jpg, else Supabase Storage, else that one frame pulled from YouTube. Only reached
    on a cache miss, so a cached widget never triggers a download. A miss at every tier returns
    the absent path so the caller's own not-on-disk handling fires unchanged."""
    src, frame_source, t_fetch = resolve_frame(
        _safe_data_path(video, "frames", fr["file"]), video)
    if frame_source == "miss":
        src, frame_source, t_recover = _recover_frame(video, fr, src)
        t_fetch += t_recover
    ev.update(frame_source=frame_source, t_frame_fetch_ms=t_fetch)
    return src


SS_MAX_ROWS, SS_MAX_COLS = 5, 8


def _clamp_spreadsheet(spec: dict[str, object]) -> dict[str, object]:
    """Small local models ignore the prompt's 'at most 8x5' hint, so enforce it here:
    trim the grid to SS_MAX_ROWS x SS_MAX_COLS and drop an out-of-range highlight."""
    if spec.get("widget") != WidgetKind.SPREADSHEET:
        return spec
    p = spec.get("params")
    if not isinstance(p, dict):
        return spec
    params = cast(dict[str, object], p)
    cells = params.get("cells")
    if not isinstance(cells, list):
        return spec
    clamped = [row[:SS_MAX_COLS] for row in cells[:SS_MAX_ROWS] if isinstance(row, list)]
    params["cells"] = clamped
    hi = params.get("highlight")
    if isinstance(hi, dict):
        highlight = cast(dict[str, object], hi)
        if (cast(int, highlight.get("row", 0)) >= len(clamped)
                or cast(int, highlight.get("col", 0)) >= SS_MAX_COLS):
            params["highlight"] = None
    return spec


REFINEMENT_SOURCE_MAX_CHARS = 12000


def _source_size(spec: dict[str, object]) -> int:
    return len(json.dumps(spec, ensure_ascii=False, separators=(",", ":")))


def _bounded_refinement_source(source: dict[str, object]) -> tuple[dict[str, object] | None, str | None]:
    try:
        spec = cast(dict[str, object], json.loads(json.dumps(source)))
    except (TypeError, ValueError):
        return None, "the current widget could not be serialized"
    params = spec.get("params")
    if not isinstance(params, dict):
        return None, "the current widget has no editable parameters"
    widget = spec.get("widget")
    cells = params.get("cells")
    editable_cells: list[object] = []
    if widget in {WidgetKind.NOTEBOOK, WidgetKind.SPREADSHEET}:
        if not isinstance(cells, list):
            return None, "the current widget has invalid editable parameters"
        editable_cells = cast(list[object], cells)
    for cell in editable_cells:
        if widget == WidgetKind.NOTEBOOK and not isinstance(cell, str):
            return None, "the current notebook has an invalid cell"
        if widget == "spreadsheet" and not isinstance(cell, list):
            return None, "the current spreadsheet has an invalid row"
    if _source_size(spec) > REFINEMENT_SOURCE_MAX_CHARS:
        return None, "the current widget is too large to refine"
    return spec, None


def _refinement_context(req: Ask, source: dict[str, object]) -> str:
    return (
        f'Teacher is saying: "{req.text[:1200]}"\n\n'
        f'The learner wants this edit: "{req.ask[:300]}"\n\n'
        "Edit this authoritative current widget spec and return a complete replacement spec. "
        "Make the smallest change that fulfills the edit. Keep the widget type unchanged — a "
        "different type means starting a new widget, not refining this one. Preserve every unrelated "
        "field. For notebooks, repair the supplied cells "
        "when needed instead of replacing them with an unrelated example, and keep every matplotlib plot "
        "display-aware via the `dark_mode` boolean (light #e6edf3 text on #161b22 when True; dark #1f2328 "
        "text on #ffffff when False) across titles, axes, ticks, legends, annotations and explicit colors. "
        "For spreadsheets, preserve existing "
        "rows and columns except for the requested rename or addition.\n\n"
        f"CURRENT WIDGET SPEC:\n{json.dumps(source, ensure_ascii=False, separators=(',', ':'))}\n\n"
        "Emit the complete replacement concept spec JSON."
    )


def _refinement_widget_type_error(source: dict[str, object] | None,
                                  spec: dict[str, object]) -> str | None:
    """Refining never converts: a different widget type means building a new widget instead."""
    source_widget = source.get("widget") if source is not None else None
    if source_widget and spec.get("widget") != source_widget:
        return "the refinement changed widget type; your current widget was unchanged"
    return None


class CloudUnavailable(Exception):
    # `account` marks a refusal a sign-in would fix (no session, or a guest one), as opposed to
    # one about money or the backend, so the page can open its sign-in dialog instead of
    # printing a sentence.
    def __init__(self, reason: str, account: bool = False):
        self.reason = reason
        self.account = account


def _credits(handle: str) -> int:
    """The learner's credit balance; agent.db's billing helpers are untyped."""
    if _db is None:
        raise CloudUnavailable("billing offline")
    return cast(int, _db.user_billing(handle)["credits"])


def _cloud_ctx(handle: str) -> tuple[_VisionBackend, bool, str]:
    """Resolve a cloud (OpenRouter) backend for this learner.
    Returns (backend, metered, model_name). BYOK key → unmetered; else platform key + credits.
    Raises CloudUnavailable when the learner can't pay (no key, no credits, billing offline)."""
    # A custom endpoint (e.g. the in-house DGX) is server-wide and free — use it for everyone,
    # unmetered, ahead of OpenRouter. Set from the dashboard settings by an admin.
    with _cloud_cfg_lock:
        cfg = dict(_cloud_cfg)
    if cfg.get("base_url", "") != "":
        b = OpenAIBackend(cfg["base_url"], cfg.get("api_key") or "none", cfg.get("model") or "default")
        return b, False, cfg.get("model") or "custom"
    if not _db:
        raise CloudUnavailable("billing offline")
    key = _keys_for(handle).get("openrouter")
    if key is not None and key != "":
        mdl = free_models.primary_model()
        return openrouter_backend(key, mdl), False, mdl
    platform = os.environ.get("OPENROUTER_API_KEY", "")
    if not platform and not opencode_configured() and not bf16.configured():
        raise CloudUnavailable("cloud not configured (no OPENROUTER_API_KEY)")
    if _credits(handle) <= 0:
        raise CloudUnavailable("out of credits — add your own OpenRouter key or use the local model")
    use = platform_backend()
    backend_name = getattr(use, "model_name", "")
    resolved = backend_name if isinstance(backend_name, str) and backend_name else _platform_model()
    return use, True, resolved


LMSTUDIO_URL = os.environ.get("KEDU_LMSTUDIO_URL", "http://127.0.0.1:1234/v1")
OLLAMA_URL = os.environ.get("KEDU_OLLAMA_URL", "http://127.0.0.1:11434/v1")


# A router that serves one model at a time says so in the display name, e.g.
# "● LOADED 🔒 · Qwen · Qwen3-VL-30B". Everything else it lists would 409 on a swap, so the
# learner needs to see which one will actually answer rather than finding out by failing.
LOADED_HINT = re.compile(r"loaded", re.I)


def _model_payload(url: str, api_key: str = "") -> dict[str, object]:
    try:
        safe_url = _validate_remote_url(url)
        if not _URL_SHAPE.fullmatch(safe_url):
            raise ValueError("invalid URL")
        headers = {"User-Agent": "8kEdu/0.1 (+https://8kedu.com)"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        with urlopen(Request(safe_url, headers=headers), timeout=6) as r:
            return cast(dict[str, object], json.loads(r.read()))
    except Exception:
        return {}


def _model_rows_at(url: str, api_key: str = "") -> list[_ModelRow]:
    payload = _model_payload(url, api_key)
    rows: list[_ModelRow] = []
    listings = payload.get("data") or payload.get("models")
    if not isinstance(listings, list):
        return rows
    for m in listings:
        if not isinstance(m, dict):
            continue
        ident = m.get("id") or m.get("slug")
        if not isinstance(ident, str) or not ident:
            continue
        label = str(m.get("name") or m.get("display_name") or "").strip()
        rows.append({"id": ident, "label": label or ident,
                     "loaded": bool(label and LOADED_HINT.search(label))})
    rows.sort(key=lambda r: (not r["loaded"], r["id"]))
    return rows


def _model_rows(base_url: str, api_key: str = "") -> list[_ModelRow]:
    """[{id, label, loaded}] a provider advertises, loaded first. Best effort — a provider that
    will not answer simply offers no list, and the caller can still name a model by hand."""
    return _model_rows_at(base_url.rstrip("/") + "/models", api_key)


def _loaded_model(base_url: str, api_key: str = "") -> str | None:
    """Which model this provider currently has resident, when it says."""
    return next((r["id"] for r in _model_rows(base_url, api_key) if r["loaded"]), None)


def _discover_models(base_url: str, api_key: str = "", models_url: str = "") -> list[str]:
    url = models_url or base_url.rstrip("/") + "/models"
    return [r["id"] for r in _model_rows_at(url, api_key)]


def _opencode_vision_models(api_key: str) -> list[str]:
    """Only chat models that accept an image and return text — not embeddings, image
    generators or video models, which the frame pipeline cannot use."""
    payload = _model_payload("https://opencode.ai/inference/v1/models", api_key)
    out: list[str] = []
    listings = payload.get("data") or payload.get("models")
    if not isinstance(listings, list):
        return out
    for m in listings:
        if not isinstance(m, dict):
            continue
        modalities = m.get("modalities")
        if not isinstance(modalities, dict):
            modalities = {}
        raw_inputs = modalities.get("input")
        inputs = [str(x) for x in raw_inputs] if isinstance(raw_inputs, list) else []
        raw_outputs = modalities.get("output")
        outputs = [str(x) for x in raw_outputs] if isinstance(raw_outputs, list) else []
        if not any(x.startswith("image/") for x in inputs):
            continue
        if outputs and "text" not in outputs:
            continue
        ident = m.get("id") or m.get("slug")
        if isinstance(ident, str) and ident:
            out.append(ident)
    return sorted(set(out))


def _provider_models(provider: _ByokProvider, api_key: str = "") -> list[str]:
    """Discovery where the provider documents it, static defaults otherwise. A provider that
    will not answer still has a model to offer, rather than an empty picker."""
    if provider.get("discover"):
        if provider.get("vision_only", False):
            found = _opencode_vision_models(api_key)
        else:
            found = _discover_models(provider["base_url"], api_key, provider.get("models_url", ""))
        if found:
            return found
    return list(provider["models"])


def _host_of(url: str) -> str:
    """The recognisable part of a host: 'spark-e257' reads as the box it is, where the full
    tailnet FQDN does not."""
    host = (urlparse(url).hostname or "").strip()
    if not host or host in ("localhost", "127.0.0.1"):
        return "this machine"
    return host.split(".")[0] if host.count(".") > 1 else host


def _platform_display_label() -> str:
    return "OpenCode Go" if opencode_configured() else "OpenRouter"


def _default_label() -> str:
    """`openai` is this codebase's name for 'any OpenAI-compatible endpoint', not the company —
    so a picker that showed it would tell the learner the opposite of the truth."""
    b = info.get("backend")
    if b in ("mlx", "lmstudio", "vllm"):
        return f"server default · {b} on this machine"
    if b == "openai":
        return f"server default · {_host_of(os.environ.get('KEDU_BASE_URL', ''))}"
    if b == "openrouter":
        return f"server default · {_platform_display_label()}"
    return f"server default · {b}"


def engine_catalogue() -> list[dict[str, object]]:
    """What this server can actually route to. Only these ids are accepted from a request — a
    caller never supplies a base_url, or it could aim the server at anything it likes."""
    out: list[dict[str, object]] = [
        {"id": "default", "label": _default_label(),
         "model": info.get("model"), "models": [],
         "metered": _default_is_metered(), "auth": _default_is_metered()}]
    base_url = os.environ.get("KEDU_BASE_URL", "")
    if base_url:
        rows = _model_rows(base_url, os.environ.get("KEDU_API_KEY", ""))
        out[0]["models"] = [r["id"] for r in rows]
        # A router that serves one model at a time refuses every other id it lists, so the
        # picker has to show which one is resident rather than offering 27 that will 409.
        out[0]["model_labels"] = {r["id"]: r["label"] for r in rows if r["label"] != r["id"]}
        out[0]["loaded"] = next((r["id"] for r in rows if r["loaded"]), "")

    for engine_id, label, url in (("lmstudio", "LM Studio", LMSTUDIO_URL),
                                  ("ollama", "Ollama", OLLAMA_URL)):
        found = _discover_models(url)
        out.append({"id": engine_id, "label": f"{label} · on this machine", "models": found,
                    "model": found[0] if found else "", "metered": False, "auth": False,
                    "available": bool(found)})

    cfg = _public_cloud_cfg()
    if cfg["configured"]:
        with _cloud_cfg_lock:
            key = _cloud_cfg.get("api_key", "")
        out.append({"id": "endpoint", "label": f"custom endpoint · {_host_of(cfg['base_url'])}",
                    "model": cfg["model"],
                    "models": _discover_models(cfg["base_url"], key),
                    "metered": False, "auth": True})
    with _siwc_lock:
        siwc_live = bool(_siwc_session.get("access_token"))
        siwc_chosen = _siwc_session.get("model", "")
    if _siwc_enabled() and siwc_live:
        models = _siwc_models()
        out.append({"id": "siwc", "label": "ChatGPT plan · BYOS",
                    "model": siwc_chosen or _siwc_default_model(models),
                    "models": models, "metered": False, "auth": False})
    elif _siwc_enabled():
        # Visible before the sign-in so the option can be discovered at all. `needs_sign_in` is
        # what keeps it out of a picker's selectable list: a request would still be refused.
        out.append({"id": "siwc", "label": "ChatGPT plan · BYOS", "model": "", "models": [],
                    "metered": False, "auth": True, "available": False, "needs_sign_in": True})
    if os.environ.get("OPENROUTER_API_KEY", "") or opencode_configured() or bf16.configured():
        label = f"{_platform_display_label()} · metered"
        out.append({"id": "openrouter", "label": label,
                    "model": _platform_model(),
                    "models": _platform_models(), "metered": True, "auth": True})
    for e in out:
        e.setdefault("available", True)
    return out


@app.get("/api/engines")
def engines(authorization: str | None = Header(default=None),
            origin: str | None = Header(default=None)):
    out = engine_catalogue()
    try:
        handle = _byo_handle(authorization, origin)
    except CloudUnavailable:
        return {"engines": out}
    # A learner's own key is theirs alone, so these entries only appear for whoever set them.
    for pid in sorted(_keys_for(handle)):
        provider = BYOK_PROVIDERS[pid]
        with _byok_lock:
            saved = (_byok_models.get(handle) or {}).get(pid)
        out.append({"id": f"byok:{pid}", "label": f"{provider['label']} · BYOK",
                    "model": saved or provider["default_model"],
                    "models": _provider_models(provider, _keys_for(handle)[pid]),
                    # The entry only exists once this learner's key is held, and a key of your own
                    # is the whole point of needing no 8kEdu account. `auth` means "needs the
                    # learner's session"; claiming it here is what showed "sign-in required" on a
                    # provider that was ready to use. See _byo_handle.
                    "metered": False, "auth": False, "available": True})
    return {"engines": out}


def _signed_in(authorization: str | None, what: str) -> str:
    """Naming the engine matters: 'cloud requires signing in' is baffling when the learner
    picked a local server and only the engine they chose is gated."""
    try:
        return _authenticated_handle(authorization)
    except CloudUnavailable:
        hint = "" if _default_is_metered() else " — pick the server default to stay unauthenticated"
        raise CloudUnavailable(f"{what} needs you to sign in{hint}") from None


def _resolve_engine(engine: str, model: str, authorization: str | None,
                    origin: str | None = None) -> tuple[_VisionBackend, bool, str]:
    """(backend, metered, model_name) for an explicitly chosen engine.
    Paying and self-hosted engines keep exactly the gate the cloud toggle already applies."""
    if engine in ("", "default"):
        return _server_default(authorization, model)
    if engine in ("lmstudio", "ollama"):
        url = LMSTUDIO_URL if engine == "lmstudio" else OLLAMA_URL
        chosen = model or "local-model"
        return OpenAIBackend(url, engine, chosen), False, chosen
    if engine == "endpoint":
        with _cloud_cfg_lock:
            cfg = dict(_cloud_cfg)
        if not cfg.get("base_url", ""):
            raise CloudUnavailable("no custom endpoint is configured")
        _signed_in(authorization, "the custom endpoint")
        chosen = model or cfg.get("model") or "default"
        return OpenAIBackend(cfg["base_url"], cfg.get("api_key") or "none", chosen), False, chosen
    if engine.startswith("byok:"):
        pid = engine.split(":", 1)[1]
        provider = BYOK_PROVIDERS.get(pid)
        if provider is None:
            raise CloudUnavailable(f"unknown provider {pid!r}")
        # Your own key, like your own subscription, needs no 8kEdu account.
        try:
            handle = _byo_handle(authorization, origin)
        except CloudUnavailable:
            raise CloudUnavailable(f"{provider['label']} needs you to sign in") from None
        key = _keys_for(handle).get(pid)
        if (key is None or key == "") and provider["auth"] != "none":
            raise CloudUnavailable(f"no {provider['label']} key is set — add one in the extension")
        with _byok_lock:
            saved = (_byok_models.get(handle) or {}).get(pid)
        chosen = model or saved or provider["default_model"]
        # The learner is paying their provider directly, so nothing here is metered.
        if provider.get("api") == "anthropic":
            return AnthropicBackend(provider["base_url"], key or "none", chosen), False, chosen
        return OpenAIBackend(provider["base_url"], key or "none", chosen), False, chosen
    if engine == "siwc":
        # No Supabase handle: requiring one would defeat the point of spending your own
        # subscription. The Origin check is what stands in for it, because any page the
        # learner is visiting can otherwise reach this server.
        if not _siwc_enabled():
            raise CloudUnavailable("ChatGPT sign-in is off on this server (set KEDU_SIWC=1 to enable)")
        if not _byo_origin_ok(origin):
            raise CloudUnavailable("refused: this page may not spend your ChatGPT plan")
        with _siwc_lock:
            if not _siwc_session.get("access_token", ""):
                raise CloudUnavailable("not signed in to ChatGPT — sign in from the extension")
            chosen = model or _siwc_session.get("model") or siwc.VISION_DEFAULT
        # The learner's own plan pays for this, so nothing here is metered.
        return ResponsesBackend(_siwc_token, chosen), False, chosen
    if engine == "openrouter":
        handle = _paying_handle(authorization, "OpenRouter")
        if not opencode_configured() and not os.environ.get("OPENROUTER_API_KEY", "") and not bf16.configured():
            raise CloudUnavailable("cloud not configured (no OPENROUTER_API_KEY)")
        if _db is None:
            raise CloudUnavailable("out of credits")
        if _credits(handle) <= 0:
            raise CloudUnavailable("out of credits")
        use = platform_backend(model or None)
        backend_name = getattr(use, "model_name", "")
        resolved = backend_name if isinstance(backend_name, str) and backend_name else _platform_model()
        chosen = model if model in _platform_models() else resolved
        return use, True, chosen
    raise CloudUnavailable(f"unknown engine {engine!r}")


def _default_is_metered() -> bool:
    """Whether the engine serve.py was started with bills per call. Production runs
    --backend openrouter, so without this a request naming no engine spent it for anyone."""
    return info.get("backend") in CLOUD_BACKENDS


def _server_default(authorization: str | None,
                    model: str = "") -> tuple[_VisionBackend, bool, str]:
    """(backend, metered, model_name) for a request that names no engine. A local default stays
    free and open; a cloud one takes the same account and credit the explicit cloud path does."""
    # main() sets the global before serving; a direct/test call with no backend keeps the
    # historical behaviour of failing at the call site, not here.
    use = cast(_VisionBackend, backend)
    chosen = model or info.get("model")
    if not _default_is_metered():
        return use, False, chosen
    handle = _paying_handle(authorization, "this server's cloud model")
    if not _db:
        raise CloudUnavailable("billing offline — the cloud model is unavailable")
    if _credits(handle) <= 0:
        raise CloudUnavailable("out of credits — add your own key or use a local model")
    return use, True, chosen


def _key_backed(req: _GenRequest, handle: str) -> bool:
    """Whether this request will spend a learner's own provider key, which is the work the
    BYOK limiter covers. A local provider that needs no key is excluded."""
    if (req.engine or "").startswith("byok:"):
        provider = BYOK_PROVIDERS.get(req.engine.split(":", 1)[1])
        return provider is not None and provider["auth"] != "none"
    if req.cloud and not (req.engine or req.model):
        return "openrouter" in _keys_for(handle)
    return False


def _byok_limited(req: _GenRequest, handle: str, authorization: str | None = None,
                  origin: str | None = None) -> JSONResponse | None:
    if not _key_backed(req, handle):
        return None
    identity = handle
    if (req.engine or "").startswith("byok:"):
        try:
            identity = _byo_handle(authorization, origin)
        except CloudUnavailable:
            pass
    retry_after = _byok_analysis_limiter.hit(identity)
    return _too_many(retry_after, "requests with your own key") if retry_after is not None else None


def _pick_engine(req: _GenRequest, authorization: str | None,
                 origin: str | None) -> tuple[_VisionBackend, bool, str, str]:
    """(backend, metered, model_name, handle) for a generation request. Raises CloudUnavailable.
    When the call is metered the handle is the signed-in payer, never the shared demo learner."""
    if req.engine or req.model:
        use, metered, model_name = _resolve_engine(req.engine, req.model, authorization, origin)
        return use, metered, model_name, (_authenticated_handle(authorization) if metered else _handle())
    if req.cloud:
        handle = _authenticated_handle(authorization)
        use, metered, model_name = _cloud_ctx(handle)
        if metered:
            _paying_handle(authorization, "the 8kEdu cloud")
        return use, metered, model_name, handle
    use, metered, model_name = _server_default(authorization)
    return use, metered, model_name, (_authenticated_handle(authorization) if metered else _handle())


def _refused(e: CloudUnavailable, handle: str | None = None) -> dict[str, object]:
    out: dict[str, object] = {"error": e.reason, "need_credits": True, "cloud": True}
    if e.account:
        out["need_account"] = True
    if handle is not None and _db is not None:
        try:
            out.update(_db.user_billing(handle))
        except Exception:  # noqa: BLE001 - the refusal matters more than the balance
            pass
    return out


def _out_of_credits(handle: str) -> dict[str, object]:
    out: dict[str, object] = {
        "error": "out of credits — add your own OpenRouter key or use the local model",
        "need_credits": True, "cloud": True}
    if _db is not None:
        out.update(_db.user_billing(handle))
    return out


def _metered_answer(req: _GenRequest, use: _VisionBackend, model_name: str,
                    metered: bool, handle: str, *, inference_method: str = "unknown",
                    provider: str = "", country_code: str = "unknown") -> dict[str, object] | None:
    """_transcript_answer, charged like a widget when the engine bills per call."""
    t_start = time.perf_counter()
    ev: dict[str, object] = {
        "handle": handle, "video_id": req.video, "t_s": req.time, "kind": "answer",
        "model": model_name, "inference_method": inference_method,
        "provider": provider, "country_code": sanitize_country(country_code),
        "cache_hit": False,
    }
    credits_left: int | None = None
    if metered and _db is not None:
        credits_left = _db.spend_credit(handle, model_name, 1)
        if credits_left is None:
            ev.update(spec_valid=False, widget_kind="none", error="out of credits",
                      t_total_ms=_ms(t_start))
            _fire_event(ev)
            return _out_of_credits(handle)
    try:
        answered = _transcript_answer(req, use, model_name, handle)
    except Exception as error:
        if credits_left is not None and _db is not None:
            _db.refund_credit(handle, model_name, 1)
        _record_attempts(ev, use)
        ev.update(spec_valid=False, widget_kind="none",
                  error=_redacted_error(error, handle, 200), t_total_ms=_ms(t_start))
        _fire_event(ev)
        raise
    _record_attempts(ev, use)
    if credits_left is not None and (answered is None or not answered or "error" in answered):
        if _db is not None:
            _db.refund_credit(handle, model_name, 1)
    if answered is None or not answered:
        ev.update(spec_valid=False, widget_kind="none", error="no transcript answer",
                  t_backend_ask_ms=_ms(t_start), t_total_ms=_ms(t_start))
        _fire_event(ev)
        return None
    if "error" in answered:
        ev.update(spec_valid=False, widget_kind="none", error=str(answered["error"]),
                  t_backend_ask_ms=_ms(t_start), t_total_ms=_ms(t_start))
        _fire_event(ev)
        return answered
    ev.update(spec_valid=True, widget_kind="answer",
              t_backend_ask_ms=_ms(t_start), t_total_ms=_ms(t_start))
    _fire_event(ev)
    return _with_billing(answered, metered, model_name, credits_left)


def _swap_refused(error: Exception, asked: str) -> str | None:
    """A one-model-at-a-time router answers 409 when asked for anything else. Say which model
    is resident and which was asked for — the raw body reads as a generic server error."""
    text = str(error)
    if "409" not in text or "swap" not in text.lower():
        return None
    loaded = _loaded_model(os.environ.get("KEDU_BASE_URL", ""), os.environ.get("KEDU_API_KEY", ""))
    return (f"the model server has {loaded or 'another model'} loaded and will not swap to "
            f"{asked or 'the configured model'} — pick the loaded one, or free the server")


def _free_model_error_message(error: Exception) -> str:
    if isinstance(error, free_models.FreeTierBusyError):
        return "free models busy — try again later"
    if isinstance(error, free_models.NoCertifiedModelError):
        return "no certified free model is available right now — try again later"
    if isinstance(error, free_models.AllModelsFailedError):
        if "OpenCode" in str(error):
            return "the platform model failed — try again later"
        return "all free models failed — try again later"
    return "the free model could not answer — try again later"


def _cloud_unavailable_message(reason: str) -> str:
    if "expired" in reason:
        return "ChatGPT sign-in expired — sign in again"
    if "not signed in" in reason:
        return "not signed in — sign in to use this engine"
    if "out of credits" in reason:
        return "out of credits — add your own OpenRouter key or use the local model"
    if "billing offline" in reason:
        return "billing is offline right now"
    if "no custom endpoint" in reason:
        return "no custom endpoint is configured"
    if "not configured" in reason:
        return "cloud is not configured on this server"
    if "unknown provider" in reason or "unknown engine" in reason:
        return "unknown engine"
    if "sign-in is off" in reason:
        return "ChatGPT sign-in is off on this server"
    if "may not spend your ChatGPT plan" in reason:
        return "refused: this page may not spend your ChatGPT plan"
    if "may not use the credentials" in reason:
        return "this page may not use the credentials held by your local 8kEdu server"
    if "key is set" in reason:
        return "add a key for this engine in the extension"
    if "needs you to sign in" in reason or "requires signing in" in reason or "signed-in account" in reason:
        return "this engine needs you to sign in"
    return "this engine is not available — check its settings"


def _ask_failure(e: Exception, asked: str = "") -> dict[str, object] | None:
    """A readable answer for the failures a learner can actually act on, instead of a 500.

    Deliberately does not set `need_credits`/`cloud`: those drive the metered-cloud sign-in UI,
    and showing it for a BYOS problem is the "cloud requires signing in" confusion again.
    """
    swap = _swap_refused(e, asked)
    if swap is not None:
        return {"error": swap, "model_locked": True}
    if isinstance(e, free_models.FreeTierBusyError):
        return {"error": _free_model_error_message(e), "busy": True}
    if isinstance(e, free_models.FreeModelError):
        return {"error": _free_model_error_message(e)}
    if isinstance(e, CloudUnavailable):
        print(f"! engine unavailable: {redact(e.reason, 200)}")
        return {"error": _cloud_unavailable_message(e.reason), "signin": True}
    if isinstance(e, urllib.error.HTTPError) and e.code == 429:
        return {"error": "your ChatGPT plan hit its usage limit — wait, or pick another engine"}
    if isinstance(e, siwc.SiwcError):
        return {"error": "ChatGPT could not answer — try again, or pick another engine"}
    if isinstance(e, urllib.error.URLError):
        return {"error": "could not reach ChatGPT — check your connection, or pick another engine"}
    return None


def _with_billing(obj: dict[str, object], cloud: bool, model: str,
                  credits_left: int | None) -> dict[str, object]:
    """Return a copy annotated with cloud/model/credits — never mutate the cached spec."""
    if not cloud:
        return obj
    out: dict[str, object] = {**obj, "cloud": True, "model": model}
    if credits_left is not None:
        out["credits"] = credits_left
    return out


@app.post("/api/widget", response_model=None)
def make_widget(req: Ask, authorization: str | None = Header(default=None),
                origin: str | None = Header(default=None),
                country: str | None = Header(default=None, alias="X-Country-Code"),
                cf_country: str | None = Header(default=None, alias="CF-IPCountry")) -> dict[str, object] | JSONResponse:
    t_start = time.perf_counter()
    country_code = country_from_headers(country, cf_country)
    _collect_transcript(req.video)
    if not req.text.strip():
        req.text = _window_around(req.video, req.time)
    try:
        use, metered, model_name, handle = _pick_engine(req, authorization, origin)
    except CloudUnavailable as e:
        signed = None
        if req.cloud and not (req.engine or req.model):
            try:
                signed = _authenticated_handle(authorization)
            except CloudUnavailable:
                pass
        return _refused(e, signed)
    limited = _byok_limited(req, handle, authorization, origin)
    if limited:
        return limited
    method, provider = _inference_meta(req, metered)

    if req.answer:
        # A question, not a passage. An ingested lecture has keyframes, so without this the
        # widget path below would answer "summarize this" with a slider — and a widget is
        # never the right reply to a question, so this never falls through to it.
        if not isinstance(use, _TextBackend):
            return {"error": f"{model_name or 'this engine'} can't answer questions — "
                             "pick another engine in settings"}
        if not _ensure_transcript(req.video):
            return _no_transcript(req.video)
        answered = _metered_answer(req, use, model_name, metered, handle,
                                  inference_method=method, provider=provider,
                                  country_code=country_code)
        if answered is None or not answered:
            return {"error": "the model returned nothing — try again"}
        return answered

    fr = nearest_frame(req.video, req.time)
    if fr is None:
        # No keyframes, but a question still has a transcript to work from. Keyframes are only
        # needed to draw a widget, so a missing transcript is what to report, not processing.
        answered = _metered_answer(req, use, model_name, metered, handle,
                                  inference_method=method, provider=provider,
                                  country_code=country_code)
        if answered is not None and answered:
            return answered
        if (req.ask or "").strip() and req.video in _transcript_miss:
            return _no_transcript(req.video)
        return _no_manifest(req.video, req.time, "widget",
                            {"inference_method": method, "provider": provider,
                             "country_code": country_code})
    source: dict[str, object] | None = None
    if req.current_spec is not None:
        source, source_error = _bounded_refinement_source(req.current_spec)
        if source is None:
            return {"error": source_error or "the current widget could not be read"}
        context = _refinement_context(req, source)
    else:
        context = (
            f'Teacher is saying: "{req.text[:1200]}"\n\n'
            f'The student selected that passage and asked for an interactive widget'
            + (f': "{req.ask[:300]}"' if req.ask else ".")
            + "\nHonor the student's request if it maps to an available widget type."
            + "\nEmit the concept spec JSON."
        )
    ev = {"handle": handle, "video_id": req.video, "t_s": req.time,
          "frame_file": fr["file"], "kind": "widget", "model": model_name}
    _apply_meta(ev, req, metered, country_code)
    owner = _owner_for(authorization)

    genre = _genre_for(req.video, req.text)
    t0 = time.perf_counter()
    h = _prompt_hash(req.video, fr["file"], context, genre, model_name)
    cands = [h] if genre == Genre.GENERAL else [h, _prompt_hash(req.video, fr["file"], context, None, model_name)]
    cached = _cache_get_first(cands)
    ev["t_cache_lookup_ms"] = _ms(t0)

    if cached is not None and cached.get("widget") and not valid(cached):
        cached = None

    if cached is not None:
        refinement_error = _refinement_widget_type_error(source, cached)
        if refinement_error is not None:
            ev.update(cache_hit=True, spec_valid=False, widget_kind=cached.get("widget", "answer"),
                      error=refinement_error, t_total_ms=_ms(t_start))
            _fire_event(ev)
            return {"error": refinement_error}
        ev.update(cache_hit=True, spec_valid=("widget" in cached),
                  widget_kind=cached.get("widget", "answer"),
                  t_backend_ask_ms=0, t_parse_validate_ms=0,
                  t_total_ms=_ms(t_start))
        _fire_event(ev)
        bal = _credits(handle) if (metered and _db is not None) else None
        # A hit returns before the tail below, so persisting only there would never save a
        # widget for a box someone already generated once.
        out = _persisted(cached, req.video, owner, ev, req.replaces, req.replaces_key)
        return _with_billing({**out, "cached": True}, req.cloud or metered, model_name, bal)

    # Before spend_credit: a pull from Supabase Storage can fail, and a credit spent on a
    # request that never reaches the model is a credit lost.
    src = _frame_path(ev, req.video, fr)

    credits_left: int | None = None
    if metered and _db is not None:
        credits_left = _db.spend_credit(handle, model_name, 1)
        if credits_left is None:
            return _out_of_credits(handle)

    t0 = time.perf_counter()
    try:
        raw = use.ask(src, context, max_px=WIDGET_MAX_PX, system=compose_system(genre))
    except FileNotFoundError:
        # frame jpgs pruned from disk (concepts stay cached) — degrade, don't 500
        if metered and _db is not None and credits_left is not None:
            _db.refund_credit(handle, model_name, 1)
        _record_attempts(ev, use)
        ev.update(cache_hit=False, spec_valid=False, error="frames missing on disk",
                  t_backend_ask_ms=_ms(t0), t_total_ms=_ms(t_start))
        _fire_event(ev)
        return _no_keyframes("live")
    except Exception as e:
        if metered and _db is not None and credits_left is not None:
            _db.refund_credit(handle, model_name, 1)
        _record_attempts(ev, use)
        ev.update(cache_hit=False, spec_valid=False, error=_redacted_error(e, handle, 200),
                  t_backend_ask_ms=_ms(t0), t_total_ms=_ms(t_start))
        _fire_event(ev)
        readable = _ask_failure(e, model_name)
        if isinstance(e, free_models.FreeModelError) and readable is not None:
            return readable
        raise
    _record_attempts(ev, use)
    ev["t_backend_ask_ms"] = _ms(t0)

    t0 = time.perf_counter()
    spec = extract_json(raw)
    is_valid = valid(spec)
    ev["t_parse_validate_ms"] = _ms(t0)
    ev["cache_hit"] = False

    if spec is None or not is_valid:
        if source is not None:
            ev.update(spec_valid=False, widget_kind=(spec or {}).get("widget", "none"),
                      error="invalid widget refinement", t_total_ms=_ms(t_start))
            _fire_event(ev)
            return {"error": "the refinement returned an invalid widget; your current widget was unchanged"}
        # not manipulable — still be useful: return the model's explanation as an answer card
        answer = (spec or {}).get("explanation") or raw.strip()[:600]
        if answer:
            out = {"answer": answer, "time": req.time, "frame": fr["file"]}
            _cache_put(h, req.video, out)
            ev.update(spec_valid=False, widget_kind="answer", t_total_ms=_ms(t_start))
            _fire_event(ev)
            return _with_billing(out, req.cloud or metered, model_name, credits_left)
        ev.update(spec_valid=False, widget_kind="none",
                  error="no widget found for this moment", t_total_ms=_ms(t_start))
        _fire_event(ev)
        return {"error": "no widget found for this moment", "raw": raw[:400]}
    # The grid ceiling exists to keep a freshly generated sheet small. A refinement starts from
    # a sheet the learner already has, so clamping there would silently delete their rows.
    if source is None:
        spec = _clamp_spreadsheet(spec)
    if not valid(spec):
        ev.update(spec_valid=False, widget_kind=spec.get("widget", "none"),
                  error="invalid normalized widget", t_total_ms=_ms(t_start))
        _fire_event(ev)
        return {"error": "the widget could not be validated"}
    refinement_error = _refinement_widget_type_error(source, spec)
    if refinement_error is not None:
        ev.update(spec_valid=False, widget_kind=spec.get("widget", "none"),
                  error=refinement_error, t_total_ms=_ms(t_start))
        _fire_event(ev)
        return {"error": refinement_error}
    spec["time"] = req.time
    spec["frame"] = fr["file"]
    spec["user_made"] = True
    _cache_put(h, req.video, spec)
    ev.update(spec_valid=True, widget_kind=spec.get("widget"), t_total_ms=_ms(t_start))
    _fire_event(ev)
    out = _persisted(spec, req.video, owner, ev, req.replaces, req.replaces_key)
    return _with_billing(out, req.cloud or metered, model_name, credits_left)


class RegionAsk(BaseModel):
    text: str = ""
    time: float
    x: float  # region in normalized [0,1] video coords
    y: float
    w: float
    h: float
    ask: str = ""
    video: str = DEFAULT_VIDEO
    cloud: bool = False
    engine: str = ""
    model: str = ""


@app.post("/api/region")
def make_region_widget(req: RegionAsk, authorization: str | None = Header(default=None),
                       origin: str | None = Header(default=None),
                       country: str | None = Header(default=None, alias="X-Country-Code"),
                       cf_country: str | None = Header(default=None, alias="CF-IPCountry")):
    """Click-the-whiteboard: crop what the student pointed at, make THAT alive."""
    from PIL import Image

    t_start = time.perf_counter()
    country_code = country_from_headers(country, cf_country)
    _collect_transcript(req.video)
    if not req.text.strip():
        req.text = _window_around(req.video, req.time)
    fr = nearest_frame(req.video, req.time)
    if fr is None:
        return _no_manifest(req.video, req.time, "region",
                            {"country_code": country_code})
    try:
        use, metered, model_name, handle = _pick_engine(req, authorization, origin)
    except CloudUnavailable as e:
        return _refused(e)
    limited = _byok_limited(req, handle, authorization, origin)
    if limited:
        return limited
    ev = {"handle": handle, "video_id": req.video, "t_s": req.time,
          "frame_file": fr["file"], "kind": "region", "model": model_name}
    _apply_meta(ev, req, metered, country_code)
    owner = _owner_for(authorization)

    genre = _genre_for(req.video, req.text)
    t0 = time.perf_counter()
    h = _region_hash(req.video, fr["file"], req.x, req.y, req.w, req.h, genre, model_name)
    cands = [h] if genre == Genre.GENERAL else [
        h, _region_hash(req.video, fr["file"], req.x, req.y, req.w, req.h, None, model_name)]
    cached = _cache_get_first(cands)
    ev["t_cache_lookup_ms"] = _ms(t0)
    if cached is not None:
        ev.update(cache_hit=True, spec_valid=("widget" in cached),
                  widget_kind=cached.get("widget", "answer"),
                  t_backend_ask_ms=0, t_parse_validate_ms=0, t_total_ms=_ms(t_start))
        _fire_event(ev)
        balance = _credits(handle) if (metered and _db is not None) else None
        out = _persisted(cached, req.video, owner, ev)
        return _with_billing({**out, "cached": True}, req.cloud or metered, model_name, balance)
    ev["cache_hit"] = False

    src = _frame_path(ev, req.video, fr)
    if not src.exists():
        ev.update(spec_valid=False, error="frames missing on disk", t_total_ms=_ms(t_start))
        _fire_event(ev)
        return _no_keyframes("region")
    img = Image.open(src)
    W, H = img.size
    pad = 0.12  # a little context around the selection
    x0 = max(0, (req.x - pad * req.w) * W)
    y0 = max(0, (req.y - pad * req.h) * H)
    x1 = min(W, (req.x + req.w * (1 + pad)) * W)
    y1 = min(H, (req.y + req.h * (1 + pad)) * H)
    crop = img.crop((int(x0), int(y0), int(x1), int(y1)))
    if crop.width < 480:  # upscale tiny selections so the VLM can read them
        s = 480 / crop.width
        crop = crop.resize((480, int(crop.height * s)))
    crops = _safe_data_path(req.video, "crops")
    crops.mkdir(exist_ok=True)
    path = _safe_data_path(req.video, "crops",
                           f"c_{int(req.time)}_{int(req.x * 100)}_{int(req.y * 100)}.jpg")
    crop.convert("RGB").save(path, quality=88)

    context = (
        f'Teacher is saying: "{req.text[:1000]}"\n\n'
        "The image is the EXACT region of the screen the student just circled — "
        "they want THIS drawing/figure/equation to come alive as a widget."
        + (f' They added: "{req.ask[:200]}"' if req.ask else "")
        + "\nEmit the concept spec JSON for what is in this region."
    )
    credits_left: int | None = None
    if metered and _db is not None:
        credits_left = _db.spend_credit(handle, model_name, 1)
        if credits_left is None:
            return _out_of_credits(handle)
    t0 = time.perf_counter()
    try:
        raw = use.ask(path, context, system=compose_system(genre))
    except Exception as e:
        if metered and _db is not None and credits_left is not None:
            _db.refund_credit(handle, model_name, 1)
        _record_attempts(ev, use)
        ev.update(spec_valid=False, error=_redacted_error(e, handle, 200),
                  t_backend_ask_ms=_ms(t0), t_total_ms=_ms(t_start))
        _fire_event(ev)
        readable = _ask_failure(e, model_name)
        if readable is not None:
            return readable
        raise
    _record_attempts(ev, use)
    ev["t_backend_ask_ms"] = _ms(t0)

    t0 = time.perf_counter()
    spec = extract_json(raw)
    is_valid = valid(spec)
    ev["t_parse_validate_ms"] = _ms(t0)

    if spec is None or not is_valid:
        answer = (spec or {}).get("explanation") or ""
        if answer:
            out = {"answer": answer, "time": req.time}
            _cache_put(h, req.video, out)
            ev.update(spec_valid=False, widget_kind="answer", t_total_ms=_ms(t_start))
            _fire_event(ev)
            return _with_billing(out, req.cloud or metered, model_name, credits_left)
        ev.update(spec_valid=False, widget_kind="none",
                  error="couldn't read that region", t_total_ms=_ms(t_start))
        _fire_event(ev)
        return {"error": "couldn't read that region", "raw": raw[:300]}
    spec = _clamp_spreadsheet(spec)
    spec["time"] = req.time
    spec["frame"] = fr["file"]
    spec["user_made"] = True
    _cache_put(h, req.video, spec)
    ev.update(spec_valid=True, widget_kind=spec.get("widget"), t_total_ms=_ms(t_start))
    _fire_event(ev)
    out = _persisted(spec, req.video, owner, ev)
    return _with_billing(out, req.cloud or metered, model_name, credits_left)


CAPTURE_MAX_BYTES = 8 * 1024 * 1024
CAPTURE_MIN_PX = 480          # below this the VLM can't read code or equations
CAPTURE_GRID_S = 10           # ingest.py's sampling floor
MIN_REGION = 0.01


class FrameAsk(BaseModel):
    video: str
    time: float
    image: str               # data URL or bare base64, captured from the caller's own player
    text: str = ""           # transcript window around `time`
    ask: str = ""
    x: float | None = None   # optional region within the capture, normalized 0..1
    y: float | None = None
    w: float | None = None
    h: float | None = None
    cloud: bool = False
    engine: str = ""         # an id from /api/engines; never a url
    model: str = ""


def _moment_key(video: str, t: float) -> str:
    """Cache identity of a moment. A processed video has canonical keyframe names, so a capture
    keys the same as /api/region there and the two share one entry. An unprocessed video has no
    manifest to align to, so quantize instead — otherwise every float timestamp is its own key
    and no two learners ever share an inference."""
    fr = nearest_frame(video, t)
    return fr["file"] if fr is not None else f"t_{int(t // CAPTURE_GRID_S) * CAPTURE_GRID_S}"


def _decode_capture(data: str):
    from PIL import Image

    encoded = data.split(",", 1)[1] if data.startswith("data:") else data
    raw = base64.b64decode(encoded, validate=True)
    if len(raw) > CAPTURE_MAX_BYTES:
        raise ValueError("capture too large")
    img = Image.open(io.BytesIO(raw))
    img.load()
    return img.convert("RGB")


def _capture_region(img, req: FrameAsk):
    """The pad-and-upscale of /api/region, applied to a caller-supplied frame."""
    if req.x is None or req.y is None or req.w is None or req.h is None:
        return img, ""
    if req.w < MIN_REGION or req.h < MIN_REGION:
        return img, ""
    x, y = max(0.0, min(1.0, req.x)), max(0.0, min(1.0, req.y))
    w, h = min(req.w, 1.0 - x), min(req.h, 1.0 - y)
    if w < MIN_REGION or h < MIN_REGION:
        return img, ""
    W, H = img.size
    pad = 0.12
    crop = img.crop((int(max(0, (x - pad * w) * W)), int(max(0, (y - pad * h) * H)),
                     int(min(W, (x + w * (1 + pad)) * W)), int(min(H, (y + h * (1 + pad)) * H))))
    if crop.width < CAPTURE_MIN_PX:
        crop = crop.resize((CAPTURE_MIN_PX, max(1, int(crop.height * CAPTURE_MIN_PX / crop.width))))
    return crop, f"{x:.2f},{y:.2f},{w:.2f},{h:.2f}"


@app.post("/api/frame-widget")
def make_frame_widget(req: FrameAsk, authorization: str | None = Header(default=None),
                      origin: str | None = Header(default=None),
                      country: str | None = Header(default=None, alias="X-Country-Code"),
                      cf_country: str | None = Header(default=None, alias="CF-IPCountry")):
    """Widget from a frame the caller captured itself — the browser extension's path, where the
    learner's own player is the only place that frame exists. Unlike /api/region there is no
    server-side keyframe to crop, so the image rides along with the request and the video needs
    no ingest at all."""
    t_start = time.perf_counter()
    country_code = country_from_headers(country, cf_country)
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", req.video):
        return JSONResponse(status_code=400, content={"error": "not a YouTube video id"})
    _collect_transcript(req.video)
    if not req.text.strip():
        req.text = _window_around(req.video, req.time)
    try:
        img = _decode_capture(req.image)
    except Exception:
        return JSONResponse(status_code=400, content={"error": "unreadable capture"})

    try:
        use, metered, model_name, handle = _pick_engine(req, authorization, origin)
    except CloudUnavailable as e:
        return _refused(e)
    limited = _byok_limited(req, handle, authorization, origin)
    if limited:
        return limited

    key = _moment_key(req.video, req.time)
    crop, box = _capture_region(img, req)
    ev = {"handle": handle, "video_id": req.video, "t_s": req.time, "frame_file": key,
          "kind": "capture", "model": model_name, "frame_source": "client",
          "capture_px": f"{crop.width}x{crop.height}"}
    _apply_meta(ev, req, metered, country_code)
    owner = _owner_for(authorization)
    genre = _genre_for(req.video, req.text)

    t0 = time.perf_counter()
    if (box and req.x is not None and req.y is not None
            and req.w is not None and req.h is not None):
        h = _region_hash(req.video, key, req.x, req.y, req.w, req.h, genre, model_name)
    else:
        h = _prompt_hash(req.video, key, req.text[:1000], genre, model_name)
    cached = _cache_get(h)
    ev["t_cache_lookup_ms"] = _ms(t0)
    if cached is not None:
        ev.update(cache_hit=True, spec_valid=("widget" in cached),
                  widget_kind=cached.get("widget", "answer"),
                  t_backend_ask_ms=0, t_parse_validate_ms=0, t_total_ms=_ms(t_start))
        _fire_event(ev)
        balance = _credits(handle) if (metered and _db is not None) else None
        out = _persisted(cached, req.video, owner, ev)
        return _with_billing({**out, "cached": True}, req.cloud or metered, model_name, balance)
    ev["cache_hit"] = False

    captures = _safe_data_path(req.video, "captures")
    captures.mkdir(parents=True, exist_ok=True)
    path = _safe_data_path(req.video, "captures", f"c_{int(req.time)}_{h[:12]}.jpg")
    crop.save(path, quality=88)

    context = (
        f'Teacher is saying: "{req.text[:1000]}"\n\n'
        + ("The image is the EXACT region of the screen the student just circled — they want "
           "THIS drawing/figure/equation to come alive as a widget."
           if box else
           "The image is the frame the student is looking at right now.")
        + (f' They added: "{req.ask[:200]}"' if req.ask else "")
        + "\nEmit the concept spec JSON for what is on screen."
    )
    credits_left: int | None = None
    if metered and _db is not None:
        credits_left = _db.spend_credit(handle, model_name, 1)
        if credits_left is None:
            return _out_of_credits(handle)
    t0 = time.perf_counter()
    try:
        raw = use.ask(path, context, system=compose_system(genre))
    except Exception as e:
        if metered and _db is not None and credits_left is not None:
            _db.refund_credit(handle, model_name, 1)
        _record_attempts(ev, use)
        ev.update(spec_valid=False, error=_redacted_error(e, handle, 200),
                  t_backend_ask_ms=_ms(t0), t_total_ms=_ms(t_start))
        _fire_event(ev)
        readable = _ask_failure(e, model_name)
        if readable is not None:
            return readable
        raise
    _record_attempts(ev, use)
    ev["t_backend_ask_ms"] = _ms(t0)

    t0 = time.perf_counter()
    spec = extract_json(raw)
    is_valid = valid(spec)
    ev["t_parse_validate_ms"] = _ms(t0)

    if spec is None or not is_valid:
        answer = (spec or {}).get("explanation") or ""
        if answer:
            out = {"answer": answer, "time": req.time}
            _cache_put(h, req.video, out)
            ev.update(spec_valid=False, widget_kind="answer", t_total_ms=_ms(t_start))
            _fire_event(ev)
            return _with_billing(out, req.cloud or metered, model_name, credits_left)
        ev.update(spec_valid=False, widget_kind="none",
                  error="couldn't read that frame", t_total_ms=_ms(t_start))
        _fire_event(ev)
        return {"error": "couldn't read that frame", "raw": raw[:300]}
    spec = _clamp_spreadsheet(spec)
    spec["time"] = req.time
    spec["frame"] = key
    spec["user_made"] = True
    spec["source"] = "extension"
    _cache_put(h, req.video, spec)
    ev.update(spec_valid=True, widget_kind=spec.get("widget"), t_total_ms=_ms(t_start))
    _fire_event(ev)
    out = _persisted(spec, req.video, owner, ev)
    return _with_billing(out, req.cloud or metered, model_name, credits_left)


def _attribution(owner: str, caller: str) -> dict[str, object]:
    """Enough to tell your own moments from everyone else's, and no more.

    The raw owner is a Supabase uuid or an email, so it stays server-side — a public timeline
    has no business naming the people on it. When sharing arrives, a display name belongs here
    only for owners who have chosen to publish one.
    """
    if owner and owner == caller:
        return {"mine": True, "by": "you"}
    if owner == widget_store.GUEST_OWNER:
        return {"mine": False, "by": "a guest"}
    return {"mine": False, "by": "another learner"}


# --- client-executed models: the key and the frame stay in the browser ------------------------
# A learner's own provider key is theirs; holding it here to make the call on their behalf is the
# one thing that cannot be undone later. So for BYOK (and, next, a local LM Studio/Ollama server)
# the server hands out the prompt and takes the model's answer back, while the browser makes the
# request. Nothing in between carries a credential, and no captured frame is uploaded.
#
# The prompt is still authored and versioned here: the client relays it, it does not contain it.
_PREPARED_TTL_S = 600
_PREPARED_MAX = 512


class _Prepared(TypedDict):
    video: str
    time: float
    key: str
    hash: str
    model: str
    handle: str
    owner: str
    t_start: float
    expires_at: float
    inference_method: str
    provider: str
    country_code: str


_prepared: dict[str, _Prepared] = {}
_prepared_lock = threading.Lock()
CLIENT_ENGINES = ("lmstudio", "ollama")
_OUTPUT_MAX_CHARS = 200_000


class PrepareAsk(BaseModel):
    video: str
    time: float = 0
    text: str = ""
    ask: str = ""
    engine: str            # byok:<provider>, lmstudio or ollama — never a url
    model: str = ""
    x: float | None = None  # optional region within the caller's own capture, normalized 0..1
    y: float | None = None
    w: float | None = None
    h: float | None = None


class FinalizeAsk(BaseModel):
    request_id: str
    output: str = ""


def _client_endpoint(engine: str) -> dict[str, object] | None:
    """Where the caller's own key or local server lives. A model endpoint is not a credential;
    the key that opens it never reaches this function."""
    if engine.startswith("byok:"):
        provider = BYOK_PROVIDERS.get(engine.split(":", 1)[1])
        if provider is None:
            return None
        return {"engine": engine, "label": provider["label"], "base_url": provider["base_url"],
                "auth": provider["auth"], "model": provider["default_model"]}
    if engine in CLIENT_ENGINES:
        return {"engine": engine, "label": engine, "auth": "none", "model": "",
                "base_url": LMSTUDIO_URL if engine == "lmstudio" else OLLAMA_URL}
    return None


def _normalized_box(req: PrepareAsk) -> tuple[float, float, float, float] | None:
    """The same clamp /api/frame-widget applies before hashing a region, without the image."""
    if req.x is None or req.y is None or req.w is None or req.h is None:
        return None
    if req.w < MIN_REGION or req.h < MIN_REGION:
        return None
    x, y = max(0.0, min(1.0, req.x)), max(0.0, min(1.0, req.y))
    w, h = min(req.w, 1.0 - x), min(req.h, 1.0 - y)
    if w < MIN_REGION or h < MIN_REGION:
        return None
    return x, y, w, h


@app.post("/api/frame-widget/prepare")
def prepare_frame_widget(req: PrepareAsk, authorization: str | None = Header(default=None),
                         origin: str | None = Header(default=None),
                         country: str | None = Header(default=None, alias="X-Country-Code"),
                         cf_country: str | None = Header(default=None, alias="CF-IPCountry")):
    """The prompt for a frame the caller already has, and where to send it themselves."""
    country_code = country_from_headers(country, cf_country)
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", req.video):
        return JSONResponse(status_code=400, content={"error": "not a YouTube video id"})
    endpoint = _client_endpoint(req.engine)
    if endpoint is None:
        return JSONResponse(status_code=400,
                            content={"error": f"{req.engine!r} is not a client-executed engine"})
    try:
        handle = _byo_handle(authorization, origin)
    except CloudUnavailable as e:
        return _refused(e)
    retry_after = _byok_analysis_limiter.hit(handle)
    if retry_after is not None:
        return _too_many(retry_after, "requests with your own key")

    _collect_transcript(req.video)
    if not req.text.strip():
        req.text = _window_around(req.video, req.time)
    genre = _genre_for(req.video, req.text)
    model = req.model or str(endpoint["model"])
    key = _moment_key(req.video, req.time)
    box = _normalized_box(req)
    h = (_region_hash(req.video, key, *box, genre, model) if box
         else _prompt_hash(req.video, key, req.text[:1000], genre, model))
    owner = _owner_for(authorization)

    method, provider = _inference_meta(req, False)
    cached = _cache_get(h)
    if cached is not None:
        ev = {"handle": handle, "video_id": req.video, "t_s": req.time, "frame_file": key,
              "kind": "capture", "model": model, "frame_source": "client", "cache_hit": True,
              "spec_valid": "widget" in cached, "widget_kind": cached.get("widget", "answer"),
              "t_total_ms": 0}
        _apply_meta(ev, req, False, country_code)
        _fire_event(ev)
        return {"cached": True, "result": _persisted(cached, req.video, owner, ev),
                "prompt_version": PROMPT_VERSION, "model": model}

    context = (
        f'Teacher is saying: "{req.text[:1000]}"\n\n'
        + ("The image is the EXACT region of the screen the student just circled — they want "
           "THIS drawing/figure/equation to come alive as a widget."
           if box else
           "The image is the frame the student is looking at right now.")
        + (f' They added: "{req.ask[:200]}"' if req.ask else "")
        + "\nEmit the concept spec JSON for what is on screen."
    )
    request_id = secrets.token_urlsafe(18)
    now = time.time()
    with _prepared_lock:
        for stale in [sid for sid, held in _prepared.items() if held["expires_at"] <= now]:
            _prepared.pop(stale, None)
        while len(_prepared) >= _PREPARED_MAX:
            _prepared.pop(next(iter(_prepared)), None)
        _prepared[request_id] = {
            "video": req.video, "time": req.time, "key": key, "hash": h, "model": model,
            "handle": handle, "owner": owner, "t_start": time.perf_counter(),
            "expires_at": now + _PREPARED_TTL_S, "inference_method": method,
            "provider": provider, "country_code": country_code,
        }
    return {
        "request_id": request_id,
        "prompt_version": PROMPT_VERSION,
        "system": compose_system(genre),
        "user": context,
        "model": model,
        "endpoint": endpoint,
        # OpenAI-compatible providers can be held to JSON; the prompt already asks for only that.
        "response_format": {"type": "json_object"},
        "expires_at": now + _PREPARED_TTL_S,
    }


@app.post("/api/frame-widget/finalize")
def finalize_frame_widget(req: FinalizeAsk, authorization: str | None = Header(default=None),
                          origin: str | None = Header(default=None)):
    """The model's answer, brought back for the validation, caching and rendering it is not
    allowed to skip — the client that made the call is not trusted with the spec."""
    with _prepared_lock:
        held = _prepared.pop(req.request_id, None)
    if held is None:
        return JSONResponse(status_code=410, content={"error": "this request expired — ask again"})
    if held["expires_at"] <= time.time():
        return JSONResponse(status_code=410, content={"error": "this request expired — ask again"})
    if len(req.output) > _OUTPUT_MAX_CHARS:
        return JSONResponse(status_code=413, content={"error": "that answer is too large"})
    try:
        handle = _byo_handle(authorization, origin)
    except CloudUnavailable as e:
        return _refused(e)
    if handle != held["handle"]:
        return JSONResponse(status_code=403, content={"error": "that request belongs to someone else"})

    video, at = held["video"], held["time"]
    ev: dict[str, object] = {"handle": handle, "video_id": video, "t_s": at,
                             "frame_file": held["key"], "kind": "capture",
                             "model": held["model"], "frame_source": "client",
                             "cache_hit": False, "t_total_ms": _ms(held["t_start"]),
                             "inference_method": held.get("inference_method", "unknown"),
                             "provider": held.get("provider", ""),
                             "country_code": held.get("country_code", "unknown")}
    spec = extract_json(req.output)
    if spec is None or not valid(spec):
        answer = (spec or {}).get("explanation") or ""
        if answer:
            out = {"answer": answer, "time": at}
            _cache_put(held["hash"], video, out)
            ev.update(spec_valid=False, widget_kind="answer")
            _fire_event(ev)
            return out
        ev.update(spec_valid=False, widget_kind="none", error="couldn't read that frame")
        _fire_event(ev)
        return {"error": "couldn't read that frame", "raw": req.output[:300]}

    spec = _clamp_spreadsheet(spec)
    spec["time"] = at
    spec["user_made"] = True
    spec["source"] = "extension"
    _cache_put(held["hash"], video, spec)
    ev.update(spec_valid=True, widget_kind=spec.get("widget"))
    _fire_event(ev)
    return _persisted(spec, video, held["owner"], ev)


@app.get("/api/saved-widgets")
def saved_widgets(video: str = DEFAULT_VIDEO,
                  authorization: str | None = Header(default=None)):
    """Everything generated for this video, for the timeline to merge with concepts.json.
    Public, so it carries only what the widget kit renders — never who saved it."""
    caller = _owner_for(authorization)
    try:
        return [{**{k: v for k, v in row.items() if k != "owner"},
                 **_attribution(row.get("owner", ""), caller)}
                for row in widget_store.load(video)]
    except widget_store.BadVideoId:
        return JSONResponse(status_code=400, content={"error": "unusable video id"})
    except widget_store.StoreUnavailable as e:
        print(f"! saved widgets unavailable: {redact(e, 200)}")
        return JSONResponse(status_code=503, content={"error": "saved widgets are unavailable right now"})


def _moments_for(video: str) -> list[dict[str, object]]:
    try:
        base = json.loads(_safe_data_path(video, "concepts.json").read_text())
    except (OSError, ValueError):
        base = []
    try:
        saved = widget_store.load(video)
    except widget_store.StoreUnavailable:
        saved = []
    return [c for c in [*(base if isinstance(base, list) else []), *saved] if isinstance(c, dict)]


def _local_frame(video: str, concept: dict[str, object]) -> Path | None:
    """Disk or the bucket only: an export must never start a yt-dlp download per card."""
    name = concept.get("frame")
    if not isinstance(name, str) or not re.fullmatch(r"[\w.-]+\.jpg", name):
        near = nearest_frame(video, float(cast(float | int, concept["time"])))
        if near is None:
            return None
        name = near["file"]
    path, source, _ = resolve_frame(_safe_data_path(video, "frames", name), video)
    return path if source in ("local", "remote") else None


@app.get("/api/anki")
def export_anki(video: str = DEFAULT_VIDEO, t: list[float] = Query(default=[])):
    """An Anki .apkg of this video's moments — the ones at `t` (repeatable), or all of them."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video or ""):
        return JSONResponse(status_code=400, content={"error": f"unusable video id: {video!r}"})
    moments = anki.pick_moments(_moments_for(video), t)
    if not moments:
        return JSONResponse(status_code=404, content={"error": "no moments to export"})
    try:
        title = load_video_meta(_safe_data_path(video, "metadata.json").parent).title or video
    except (ArtifactError, OSError, ValueError):
        title = video
    deck = anki.build_deck(video, title, moments,
                           quote_for=lambda at: _window_around(video, at, span=15.0),
                           frame_for=lambda c: _local_frame(video, c))
    suffix = f"-{int(t[0])}s" if len(t) == 1 else ""
    return Response(deck, media_type="application/apkg", headers={
        "Content-Disposition": f'attachment; filename="8kedu-{video}{suffix}.apkg"'})


def _language_video(video: str) -> Path | None:
    for name in ("video.mp4", "video.mkv", "video.webm"):
        try:
            path = _safe_data_path(video, name)
        except ValueError:
            return None
        if path.is_file():
            return path
    return None


def _manifest_frame_path(video: str, frame: Frame | None) -> Path | None:
    if frame is None:
        return None
    name = frame["file"]
    if not re.fullmatch(r"[\w.-]+\.jpg", name):
        return None
    try:
        path, source, _ = resolve_frame(_safe_data_path(video, "frames", name), video)
    except (ValueError, OSError):
        return None
    return path if source in ("local", "remote") else None


def _cue_end(cues: list[Cue], t: float) -> float:
    for cue in cues:
        if cue["start"] - 0.01 <= t <= cue["end"] + 0.01 and cue["end"] > t:
            return min(cue["end"], t + 12.0)
    return t + 4.0


@app.get("/api/anki/deck")
def export_language_anki(video: str = DEFAULT_VIDEO):
    """An Anki .apkg of language cards built from this video's transcript and keyframes."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video or ""):
        return JSONResponse(status_code=400, content={"error": f"unusable video id: {video!r}"})
    try:
        video_dir = _safe_data_path(video, "metadata.json").parent
    except ValueError:
        return JSONResponse(status_code=400, content={"error": f"unusable video id: {video!r}"})
    try:
        meta = load_video_meta(video_dir)
    except (ArtifactError, OSError, ValueError):
        meta = VideoMeta()
    detected = meta if meta.subject.strip() else detect_subject(meta, heuristic_only=True)
    if detected.subject not in (SUBJECT_LESSON, SUBJECT_IMMERSION):
        return JSONResponse(status_code=404, content={"error": "not a language video"})
    try:
        cues = load_cues(video_dir)
    except (ArtifactError, OSError, ValueError):
        cues = []
    frames = frames_for(video)
    cards = generate_cards(
        cues, frames, source=video, target_language=detected.target_language,
    )
    title = detected.title or video
    video_path = _language_video(video)
    clips: dict[float, Path | None] = {}
    with tempfile.TemporaryDirectory() as tmp:
        edges: dict[int, tuple[Path | None, Path | None]] = {}
        for card in cards:
            image = _manifest_frame_path(video, nearest_manifest_frame(frames, card.time))
            if card.time not in clips:
                if video_path is None:
                    clips[card.time] = None
                else:
                    dest = Path(tmp) / f"clip_{int(card.time * 10):07d}.mp3"
                    clips[card.time] = clip_audio(
                        video_path, card.time, _cue_end(cues, card.time), dest=dest,
                    )
            edges[id(card)] = (clips[card.time], image)
        empty: tuple[Path | None, Path | None] = (None, None)
        deck = anki.build_language_deck(
            cards, title, media_for=lambda card: edges.get(id(card), empty),
        )
    return Response(deck, media_type="application/apkg", headers={
        "Content-Disposition": f'attachment; filename="8kedu-{video}-language.apkg"'})


MAX_CUES = 20000
MAX_CUE_CHARS = 500


class TranscriptPost(BaseModel):
    video: str
    cues: list[dict[str, object]]


def _transcript_path(video: str) -> Path:
    return _safe_data_path(video, "transcript.json")


def _store_transcript(video: str, found: Mapping[str, object]) -> None:
    """Disk first — every existing reader goes through the file — then Postgres, so another
    machine never has to spend the service's bandwidth on this video again."""
    try:
        path = _transcript_path(video)
    except ValueError:
        return
    try:
        cues = normalize_cues(found.get("cues"))
    except ArtifactInvalid as error:
        partial = error.partial if isinstance(error.partial, list) else []
        cues = [cast(Cue, cue) for cue in partial if isinstance(cue, dict)]
    if not path.exists():
        try:
            write_cues(path.parent, cues)
        except (OSError, ValueError) as error:
            print(f"! could not write {path}: {redact(error, 200)}")
    if not _db:
        return
    try:
        _db.put_transcript(video, cues, provenance="grabber",
                           language=_found_str(found, "language"),
                           title=_found_str(found, "title"),
                           channel=_found_str(found, "channel"),
                           grabber_source=_found_str(found, "source"))
    except Exception as error:  # noqa: BLE001 - collection must not depend on the database
        print(f"! transcript not stored for {video}: {redact(error, 120)}")


def _found_str(found: Mapping[str, object], key: str) -> str:
    value = found.get(key)
    return value if isinstance(value, str) else ""


def _window_around(video: str, time_s: float, span: float = 35.0) -> str:
    """What the teacher was saying around this moment. The video page usually sends this, but on a
    lecture nobody has processed it loads an empty transcript and sends nothing — so the first
    question on a fresh video would otherwise reach the model with no context at all."""
    try:
        cues = load_cues(_transcript_path(video).parent)
    except (ArtifactError, OSError, ValueError):
        return ""
    near = [c["text"] for c in cues if abs(c["start"] - time_s) < span]
    return " ".join(t for t in near if t)[:1000]


def _ensure_transcript(video: str) -> list[Cue]:
    """Cues for a video: disk, then the database, then the grabber service.

    Returns [] rather than raising — a missing transcript degrades the answer, it does not
    break the request that wanted one.
    """
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video or ""):
        return []
    try:
        path = _transcript_path(video)
        if path.exists():
            try:
                return load_cues(path.parent)
            except (ArtifactError, OSError, ValueError):
                pass
    except ValueError:
        return []
    if _db:
        try:
            held_raw = _db.get_transcript(video)
        except Exception:  # noqa: BLE001 - an unreachable database is not an error here
            held_raw = None
        held: list[Cue] = []
        if isinstance(held_raw, list) and held_raw:
            try:
                held = normalize_cues(held_raw)
            except ArtifactInvalid as error:
                partial = error.partial if isinstance(error.partial, list) else []
                held = [cast(Cue, cue) for cue in partial if isinstance(cue, dict)]
        if held:
            _store_transcript(video, {"cues": held})
            return held
    collected = catalog_api.transcript(video)
    if collected is not None and collected:
        try:
            return normalize_cues(collected)
        except ArtifactInvalid as error:
            partial = error.partial if isinstance(error.partial, list) else []
            return [cast(Cue, cue) for cue in partial if isinstance(cue, dict)]
    if not transcripts.claim(video):
        _transcript_miss[video] = ("YouTube has no captions for it" if transcripts._recently_absent(video)
                                   else "it is still being fetched — try again in a moment")
        return []
    try:
        found = transcripts.fetch(video)
    except transcripts.Unavailable as error:
        print(f"! no transcript for {video}: {redact(error, 160)}")
        if error.status in (401, 403):
            _transcript_miss[video] = "the transcript service refused our key"
        elif error.status in (None, 502):
            _transcript_miss[video] = "the transcript service had nothing for it"
        else:
            _transcript_miss[video] = "the transcript service could not fetch it right now"
        return []
    finally:
        transcripts.release(video)
    _transcript_miss.pop(video, None)
    _store_transcript(video, found)
    return list(found["cues"])


# Why the last fetch for a video came back empty. Without it every failure — a refused key, a
# video with no captions — reached the learner as "this video hasn't been processed yet".
_transcript_miss: dict[str, str] = {}


def _no_transcript(video: str) -> dict[str, object]:
    why = _transcript_miss.get(video, "the transcript service had nothing for it")
    return {"error": f"couldn't get this lecture's transcript: {why}", "need_transcript": True}


def _collect_transcript(video: str) -> None:
    """Fire-and-forget: a learner making a widget should never wait on, or be failed by, a
    transcript they did not ask for."""
    if not transcripts.VIDEO_ID.fullmatch(video or ""):
        return
    try:
        if _transcript_path(video).exists():
            return
    except ValueError:
        return
    threading.Thread(target=_ensure_transcript, args=(video,), daemon=True).start()


@app.get("/api/transcript/have")
def have_transcript(video: str):
    """Whether this lecture's transcript is already held, without fetching one.

    The assistant asks this on open so it can offer to pull the transcript rather than
    silently spending a live fetch — those cost the grabber service real proxy bandwidth.
    """
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video or ""):
        return {"video": video, "have": False, "cues": 0}
    try:
        path = _transcript_path(video)
        if path.exists():
            cues = load_cues(path.parent)
            return {"video": video, "have": bool(cues), "cues": len(cues), "where": "disk"}
    except (ArtifactError, OSError, ValueError):
        pass
    if _db:
        try:
            held = _db.get_transcript(video)
            if held:
                return {"video": video, "have": True, "cues": len(held), "where": "database"}
        except Exception:  # noqa: BLE001 - an unreachable database is not an answer
            pass
    collected = catalog_api.transcript(video)
    if collected is not None and collected:
        return {"video": video, "have": True, "cues": len(collected), "where": "catalog"}
    return {"video": video, "have": False, "cues": 0}


@app.get("/api/transcript")
def get_transcript(video: str):
    """Cues for a video, whether ingest.py wrote them or an extension contributed them."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video):
        return JSONResponse(status_code=400, content={"error": "not a YouTube video id"})
    cues = _ensure_transcript(video)
    if cues:
        return {"video": video, "cues": cues}
    return JSONResponse(status_code=404, content={**_no_transcript(video), "video": video})


@app.post("/api/transcript")
def put_transcript(req: TranscriptPost):
    """Extensions read YouTube's own caption track in-page, which is the only place an
    unprocessed video's transcript exists. Persisting it here is what lets the dashboard show a
    study guide for a video nobody has run ingest.py over.

    Never overwrites: a pipeline transcript is deduped and chaptered, so a later contribution
    must not be able to replace it."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", req.video):
        return JSONResponse(status_code=400, content={"error": "not a YouTube video id"})
    dest = _safe_data_path(req.video, "transcript.json")
    if dest.exists():
        return {"video": req.video, "stored": False, "reason": "already have one"}
    cues: list[Cue] = []
    for cue in req.cues[:MAX_CUES]:
        try:
            text = str(cue["text"]).strip()[:MAX_CUE_CHARS]
            start = float(cast(float | int | str, cue["start"]))
        except (KeyError, TypeError, ValueError):
            continue
        if text:
            try:
                end_value = cue.get("end", start)
                end = start if end_value is None else float(
                    cast(float | int | str, end_value))
            except (TypeError, ValueError):
                end = start
            cues.append({"start": round(start, 2), "end": round(end, 2), "text": text})
    if not cues:
        return JSONResponse(status_code=400, content={"error": "no usable cues"})
    try:
        write_cues(dest.parent, cues)
    except (OSError, ValueError) as e:
        print(f"! could not store transcript for {req.video}: {redact(e, 200)}")
        return JSONResponse(status_code=503, content={"error": "could not store the transcript"})
    return {"video": req.video, "stored": True, "cues": len(cues)}


class FlagUpdate(BaseModel):
    guest_saves: bool | None = None


@app.get("/api/flags")
def get_flags():
    return flags.load()


@app.post("/api/flags")
def set_flags(req: FlagUpdate, authorization: str | None = Header(default=None)):
    """Team members only — a guest flipping the guest-saves flag would defeat the point."""
    if _team_member(authorization) is None:
        return JSONResponse(status_code=403,
                            content={"error": "only the team can change this"})
    changes = req.model_dump(exclude_none=True)
    if not changes:
        return flags.load()
    try:
        return flags.update(changes)
    except OSError as e:
        print(f"! could not save flags: {redact(e, 200)}")
        return JSONResponse(status_code=503, content={"error": "could not save flags"})


@app.get("/api/info")
def get_info():
    return info


@app.get("/health")
@app.get("/api/health")
def get_health():
    return health.payload()


# ---------- live ingest: drop a YouTube URL → ingest + analyze → widgets ----------
ROOT = Path(__file__).resolve().parent
_jobs: dict[str, dict[str, object]] = {}
_jobs_lock = threading.Lock()


def _extract_id(v: str) -> str:
    m = re.search(r"(?:v=|youtu\.be/|/shorts/|/embed/)([A-Za-z0-9_-]{11})", v)
    return cast(str, m.group(1)) if m is not None else v.strip()


def _set_job(vid: str, **kw):
    with _jobs_lock:
        _jobs.setdefault(vid, {}).update(**kw)


def _needs_download(vd: Path) -> bool:
    """A committed frames.json with no jpgs beside it still needs the video — analyze.py would
    error on every frame and SystemExit into the job as a bare failure."""
    return not (vd / "frames.json").exists() or not any((vd / "frames").glob("*.jpg"))


def _owner_uid(handle: str) -> str | None:
    """The auth.users id behind an `auth-<uuid>` handle. The operator login has none."""
    uid = handle.removeprefix("auth-")
    return uid if handle.startswith("auth-") and re.fullmatch(r"[0-9a-f-]{36}", uid) else None


def _track_video(vid: str, status: str, owner: str | None = None, source: str = "pipeline") -> None:
    """Best-effort: the videos row's ownership columns only exist once the 8KE-32 migration
    is applied, and an ingest must keep working on a database that predates it."""
    if not _db:
        return
    try:
        if owner is not None or status == "processing":
            _db.record_video(vid, owner=owner, source=source, status=status)
        else:
            _db.set_video_status(vid, status)
    except Exception as e:  # noqa: BLE001
        print(f"! video row not updated for {vid}: {redact(e, 120)}")


_ingest_meta: dict[str, dict[str, str]] = {}


def _backend_inference(backend: str) -> tuple[str, str]:
    if backend == "openrouter":
        return "platform_free", _platform_provider()
    if backend in ("lmstudio", "ollama", "vllm", "mlx"):
        return "local", backend
    with _cloud_cfg_lock:
        cfg = dict(_cloud_cfg)
    if cfg.get("base_url", ""):
        return "custom", "custom"
    return "custom", backend


def _frames_count(vid: str, fallback: int) -> int:
    try:
        path = ROOT / "data" / vid / "frames.json"
        if path.exists():
            return len(load_frames(path.parent))
    except Exception:  # noqa: BLE001 - a missing manifest is not a telemetry failure
        pass
    return fallback


def _run_ingest(vid: str, url: str, limit: int, backend: str, on_fail=None,
                owner: str | None = None, source: str = "pipeline"):
    """on_fail runs when the job ends without widgets, so the learner gets their quota back.
    `owner` is an auth.users id; a pipeline video stays public whoever asked for it."""
    with _jobs_lock:
        meta = _ingest_meta.pop(vid, {})
    handle = meta.get("handle") or (f"auth-{owner}" if owner is not None else None)
    country_code = sanitize_country(meta.get("country_code"))
    method, provider = _backend_inference(backend)
    started = time.perf_counter()
    base_event: dict[str, object] = {
        "handle": handle, "video_id": vid, "model": backend,
        "inference_method": method, "provider": provider, "country_code": country_code,
        "metadata": {"source": source, "limit": limit},
    }
    _fire_usage({**base_event, "kind": "ingest_started", "status": "started"})
    _track_video(vid, "processing", owner, source)
    # An upload is already on disk: ingest.py cuts its keyframes instead of downloading.
    source_args = ["--file", url, "--id", vid] if source == "upload" else [url]
    ok = _ingest_and_analyze(vid, source_args, limit, backend)
    _track_video(vid, "ready" if ok else "failed")
    with _jobs_lock:
        job = dict(_jobs.get(vid) or {})
    _fire_usage({**base_event, "kind": "ingest_done", "status": "ok" if ok else "error",
                 "frames": _frames_count(vid, limit),
                 "duration_ms": int((time.perf_counter() - started) * 1000),
                 "error": job.get("error") if not ok else None})
    if not ok and on_fail:
        try:
            on_fail()
        except Exception as e:  # noqa: BLE001 - a lost refund must not mask the job's failure
            print(f"! ingest quota not refunded for {vid}: {redact(e, 120)}")


def _ingest_and_analyze(vid: str, source_args: list[str], limit: int, backend: str) -> bool:
    py = sys.executable
    # cloud (OpenRouter) batches frames concurrently → a live drop finishes in ~30-60s,
    # vs. a sequential local reasoning model taking minutes. Fan out when on cloud.
    env = {**os.environ}
    with _cloud_cfg_lock:
        cfg = dict(_cloud_cfg)
    if cfg.get("base_url", ""):
        # custom endpoint (e.g. an in-house DGX) → analyze's generic OpenAI-compatible
        # backend, run host-side (the containment sandbox only allowlists OpenRouter).
        backend = "openai"
        env["KEDU_BASE_URL"] = cfg["base_url"]
        env["KEDU_MODEL"] = cfg.get("model") or "default"
        env["KEDU_API_KEY"] = cfg.get("api_key") or "none"
        env["KEDU_ALLOW_CLOUD"] = "1"
    if backend in ("openrouter", "openai"):
        env["KEDU_CONCURRENCY"] = env.get("KEDU_CONCURRENCY", "6")
    try:
        vd = ROOT / "data" / vid
        if _needs_download(vd):
            _set_job(vid, step="extracting keyframes" if "--file" in source_args
                     else "downloading video + transcript + keyframes")
            subprocess.run([py, "ingest.py", *source_args], cwd=ROOT, check=True, timeout=900, env=env)
        # Download stays host-side (YouTube CDN can't be allowlisted); the reasoning over
        # untrusted frames is the part worth containing. KEDU_CONTAINED=1 runs analyze.py
        # inside the Docker egress-allowlist sandbox (deploy/containment/) — cloud analog of
        # the OpenShell/scoutclaw demo. Off by default → the plain host path.
        contained = os.environ.get("KEDU_CONTAINED") == "1" and not cfg.get("base_url", "")
        _set_job(vid, step="analyzing frames → widgets" + (" (contained)" if contained else ""),
                 contained=contained)
        if contained:
            subprocess.run(["bash", "deploy/containment/analyze-contained.sh", vid, str(limit)],
                           cwd=ROOT, check=True, timeout=2400, env=env)
        else:
            subprocess.run([py, "analyze.py", "--backend", backend, f"--video={vid}", "--limit", str(limit)],
                           cwd=ROOT, check=True, timeout=2400, env=env)
        n = len(json.loads((vd / "concepts.json").read_text())) if (vd / "concepts.json").exists() else 0
        if n:
            _set_job(vid, state="done", step="done", widgets=n)
            return True
        # "done — 0 widgets" would reload into an empty lecture; say what happened instead.
        _set_job(vid, state="error", step="no widgets", widgets=0,
                 error="analysis found no teachable moments in this video")
    except subprocess.TimeoutExpired:
        _set_job(vid, state="error", error="timed out")
    except Exception as e:
        print(f"! ingest failed for {vid}: {redact(e, 200)}")
        _set_job(vid, state="error", error="analysis failed")
    return False


class IngestReq(BaseModel):
    video: str          # 11-char id or a full YouTube URL
    limit: int = 12


INGEST_REASON = "video ingest"
INGEST_MAX_FRAMES = 24  # analyze cost scales with this, and the caller picks it
_ingest_mem: dict[str, tuple[str, int]] = {}  # handle -> (UTC day, uses), when there is no DB
_ingest_mem_lock = threading.Lock()


def _ingest_per_day() -> int:
    return int(os.environ.get("KEDU_INGEST_PER_DAY", "1"))


def _ingest_free_max_frames() -> int:
    return max(1, int(os.environ.get("KEDU_INGEST_FREE_MAX_FRAMES", "8")))


def _ingest_frame_limit(requested: int, ident: _Identity) -> int:
    ceiling = INGEST_MAX_FRAMES if ident.get("is_admin", False) else min(
        INGEST_MAX_FRAMES, _ingest_free_max_frames())
    return max(1, min(requested, ceiling))


def _ingest_refusal(limit: int) -> str:
    if limit == 1:
        return "you've used today's free video analysis — the free tier resets at midnight UTC"
    return f"you've analyzed {limit} videos today — the free tier resets at midnight UTC"


def _today() -> str:
    return time.strftime("%Y-%m-%d", time.gmtime())


def _ingest_account(authorization: str | None) -> _Identity:
    """Ingest downloads the video and runs a vision model over it, both on the server's dime,
    so it takes a real account — an anonymous session is free to mint and would reset the quota."""
    try:
        ident = _identify(authorization)
    except CloudUnavailable:
        raise CloudUnavailable("sign in to analyze a video") from None
    if ident.get("is_anonymous", False):
        raise CloudUnavailable("sign in with Google or email to analyze a video")
    return ident


def _ingest_used(handle: str) -> int:
    if _db:
        return _db.daily_use(handle, INGEST_REASON)
    with _ingest_mem_lock:
        day, used = _ingest_mem.get(handle, ("", 0))
    return used if day == _today() else 0


def _claim_ingest(ident: _Identity) -> str | None:
    """Count one ingest against today's free tier. Returns the refusal, or None when allowed.
    Admins are the operators paying the bill, so they are not counted."""
    if ident.get("is_admin", False):
        return None
    limit = _ingest_per_day()
    refusal = _ingest_refusal(limit)
    if _db:
        try:
            used = _db.claim_daily_use(ident["handle"], INGEST_REASON, limit)
        except Exception as e:  # noqa: BLE001 - fail closed: no ledger, no spend
            print(f"! ingest quota check failed: {redact(e, 120)}")
            return "billing is offline — try again shortly"
        return None if used is not None else refusal
    with _ingest_mem_lock:
        day, used = _ingest_mem.get(ident["handle"], ("", 0))
        used = used if day == _today() else 0
        if used >= limit:
            return refusal
        _ingest_mem[ident["handle"]] = (_today(), used + 1)
    return None


def _release_ingest(ident: _Identity) -> None:
    if ident.get("is_admin", False):
        return
    if _db:
        _db.release_daily_use(ident["handle"], INGEST_REASON)
        return
    with _ingest_mem_lock:
        day, used = _ingest_mem.get(ident["handle"], ("", 0))
        if day == _today() and used:
            _ingest_mem[ident["handle"]] = (day, used - 1)


def _ingest_backend() -> str:
    # prefer cloud for live ingest (fast, concurrent); fall back to whatever's configured locally
    return (os.environ.get("KEDU_INGEST_BACKEND", "")
            or ("openrouter" if os.environ.get("OPENROUTER_API_KEY", "") or opencode_configured() or bf16.configured()
                else (os.environ.get("KEDU_BACKEND", "") or "vllm")))


def _start_ingest(vid: str, ident: _Identity, run, country: str = "unknown"):
    """Claim the job slot and today's quota, then run `run(on_fail)` on a thread. A job that is
    already running is reported, not charged again."""
    with _jobs_lock:
        previous = _jobs.get(vid)
        if previous is not None and previous.get("state") == "running":
            return {"video": vid, **previous}
        _jobs[vid] = {"state": "running", "step": "starting", "widgets": 0}
    refusal = _claim_ingest(ident)
    if refusal is not None:
        with _jobs_lock:
            if previous is None:
                _jobs.pop(vid, None)
            else:
                _jobs[vid] = previous
        return JSONResponse(status_code=429, content={
            "video": vid, "state": "error", "error": refusal, "limit_reached": True,
            "limit": _ingest_per_day()})
    with _jobs_lock:
        _ingest_meta[vid] = {"handle": ident.get("handle", ""),
                             "country_code": sanitize_country(country)}
    threading.Thread(target=run, args=(lambda: _release_ingest(ident),), daemon=True).start()
    return {"video": vid, "state": "running", "step": "starting"}


@app.post("/api/ingest")
def ingest(req: IngestReq, authorization: str | None = Header(default=None),
           country: str | None = Header(default=None, alias="X-Country-Code"),
           cf_country: str | None = Header(default=None, alias="CF-IPCountry")):
    """Kick off ingest + analyze for a video in the background; poll /api/ingest/status."""
    country_code = country_from_headers(country, cf_country)
    vid = _extract_id(req.video)
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", vid):
        return {"state": "error", "error": "not a YouTube URL or 11-char id"}
    try:
        ident = _ingest_account(authorization)
    except CloudUnavailable as e:
        return JSONResponse(status_code=401, content={
            "video": vid, "state": "error", "error": e.reason, "signin": True})
    url = req.video if req.video.startswith("http") else f"https://www.youtube.com/watch?v={vid}"
    limit = _ingest_frame_limit(req.limit, ident)
    backend = _ingest_backend()
    owner = _owner_uid(ident["handle"])
    return _start_ingest(vid, ident, lambda on_fail: _run_ingest(
        vid, url, limit, backend, on_fail, owner=owner, source="pipeline"), country_code)


@app.get("/api/ingest/status")
def ingest_status(video: str):
    vid = _extract_id(video)
    with _jobs_lock:
        return {"video": vid, **(_jobs.get(vid) or {"state": "idle"})}


# ---------- upload: your own video file → the same ingest + analyze ----------
# 15 characters, so an upload can never land on a YouTube video's data/ dir or videos row.
UPLOAD_ID = re.compile(r"up-[0-9a-f]{12}")
UPLOAD_TYPES = {".mp4": {"video/mp4"}, ".mov": {"video/quicktime"}, ".webm": {"video/webm"}}
UPLOAD_CHUNK = 1 << 20
# Old QuickTime files can open on any of these atoms instead of ftyp.
_MOV_ATOMS = (b"ftyp", b"moov", b"mdat", b"wide", b"free", b"skip")


def _upload_max_bytes() -> int:
    return int(os.environ.get("KEDU_UPLOAD_MAX_MB", "500")) * 1024 * 1024


def _looks_like(ext: str, head: bytes) -> bool:
    """Magic bytes, because the extension and Content-Type are whatever the client says."""
    if ext == ".webm":
        return head[:4] == b"\x1a\x45\xdf\xa3"
    if ext == ".mov":
        return head[4:8] in _MOV_ATOMS
    return head[4:8] == b"ftyp"


def _upload_refusal(status: int, error: str, **extra) -> JSONResponse:
    return JSONResponse(status_code=status, content={"state": "error", "error": error, **extra})


def _ingest_quota_left(ident: _Identity) -> bool:
    if ident.get("is_admin", False):
        return True
    try:
        return _ingest_used(ident["handle"]) < _ingest_per_day()
    except Exception:  # noqa: BLE001 - _claim_ingest decides for real, and fails closed
        return True


@app.post("/api/upload")
async def upload_video(request: IncomingRequest, filename: str = "",
                       authorization: str | None = Header(default=None)):
    """One video file as the raw request body (?filename= names it). Everything that can refuse
    without reading the body does so first, so nobody streams 500 MB to hear "sign in".
    The id hashes the uploader with the bytes: the same file from two people is two videos."""
    try:
        ident = await run_in_threadpool(_ingest_account, authorization)
    except CloudUnavailable as e:
        return _upload_refusal(401, e.reason.replace("analyze a video", "upload a video"), signin=True)
    ext = Path(filename).suffix.lower()
    if ext not in UPLOAD_TYPES:
        return _upload_refusal(415, "upload an .mp4, .mov or .webm file")
    ctype = (request.headers.get("content-type") or "").split(";")[0].strip().lower()
    if ctype and ctype != "application/octet-stream" and ctype not in UPLOAD_TYPES[ext]:
        return _upload_refusal(415, f"{ctype} is not a {ext} video")
    cap = _upload_max_bytes()
    try:
        declared = int(request.headers.get("content-length") or 0)
    except ValueError:
        declared = 0
    too_big = f"that file is over the {cap // (1024 * 1024)} MB limit"
    if declared > cap:
        return _upload_refusal(413, too_big)
    if not await run_in_threadpool(_ingest_quota_left, ident):
        return _upload_refusal(429, _ingest_refusal(_ingest_per_day()),
                               limit_reached=True, limit=_ingest_per_day())

    staging = _safe_data_path(".uploads")
    staging.mkdir(parents=True, exist_ok=True)
    part = _safe_data_path(".uploads", f"{secrets.token_hex(8)}{ext}")
    digest = hashlib.sha256(ident["handle"].encode() + b"\0")
    size, head = 0, b""
    try:
        with part.open("wb") as out:
            async for chunk in request.stream():
                size += len(chunk)
                if size > cap:
                    return _upload_refusal(413, too_big)
                if len(head) < 12:
                    head += chunk[:12 - len(head)]
                digest.update(chunk)
                out.write(chunk)
        if size == 0:
            return _upload_refusal(400, "the upload was empty")
        if not _looks_like(ext, head):
            return _upload_refusal(415, f"that file is not a {ext} video")
        vid = "up-" + digest.hexdigest()[:12]
        folder = _safe_data_path(vid)
        dest = _safe_data_path(vid, f"video{ext}")
        fresh = not folder.exists()
        folder.mkdir(parents=True, exist_ok=True)
        if not dest.exists():
            part.replace(dest)
    finally:
        part.unlink(missing_ok=True)

    if _safe_data_path(vid, "concepts.json").exists():
        return {"video": vid, "state": "done", "step": "done", "already": True}
    limit = _ingest_frame_limit(INGEST_MAX_FRAMES, ident)
    backend = _ingest_backend()
    owner = _owner_uid(ident["handle"])
    country_code = country_from_headers(
        request.headers.get("x-country-code"), request.headers.get("cf-ipcountry"))
    started = await run_in_threadpool(_start_ingest, vid, ident, lambda on_fail: _run_ingest(
        vid, str(dest.resolve()), limit, backend, on_fail, owner=owner, source="upload"),
        country_code)
    # The quota peek above can lose a race; a file nobody will analyze should not stay behind.
    if fresh and isinstance(started, JSONResponse):
        shutil.rmtree(_safe_data_path(vid), ignore_errors=True)
    return started


_UPLOAD_FILES = {"concepts.json", "transcript.json", "chapters.json", "metadata.json"}


@app.get("/api/upload/{vid}/{name}")
def upload_file(vid: str, name: str):
    """An upload's pipeline output and video. nginx only serves YouTube-shaped ids out of data/,
    and the build leaves uploads out of dist/, so this is their only way out. There is no
    owner check: a <video> element cannot send a bearer token, so the unguessable id (keyed on
    the uploader) is what keeps an upload private."""
    if not UPLOAD_ID.fullmatch(vid):
        return JSONResponse(status_code=404, content={"error": "no such upload"})
    folder = _safe_data_path(vid)
    if name == "video":
        found = sorted(p for p in folder.glob("video.*") if p.suffix in UPLOAD_TYPES)
        if not found:
            return JSONResponse(status_code=404, content={"error": "no such upload"})
        return FileResponse(found[0], media_type=next(iter(UPLOAD_TYPES[found[0].suffix])))
    if name not in _UPLOAD_FILES:
        return JSONResponse(status_code=404, content={"error": "not there yet"})
    found = _safe_data_path(vid, name)
    if not found.exists():
        return JSONResponse(status_code=404, content={"error": "not there yet"})
    return FileResponse(found, media_type="application/json")


class KeyReq(BaseModel):
    key: str = ""


@app.get("/api/billing")
def billing(authorization: str | None = Header(default=None)):
    """Credit balance + whether cloud is available for this learner."""
    if not _db:
        return {"credits": 0, "has_own_key": False, "cloud_available": False}
    try:
        ident = _identify(authorization)
        h = ident["handle"]
    except CloudUnavailable as error:
        return {"credits": 0, "has_own_key": False, "cloud_available": False,
                "authenticated": False, "error": error.reason}
    b = _db.user_billing(h)
    held = _keys_for(h)
    b["has_own_key"] = bool(held)
    b["providers"] = sorted(held)
    cfg = _public_cloud_cfg()
    b["cloud_endpoint"] = cfg
    b["is_admin"] = bool(ident.get("is_admin", False))
    b["cloud_available"] = (cfg["configured"] or b["has_own_key"]
                            or bool(os.environ.get("OPENROUTER_API_KEY")) or opencode_configured()
                            or bf16.configured())
    b["authenticated"] = True
    try:
        used = _ingest_used(h)
    except Exception:  # noqa: BLE001 - the balance above is still worth returning
        used = None
    b["ingest"] = {"used": used,
                   "limit": None if ident.get("is_admin", False) else _ingest_per_day()}
    b["model"] = cfg["model"] or _platform_model()
    return b


@app.post("/api/openrouter-key")
def set_openrouter_key(req: KeyReq, authorization: str | None = Header(default=None)):
    """Hold/clear a BYOK key. Persisted encrypted at rest when KEDU_BYOK_SECRET is set;
    never returned."""
    if not _db:
        return {"ok": False, "error": "billing offline"}
    try:
        h = _authenticated_handle(authorization)
    except CloudUnavailable as error:
        return {"ok": False, "error": error.reason}
    retry_after = _byok_key_limiter.hit(h)
    if retry_after is not None:
        return _too_many(retry_after, "key changes")
    key = req.key.strip()
    if key and not key.startswith("sk-or-"):
        return {"ok": False, "error": "OpenRouter keys start with sk-or-"}
    _store_key(h, "openrouter", key)
    result = _db.user_billing(h)
    result["has_own_key"] = bool(_keys_for(h))
    return {"ok": True, **result}


class ProviderKeyReq(BaseModel):
    provider: str
    key: str = ""
    model: str = ""


@app.get("/api/keys")
def list_keys(authorization: str | None = Header(default=None),
              origin: str | None = Header(default=None)):
    """Which providers this learner has a key for — never the keys themselves."""
    try:
        handle = _byo_handle(authorization, origin)
    except CloudUnavailable as error:
        return {"ok": False, "providers": [], "held": [], "error": error.reason}
    held = _keys_for(handle)
    return {"ok": True, "held": sorted(held), "providers": [
        {"id": pid, "label": p["label"], "prefix": p["prefix"], "docs": p["docs"],
         "vision": p["vision"], "default_model": p["default_model"],
         "models": list(p["models"]), "held": pid in held,
         "needs_key": p["auth"] != "none"}
        for pid, p in BYOK_PROVIDERS.items()]}


@app.get("/api/keys/models")
def key_models(provider: str, authorization: str | None = Header(default=None),
               origin: str | None = Header(default=None)):
    """The full model list for one provider, discovered with the held key (or the server's
    env key for catalogue-only reads). Cached so opening the picker is not a network call
    every time; keys themselves are never returned."""
    p = BYOK_PROVIDERS.get(provider)
    if p is None:
        return {"ok": False, "error": f"unknown provider {provider!r}"}
    try:
        handle = _byo_handle(authorization, origin)
    except CloudUnavailable as error:
        return {"ok": False, "error": error.reason}
    key = _keys_for(handle).get(provider) or ""
    cache_id = handle
    if not key:
        env_name = {"openrouter": "OPENROUTER_API_KEY",
                    "opencode": "OPENCODE_API_KEY"}.get(provider)
        key = os.environ.get(env_name, "") if env_name is not None else ""
        cache_id = f"env:{env_name}" if key else ""
    if p["auth"] == "none" or not key:
        return {"ok": True, "provider": provider, "models": list(p["models"]),
                "discovered": False}
    now = time.monotonic()
    ttl = OPENCODE_MODELS_TTL if provider == "opencode" else BYOK_MODELS_TTL
    with _byok_lock:
        hit = _byok_models_cache.get((provider, cache_id))
    if hit and now - hit[0] < ttl:
        return {"ok": True, "provider": provider, "models": hit[1], "discovered": True}
    found = _provider_models(p, key)
    if not found:
        return {"ok": True, "provider": provider, "models": list(p["models"]),
                "discovered": False}
    with _byok_lock:
        _byok_models_cache[(provider, cache_id)] = (now, found)
    return {"ok": True, "provider": provider, "models": found, "discovered": True}


@app.post("/api/keys")
def set_key(req: ProviderKeyReq, authorization: str | None = Header(default=None),
            origin: str | None = Header(default=None)):
    """Hold or clear one provider's key for this learner; persisted encrypted at rest when a
    secret is configured."""
    provider = BYOK_PROVIDERS.get(req.provider)
    if provider is None:
        return {"ok": False, "error": f"unknown provider {req.provider!r}"}
    try:
        handle = _byo_handle(authorization, origin)
    except CloudUnavailable as error:
        return {"ok": False, "error": error.reason}
    retry_after = _byok_key_limiter.hit(handle)
    if retry_after is not None:
        return _too_many(retry_after, "key changes")
    key = req.key.strip()
    if key and provider["prefix"] and not key.startswith(provider["prefix"]):
        return {"ok": False, "error": f"{provider['label']} keys start with {provider['prefix']}"}
    _store_key(handle, req.provider, key)
    if req.model:
        with _byok_lock:
            _byok_models.setdefault(handle, {})[req.provider] = req.model
    return {"ok": True, "held": sorted(_keys_for(handle))}


class PrefsReq(BaseModel):
    source: str = ""
    engine: str = ""
    model: str = ""


@app.get("/api/me")
def whoami(authorization: str | None = Header(default=None),
           origin: str | None = Header(default=None)):
    """One answer about who you are, for both the dashboard and the extension.

    Identity and compute source are deliberately independent: signing in changes where widgets
    are saved and whether 8kEdu credits are available, and nothing else. A signed-in learner
    still picks local, their own key or plan, or 8kEdu.
    """
    role = _role(authorization)
    out: dict[str, object] = {"role": role, "handle": "", "email": "", "signed_in": role != "guest",
           "can_save_under_own_name": role != "guest",
           "can_use_credits": role != "guest",
           "can_admin": role == "admin"}
    if role != "guest":
        identity = _identify(authorization)
        out["handle"] = identity["handle"]
        out["email"] = identity["email"]
    # Credentials are not identities: these say what this machine holds, not who you are.
    with _siwc_lock:
        out["chatgpt_connected"] = bool(_siwc_session.get("access_token"))
    try:
        out["keys_held"] = sorted(_keys_for(_byo_handle(authorization, origin)))
    except CloudUnavailable:
        out["keys_held"] = []
    return out


@app.get("/api/prefs")
def get_prefs(authorization: str | None = Header(default=None),
              origin: str | None = Header(default=None)):
    try:
        handle = _byo_handle(authorization, origin)
    except CloudUnavailable:
        return {"source": "", "engine": "", "model": ""}
    with _byok_lock:
        held = dict(_prefs.get(handle) or {})
    return {field: held.get(field, "") for field in PREF_FIELDS}


@app.post("/api/prefs")
def set_prefs(req: PrefsReq, authorization: str | None = Header(default=None),
              origin: str | None = Header(default=None)):
    try:
        handle = _byo_handle(authorization, origin)
    except CloudUnavailable as error:
        return {"ok": False, "error": error.reason}
    # Only an engine this server would actually accept, so one surface cannot strand the other
    # on an id that fails at request time.
    known = {str(e["id"]) for e in engines(authorization, origin)["engines"]}
    if req.engine and req.engine not in known:
        return {"ok": False, "error": f"unknown engine {req.engine!r}"}
    chosen = {"source": req.source, "engine": req.engine, "model": req.model}
    with _byok_lock:
        _prefs[handle] = chosen
        _persist_prefs_locked()
    return {"ok": True, **chosen}


class LoginReq(BaseModel):
    user: str = ""
    password: str = ""


@app.post("/api/login")
def login(req: LoginReq):
    """Global operator login — no Supabase. Mints a session token that _identify() honors
    from cache, so cloud + admin settings work without an anonymous sign-in."""
    admin_user = os.environ.get("KEDU_ADMIN_USER", "")  # read at call time — .env loads after import
    admin_pass = os.environ.get("KEDU_ADMIN_PASS", "")
    if not admin_user or not admin_pass:
        return {"ok": False, "error": "admin login is not configured on this server"}
    if not secrets.compare_digest(req.user, admin_user) or not secrets.compare_digest(req.password, admin_pass):
        return {"ok": False, "error": "wrong username or password"}
    token = "kedu-admin-" + secrets.token_urlsafe(24)
    identity: _Identity = {"handle": "8kedu-admin", "email": "", "is_admin": True,
                           "expires_at": time.time() + 30 * 24 * 3600}
    with _auth_lock:
        _auth_cache[token] = identity
    return {"ok": True, "token": token, "handle": "8kedu-admin", "is_admin": True}


class CloudEndpointReq(BaseModel):
    base_url: str = ""
    model: str = ""
    api_key: str = ""


@app.get("/api/cloud-endpoint")
def get_cloud_endpoint():
    """Current custom endpoint (endpoint + model only — never the key)."""
    return _public_cloud_cfg()


@app.post("/api/cloud-endpoint")
def set_cloud_endpoint(req: CloudEndpointReq, authorization: str | None = Header(default=None)):
    """Admin-only: point cloud inference at a custom OpenAI-compatible endpoint (e.g. the
    in-house DGX), or clear it (empty base_url) to fall back to OpenRouter. Server-wide."""
    try:
        if not _identify(authorization).get("is_admin", False):
            return {"ok": False, "error": "admin sign-in required"}
    except CloudUnavailable as error:
        return {"ok": False, "error": error.reason}
    base_url = req.base_url.strip()
    global _cloud_cfg
    cfg: dict[str, str]
    model = ""
    if base_url:
        parsed = urlparse(base_url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            return {"ok": False, "error": "endpoint must start with http:// or https://"}
        if parsed.username not in (None, "") or parsed.password not in (None, ""):
            return {"ok": False, "error": "put the credential in the key field, not the URL"}
        model = req.model.strip() or "default"
        cfg = {"base_url": base_url, "model": model,
               "api_key": req.api_key.strip() or _cloud_env_key()}
    else:
        cfg = {}
    with _cloud_cfg_lock:
        _cloud_cfg = cfg
        _persist_cloud_cfg(base_url, model)
    return {"ok": True, **_public_cloud_cfg()}


SITE_BUILD = Path(__file__).resolve().parent / "app" / "dist-root"


def _bare_index(video_id: str) -> str:
    href = html.escape(f"/?v={video_id}", quote=True)
    return ('<!doctype html><html><head><meta charset="utf-8" /><title>8kEdu</title></head>'
            f'<body><a href="{href}">Open the lecture</a></body></html>')


@app.get("/v/{video_id}", response_class=HTMLResponse)
def video_share_page(video_id: str):
    """index.html with this video's link-preview tags, so a pasted /v/<id> link unfurls."""
    if not video_page.is_video_id(video_id):
        return HTMLResponse("not found", status_code=404)
    try:
        page = (SITE_BUILD / "index.html").read_text()
    except OSError:
        page = _bare_index(video_id)
    meta = video_page.preview(video_id)
    return HTMLResponse(video_page.inject(page, meta),
                        headers={"Cache-Control": "public, max-age=300"})


def main() -> None:
    global backend
    ap = argparse.ArgumentParser()
    ap.add_argument("--backend", choices=BACKEND_CHOICES, default="mlx")
    ap.add_argument("--port", type=int, default=8756)
    args = ap.parse_args()
    print(f"loading {args.backend} backend…")
    backend = make_backend(args.backend)
    info.update(
        backend=args.backend,
        model=getattr(backend, "model_name", "?"),
        mode="local" if args.backend in ("mlx", "lmstudio", "vllm") else "byok",
        cloud=args.backend not in ("mlx", "lmstudio", "vllm"),
    )
    print(f"ready: {info}")
    uvicorn.run(app, host="127.0.0.1", port=args.port)


if __name__ == "__main__":
    main()
