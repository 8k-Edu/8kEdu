"""A minimal X (Twitter) client: OAuth 1.0a user-context signing, a keyframe upload, a post.

Dry-run unless told otherwise. Without `live=True` nothing leaves the machine: the request
that would have been sent is logged with its Authorization header redacted. Going live takes
an explicit `--live` (agent/xpost.py) or X_POST_LIVE=1, plus the four X_* keys in .env.
"""
import base64
import hashlib
import hmac
import json
import mimetypes
import os
import secrets
import time
import urllib.error
from pathlib import Path
from typing import Any, Callable, NamedTuple
from urllib.parse import parse_qsl, quote, urlsplit, urlunsplit
from urllib.request import Request, urlopen

TWEETS_URL = "https://api.x.com/2/tweets"
MEDIA_UPLOAD_URL = "https://upload.twitter.com/1.1/media/upload.json"
MEDIA_MAX_BYTES = 5 * 1024 * 1024  # X's still-image limit
TIMEOUT_S = 30


class XError(RuntimeError):
    pass


class Credentials(NamedTuple):
    api_key: str
    api_secret: str
    access_token: str
    access_secret: str

    ENV = ("X_API_KEY", "X_API_SECRET", "X_ACCESS_TOKEN", "X_ACCESS_SECRET")

    @classmethod
    def from_env(cls) -> "Credentials":
        return cls(*(os.environ.get(name, "").strip() for name in cls.ENV))

    def missing(self) -> list[str]:
        return [name for name, value in zip(self.ENV, self) if not value]


def live_requested(flag: bool = False) -> bool:
    return flag or os.environ.get("X_POST_LIVE", "").strip().lower() in ("1", "true", "yes")


def percent(value) -> str:
    # RFC 3986 unreserved characters only, as OAuth 1.0a (RFC 5849 §3.6) requires.
    return quote(str(value), safe="~")


def signature(method: str, url: str, params: dict[str, str], consumer_secret: str,
              token_secret: str) -> str:
    """HMAC-SHA1 over the signature base string. `params` holds the oauth_* values plus any
    query or form-encoded parameters; JSON and multipart bodies are never part of it."""
    pairs = sorted((percent(k), percent(v)) for k, v in params.items())
    param_string = "&".join(f"{k}={v}" for k, v in pairs)
    base = "&".join([method.upper(), percent(url), percent(param_string)])
    key = f"{percent(consumer_secret)}&{percent(token_secret)}"
    digest = hmac.new(key.encode(), base.encode(), hashlib.sha1).digest()
    return base64.b64encode(digest).decode()


def authorization(method: str, url: str, creds: Credentials, form: dict[str, str] | None = None,
                  nonce: str | None = None, timestamp: str | None = None) -> str:
    parts = urlsplit(url)
    bare_url = urlunsplit((parts.scheme, parts.netloc.lower(), parts.path, "", ""))
    oauth = {
        "oauth_consumer_key": creds.api_key,
        "oauth_nonce": nonce or secrets.token_hex(16),
        "oauth_signature_method": "HMAC-SHA1",
        "oauth_timestamp": timestamp or str(int(time.time())),
        "oauth_token": creds.access_token,
        "oauth_version": "1.0",
    }
    signed = {**dict(parse_qsl(parts.query)), **(form or {}), **oauth}
    oauth["oauth_signature"] = signature(method, bare_url, signed, creds.api_secret,
                                         creds.access_secret)
    return "OAuth " + ", ".join(f'{percent(k)}="{percent(v)}"' for k, v in sorted(oauth.items()))


def _multipart(field: str, path: Path) -> tuple[bytes, str]:
    boundary = "kedu" + secrets.token_hex(12)
    kind = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    head = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{field}\"; "
            f"filename=\"{path.name}\"\r\nContent-Type: {kind}\r\n\r\n").encode()
    body = head + path.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
    return body, f"multipart/form-data; boundary={boundary}"


class XClient:
    def __init__(self, creds: Credentials | None = None, live: bool = False,
                 log: Callable[[str], None] = print, opener=urlopen):
        self.creds = creds or Credentials.from_env()
        self.live = live
        self.log = log
        self._open = opener
        if live and self.creds.missing():
            raise XError("live posting needs " + ", ".join(self.creds.missing()) + " in .env")

    def _send(self, method: str, url: str, body: bytes, content_type: str,
              shown: object) -> dict[str, Any]:
        if not self.live:
            self.log("[x dry-run] " + json.dumps({
                "method": method, "url": url,
                "headers": {"Authorization": "OAuth <redacted>", "Content-Type": content_type},
                "body": shown}, ensure_ascii=False))
            return {}
        req = Request(url, data=body, method=method, headers={
            "Authorization": authorization(method, url, self.creds),
            "Content-Type": content_type})
        try:
            with self._open(req, timeout=TIMEOUT_S) as r:
                return json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            detail = e.read()[:300].decode("utf-8", "replace")
            raise XError(f"{method} {url} → HTTP {e.code}: {detail}") from e
        except (urllib.error.URLError, TimeoutError) as e:
            raise XError(f"{method} {url} failed: {e}") from e

    def upload_media(self, path: Path) -> str | None:
        """v1.1 simple upload of one image; returns its media id (None in a dry run)."""
        path = Path(path)
        size = path.stat().st_size
        if size > MEDIA_MAX_BYTES:
            raise XError(f"{path.name} is {size} bytes; X takes images up to {MEDIA_MAX_BYTES}")
        body, content_type = _multipart("media", path)
        out = self._send("POST", MEDIA_UPLOAD_URL, body, content_type,
                         {"media": f"<{path.name}, {size} bytes>"})
        if not self.live:
            return None
        media_id = out.get("media_id_string")
        if not isinstance(media_id, str) or not media_id:
            raise XError(f"media upload returned no id: {str(out)[:200]}")
        return media_id

    def post(self, text: str, media_ids: list[str] | None = None) -> dict[str, Any]:
        """POST /2/tweets. Returns {"id", "text", "dry_run"}; id is None in a dry run."""
        payload: dict[str, Any] = {"text": text}
        if media_ids is not None and len(media_ids) > 0:
            payload["media"] = {"media_ids": media_ids}
        out = self._send("POST", TWEETS_URL, json.dumps(payload).encode(), "application/json",
                         payload)
        if not self.live:
            return {"id": None, "text": text, "dry_run": True}
        data = out.get("data") or {}
        if not data.get("id"):
            raise XError(f"post returned no id: {str(out)[:200]}")
        return {"id": data["id"], "text": data.get("text", text), "dry_run": False}
