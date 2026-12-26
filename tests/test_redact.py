"""Credentials must not survive into a log, a stored error or a client response."""
import psycopg2
from fastapi.testclient import TestClient

import serve
import siwc
from agent import api, redact

VALUE = "xxxx-example"
FAKE_KEY = "sk-or-v1-" + "example"


def test_a_malformed_dsn_does_not_echo_the_password():
    text = (f'invalid dsn: end of string reached in URI: '
            f'"postgresql://postgres.abc:{VALUE}@[bad/db"')

    out = redact.redact(text)

    assert VALUE not in out
    assert "postgres.abc" in out


def test_headers_query_parameters_and_known_prefixes_are_redacted():
    text = ("Authorization: Bearer opaque "
            "https://api.example/v1?token=opaque&x=1 "
            f'{{"error": "bad api_key={FAKE_KEY}"}}')

    out = redact.redact(text)

    for secret in ("Bearer opaque", "token=opaque", FAKE_KEY):
        assert secret not in out
    assert "api.example" in out


def test_byok_provider_key_prefixes_are_redacted():
    # Built at runtime so the literal never looks like a committed credential to gitleaks.
    keys = ("gsk_" + "testtest", "xai-" + "testtest", "csk-" + "testtest",
            "pplx-" + "testtest", "AIza" + "testtest")

    out = redact.redact("provider said: " + " ".join(keys))

    for key in keys:
        assert key not in out


def test_plain_prose_is_left_alone():
    assert redact.redact("the token is invalid") == "the token is invalid"


def test_a_limit_is_applied_after_redaction():
    out = redact.redact(f"postgresql://u:{VALUE}@h/db", 24)

    assert VALUE not in out
    assert len(out) <= 24


def test_the_agent_dashboard_does_not_return_a_database_password(monkeypatch):
    boom = psycopg2.ProgrammingError(
        f'invalid dsn: ... "postgresql://postgres.abc:{VALUE}@[bad/db"')

    def fail(_handle):
        raise boom

    monkeypatch.setattr(api.db, "ensure_learner", fail)
    body = TestClient(api.app).get("/agent/state").json()

    assert body["ok"] is False
    assert VALUE not in body["error"]


def test_stored_widget_events_are_redacted(monkeypatch):
    seen = []

    class Sink:
        def enqueue_widget_event(self, payload):
            seen.append(payload)

    monkeypatch.setattr(serve, "_db", Sink())
    serve._fire_event({"video_id": "kCc8FmEb1nY",
                       "error": f"connect failed for postgresql://u:{VALUE}@h/db"})

    assert VALUE not in seen[0]["error"]


def test_a_chatgpt_failure_does_not_echo_the_exchange_body():
    out = serve._ask_failure(siwc.SiwcError("token exchange failed: 401 access_token=opaque"))

    assert out is not None
    error = out["error"]
    assert isinstance(error, str)
    assert "ChatGPT could not answer" in error
    assert "opaque" not in error


def test_a_cloud_endpoint_url_cannot_carry_credentials(monkeypatch):
    monkeypatch.setattr(serve, "_identify", lambda _authorization: {"is_admin": True})

    out = serve.set_cloud_endpoint(
        serve.CloudEndpointReq(base_url=f"https://user:{VALUE}@cloud.example/v1"))

    assert out["ok"] is False
    error = out["error"]
    assert isinstance(error, str)
    assert "key field" in error


def test_the_public_cloud_config_redacts_credentials_in_a_saved_url(monkeypatch):
    monkeypatch.setattr(serve, "_cloud_cfg",
                        {"base_url": f"https://user:{VALUE}@cloud.example/v1", "model": "m"})

    out = serve._public_cloud_cfg()

    assert VALUE not in out["base_url"]
    assert out["model"] == "m"
