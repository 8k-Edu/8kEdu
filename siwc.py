"""Sign in with ChatGPT — OAuth and the Responses API, shared by the probe and the server.

Lets a learner spend their own ChatGPT plan on frame analysis instead of anyone's API credits,
which is what makes the project open-sourceable without cloud budget.

Two constraints shape everything here and are not ours to negotiate:

  * the redirect must be HTTP loopback on 127.0.0.1, so a Chrome extension cannot run this
    flow itself (chrome.identity redirects to chromiumapp.org) — it has to go through the
    local server
  * inference is the Responses API with store:false and stream:true, and it rejects
    temperature, top_p, max_output_tokens, metadata and a system message

Every parameter string below was verified end to end by scripts/siwc_probe.py. Change them
only against a fresh probe run.
"""
import base64
import hashlib
import http.server
import json
import secrets
import socket
import threading
import urllib.error
import urllib.parse
import urllib.request
import uuid
from typing import Any, override

AUTHORIZE = "https://auth.openai.com/api/accounts/authorize"
TOKEN = "https://auth.openai.com/api/accounts/oauth/token"
RESOURCE = "https://api.openai.com/v1"
SCOPES = "openid profile email offline_access resource.invoke chatgpt.tokens.use.direct"

# The registered redirect. The issued client_id may be bound to it, so it is not safe to move
# this to the server's own port without re-registering.
PORT = 1455
REDIRECT = f"http://127.0.0.1:{PORT}/auth/callback"

VISION_DEFAULT = "gpt-6.1-sol"  # the one slug measured to read a lecture frame


class SiwcError(RuntimeError):
    pass


def detail(e: Exception) -> str:
    """urllib raises HTTPError with the body unread, but the body is the whole point —
    it says *why* a request was refused."""
    if isinstance(e, urllib.error.HTTPError):
        try:
            return f"{e.code} {e.read().decode()[:300]}"
        except Exception:  # noqa: BLE001
            return f"{e.code} {e.reason}"
    return str(e)


def post_form(url: str, fields: dict[str, str]) -> dict[str, Any]:
    body = urllib.parse.urlencode(fields).encode()
    req = urllib.request.Request(
        url, data=body, headers={"Content-Type": "application/x-www-form-urlencoded"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read())


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def new_challenge() -> dict[str, str]:
    """PKCE verifier/challenge plus the one-shot state and nonce for a single sign-in."""
    verifier = _b64url(secrets.token_bytes(64))
    return {
        "verifier": verifier,
        "challenge": _b64url(hashlib.sha256(verifier.encode()).digest()),
        "state": secrets.token_urlsafe(24),
        "nonce": secrets.token_urlsafe(24),
    }


def new_host_id() -> str:
    return f"urn:uuid:{uuid.uuid4()}"


def authorize_url(challenge: dict[str, str], host_id: str, client_id: str | None) -> str:
    """client_id is None on first use: `dynamic_agent_client` registers this install and the
    callback hands back the real `oaiapp_…` id to keep."""
    params = {
        "client_id": client_id or "dynamic_agent_client",
        "ext_agent_host_id": host_id,
        "response_type": "code",
        "redirect_uri": REDIRECT,
        "scope": SCOPES,
        "resource": RESOURCE,
        "state": challenge["state"],
        "nonce": challenge["nonce"],
        "code_challenge": challenge["challenge"],
        "code_challenge_method": "S256",
    }
    if client_id is None or client_id == "":
        params["agent_name_hint"] = "8kEdu"
    return f"{AUTHORIZE}?{urllib.parse.urlencode(params)}"


def port_is_free() -> bool:
    probe = socket.socket()
    # Match HTTPServer's allow_reuse_address, or a TIME_WAIT socket from a recent sign-in
    # makes this refuse a port the real listener could have taken.
    probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        probe.bind(("127.0.0.1", PORT))
        return True
    except OSError:
        return False
    finally:
        probe.close()


def capture_callback(timeout: float = 300, redirect_to: str | None = None) -> dict[str, str]:
    """Bind 127.0.0.1:1455 just long enough to catch one redirect, then give the port back.

    `redirect_to` sends the browser back where the sign-in started, so the learner lands on the
    page they left rather than on a dead tab. The caller is responsible for validating it —
    anything reachable from here is an open redirect.
    """
    received: dict[str, list[str]] = {}
    done = threading.Event()

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 - stdlib interface
            received.update(urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query))
            if redirect_to is not None and redirect_to != "":
                self.send_response(302)
                self.send_header("Location", redirect_to)
                self.end_headers()
            else:
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                # Normally unseen: the dashboard passes a return_to and the extension closes
                # this tab itself. It is the fallback for a caller that does neither.
                self.wfile.write(
                    b"<!doctype html><meta charset=utf-8>"
                    b"<body style='font:15px system-ui;padding:40px'>"
                    b"<h3>8kEdu: signed in.</h3>"
                    b"<p>You can close this tab and go back to what you were doing.</p>")
            done.set()

        @override
        def log_message(self, format: str, *args: Any) -> None:
            pass

    server = http.server.HTTPServer(("127.0.0.1", PORT), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    timed_out = not done.wait(timeout=timeout)
    server.shutdown()
    server.server_close()  # shutdown() only stops the loop; the listener stays bound without this
    if timed_out:
        raise SiwcError("timed out waiting for the browser callback")
    return {k: v[0] for k, v in received.items()}


def claims_of(id_token: str) -> dict[str, Any]:
    """Read the id_token payload without verifying the signature: it came straight from the
    token exchange over TLS, and nothing here is a privilege — the role is decided by the
    server's own allowlists, never by a claim in this token."""
    try:
        payload = id_token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        return json.loads(base64.urlsafe_b64decode(payload))
    except Exception:  # noqa: BLE001
        return {}


def _nonce_of(id_token: str) -> str | None:
    """Read the nonce claim without verifying the signature: this only guards against a
    replayed authorization, and the token came straight from the exchange over TLS."""
    nonce = claims_of(id_token).get("nonce")
    return nonce if isinstance(nonce, str) and nonce else None


def exchange(code: str, challenge: dict[str, str], client_id: str) -> dict[str, Any]:
    try:
        tokens = post_form(TOKEN, {
            "grant_type": "authorization_code",
            "client_id": client_id,
            "code": code,
            "code_verifier": challenge["verifier"],
            "redirect_uri": REDIRECT,
            "resource": RESOURCE,
        })
    except Exception as e:  # noqa: BLE001 - OAuth error bodies carry no tokens
        raise SiwcError(f"token exchange failed: {detail(e)}") from None
    if not tokens.get("access_token"):
        raise SiwcError(f"no access token. fields={sorted(tokens)} "
                        f"error={tokens.get('error')} {tokens.get('error_description', '')}")
    got = _nonce_of(tokens.get("id_token", ""))
    if got is not None and got != challenge["nonce"]:
        raise SiwcError("nonce mismatch — refusing the token")
    return tokens


def refresh(refresh_token: str, client_id: str) -> dict[str, Any]:
    try:
        return post_form(TOKEN, {
            "grant_type": "refresh_token",
            "client_id": client_id,
            "refresh_token": refresh_token,
            "resource": RESOURCE,
        })
    except Exception as e:  # noqa: BLE001
        raise SiwcError(f"refresh failed: {detail(e)}") from None


def list_models(token: str) -> list[dict[str, Any]]:
    """This flow returns `models` with slug/visibility, not the usual `data[].id`, so the
    generic OpenAI-compatible discovery does not work against it."""
    req = urllib.request.Request(f"{RESOURCE}/models",
                                 headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=60) as r:
        payload = json.loads(r.read())
    models = payload.get("models") or payload.get("data") or []
    return [m for m in models if m.get("visibility", "list") == "list"]


def stream_text(token: str, model: str, content, instructions: str | None = None,
                fmt: dict[str, Any] | None = None, timeout: float = 60) -> str:
    """One Responses call, reassembled from the event stream.

    store:false and stream:true are required on this route. A stream that carries no text is
    raised as an error rather than returned empty, so a caller cascading through output
    formats falls through to the next one instead of accepting silence as success.
    """
    body: dict[str, Any] = {
        "model": model,
        "input": [{"role": "user", "content": content}],
        "store": False,
        "stream": True,
    }
    if instructions is not None and instructions != "":
        body["instructions"] = instructions  # a {role:"system"} message is rejected here
    if fmt is not None:
        body["text"] = {"format": fmt}
    req = urllib.request.Request(f"{RESOURCE}/responses", data=json.dumps(body).encode(),
                                 headers={"Authorization": f"Bearer {token}",
                                          "Content-Type": "application/json"})
    out: list[str] = []
    with urllib.request.urlopen(req, timeout=timeout) as r:
        for raw in r:
            line = raw.decode().strip()
            if not line.startswith("data:"):
                continue
            chunk = line[5:].strip()
            if chunk in ("", "[DONE]"):
                continue
            event = json.loads(chunk)
            kind = event.get("type")
            if kind == "response.output_text.delta":
                delta = event.get("delta", "")
                if isinstance(delta, str):
                    out.append(delta)
            elif kind == "response.failed":
                raise SiwcError(json.dumps(event.get("response", {}).get("error", {})))
            elif kind == "response.incomplete":
                raise SiwcError(json.dumps(
                    event.get("response", {}).get("incomplete_details", {"reason": "incomplete"})))
            elif kind == "error":
                raise SiwcError(json.dumps(event.get("error", event)))
    text = "".join(out)
    if not text.strip():
        raise SiwcError("stream carried no output text")
    return text


def image_content(prompt: str, jpeg: bytes) -> list[dict[str, Any]]:
    img = base64.standard_b64encode(jpeg).decode()
    return [
        {"type": "input_text", "text": prompt},
        {"type": "input_image", "image_url": f"data:image/jpeg;base64,{img}"},
    ]
