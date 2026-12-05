"""agent/xclient.py: OAuth 1.0a signing against X's published example, and dry-run safety."""
import json

import pytest

from agent import xclient
from agent.xclient import Credentials, XClient, XError

# "Creating a signature", developer.x.com (OAuth 1.0a) — the documented worked example.
DOC_CREDS = Credentials(
    api_key="xvz1evFS4wEEPTGEFPHBog",
    api_secret="kAcSOqF21Fu85e7zjz7ZN2U4ZRhfV3WpwPAoE3Z7kBw",
    access_token="370773112-GmHxMAgYyLbNEtIKZeRNFsMKPR9EyMZeS9weJAEb",
    access_secret="LswwdoUaIvS8ltyTt5jkRh4J50vUPVVHtR2YPi5kE",
)
DOC_NONCE = "kYjzVBB8Y0ZFabxSWbWovY3uYSQ2pTgmZeNu2VS4cg"
DOC_TIMESTAMP = "1318622958"
DOC_URL = "https://api.twitter.com/1.1/statuses/update.json?include_entities=true"
DOC_FORM = {"status": "Hello Ladies + Gentlemen, a signed OAuth request!"}
DOC_SIGNATURE = "hCtSmYh+iHYCEqBWrE7C7hYmtUk="


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("a test tried to reach X")
    monkeypatch.setattr(xclient, "urlopen", refuse)


def test_signature_matches_the_documented_example():
    params = {
        "include_entities": "true", **DOC_FORM,
        "oauth_consumer_key": DOC_CREDS.api_key, "oauth_nonce": DOC_NONCE,
        "oauth_signature_method": "HMAC-SHA1", "oauth_timestamp": DOC_TIMESTAMP,
        "oauth_token": DOC_CREDS.access_token, "oauth_version": "1.0",
    }
    sig = xclient.signature("POST", "https://api.twitter.com/1.1/statuses/update.json", params,
                            DOC_CREDS.api_secret, DOC_CREDS.access_secret)
    assert sig == DOC_SIGNATURE


def test_authorization_header_signs_query_and_form_params():
    header = xclient.authorization("POST", DOC_URL, DOC_CREDS, form=DOC_FORM,
                                   nonce=DOC_NONCE, timestamp=DOC_TIMESTAMP)
    assert header.startswith("OAuth ")
    assert 'oauth_signature="hCtSmYh%2BiHYCEqBWrE7C7hYmtUk%3D"' in header
    assert "include_entities" not in header and "status" not in header


def test_percent_encoding_is_rfc3986():
    assert xclient.percent("Ladies + Gentlemen!*~") == "Ladies%20%2B%20Gentlemen%21%2A~"


def test_dry_run_is_the_default_and_logs_without_secrets(tmp_path):
    lines = []
    secret = Credentials("k", "SECRET-api", "t", "SECRET-access")
    client = XClient(secret, log=lines.append)
    frame = tmp_path / "f_000058.jpg"
    frame.write_bytes(b"\xff\xd8jpeg")
    assert client.upload_media(frame) is None
    out = client.post("hello https://8kedu.com/v/kCc8FmEb1nY")
    assert out == {"id": None, "text": "hello https://8kedu.com/v/kCc8FmEb1nY", "dry_run": True}
    assert len(lines) == 2
    assert all("SECRET" not in line for line in lines)
    tweet = json.loads(lines[1].removeprefix("[x dry-run] "))
    assert tweet["url"] == xclient.TWEETS_URL
    assert tweet["headers"]["Authorization"] == "OAuth <redacted>"
    assert tweet["body"] == {"text": "hello https://8kedu.com/v/kCc8FmEb1nY"}


def test_dry_run_needs_no_credentials():
    XClient(Credentials("", "", "", ""), log=lambda _: None).post("hi")


def test_live_refuses_to_start_without_every_key():
    with pytest.raises(XError, match="X_ACCESS_SECRET"):
        XClient(Credentials("k", "s", "t", ""), live=True)


def test_live_opt_in(monkeypatch):
    monkeypatch.delenv("X_POST_LIVE", raising=False)
    assert not xclient.live_requested()
    assert xclient.live_requested(True)
    monkeypatch.setenv("X_POST_LIVE", "1")
    assert xclient.live_requested()


class _Reply:
    def __init__(self, body):
        self.body = json.dumps(body).encode()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        return self.body


def test_live_post_sends_a_signed_json_request(tmp_path):
    sent = []

    def opener(req, timeout):
        sent.append(req)
        if "upload" in req.full_url:
            return _Reply({"media_id_string": "777"})
        return _Reply({"data": {"id": "1850", "text": "hi"}})

    client = XClient(DOC_CREDS, live=True, log=lambda _: None, opener=opener)
    frame = tmp_path / "f.jpg"
    frame.write_bytes(b"\xff\xd8jpeg")
    media = client.upload_media(frame)
    assert media is not None
    out = client.post("hi", [media])
    assert out == {"id": "1850", "text": "hi", "dry_run": False}
    upload, tweet = sent
    assert upload.full_url == xclient.MEDIA_UPLOAD_URL
    assert upload.get_header("Content-type").startswith("multipart/form-data; boundary=")
    assert b'name="media"; filename="f.jpg"' in upload.data
    assert tweet.full_url == xclient.TWEETS_URL
    assert json.loads(tweet.data) == {"text": "hi", "media": {"media_ids": ["777"]}}
    assert tweet.get_header("Authorization").startswith('OAuth oauth_consumer_key="xvz1')
