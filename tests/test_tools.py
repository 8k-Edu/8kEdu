"""Apify credentials travel in a header, never in a URL or an error string."""
from agent import tools

TOKEN = "example-" + "value"


class Reply:
    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def read(self):
        return b'[{"id": "vid12345678"}]'


def test_the_apify_token_is_not_put_in_the_request_url(monkeypatch):
    seen = {}

    def open_request(request, timeout):
        seen["url"] = request.full_url
        seen["authorization"] = request.get_header("Authorization")
        return Reply()

    monkeypatch.setenv("APIFY_API_TOKEN", TOKEN)
    monkeypatch.setattr(tools.urllib.request, "urlopen", open_request)

    tools._monitor_apify("https://www.youtube.com/@x/videos", 1)

    assert TOKEN not in seen["url"]
    assert seen["authorization"] == f"Bearer {TOKEN}"


def test_a_failed_monitor_does_not_return_the_token(monkeypatch):
    def fail(*_args, **_kwargs):
        raise RuntimeError(f"GET https://api.apify.com/v2/x?token={TOKEN}")

    monkeypatch.setattr(tools, "_monitor_apify", fail)
    monkeypatch.setattr(tools, "_monitor_ytdlp", fail)

    out = tools.monitor_channel("@x")

    assert TOKEN not in out["error"]
