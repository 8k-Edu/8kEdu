import io
import json
from types import TracebackType
from typing import override

import pytest

from agent import trypostclient, xclient


class _Resp(io.BytesIO):
    @override
    def __enter__(self): return self

    @override
    def __exit__(self, exc_type: type[BaseException] | None, exc_val: BaseException | None,
                 exc_tb: TracebackType | None) -> None:
        return None


def _opener(replies, seen):
    def open_(req, timeout=None):
        seen.append((req.get_method(), req.full_url, req.data, dict(req.header_items())))
        return _Resp(json.dumps(replies.pop(0)).encode())
    return open_


def test_dry_run_sends_nothing():
    seen, lines = [], []
    c = trypostclient.TryPostClient(live=False, log=lines.append, opener=_opener([], seen))
    out = c.post("hello")
    assert out == {"id": None, "text": "hello", "dry_run": True}
    assert seen == [] and "trypost dry-run" in lines[0]


def test_live_needs_url_and_key(monkeypatch):
    monkeypatch.delenv("TRYPOST_URL", raising=False)
    monkeypatch.delenv("TRYPOST_API_KEY", raising=False)
    with pytest.raises(xclient.XError):
        trypostclient.TryPostClient(live=True)


def test_live_posts_once_per_connected_channel_with_the_image(tmp_path):
    img = tmp_path / "k.jpg"
    img.write_bytes(b"\xff\xd8jpeg")
    replies = [
        {"data": [{"id": "a1", "platform": "bluesky", "username": "kedu", "status": "connected"},
                  {"id": "a2", "platform": "mastodon", "username": "kedu", "status": "token_expired"}]},
        {"data": {"id": "p1"}}, {"data": {}}, {"data": {"id": "p1"}},
    ]
    seen = []
    c = trypostclient.TryPostClient(live=True, log=lambda *_: None, opener=_opener(replies, seen),
                                    base="https://post.example/", key="k")
    c.upload_media(img)
    out = c.post("hello")
    assert out["id"] == "p1" and out["failures"] == []
    methods = [(m, u.removeprefix("https://post.example/api")) for m, u, *_ in seen]
    assert methods == [("GET", "/social-accounts"), ("POST", "/posts"),
                       ("POST", "/posts/p1/media"), ("PUT", "/posts/p1")]
    assert json.loads(seen[1][2]) == {"social_account_id": "a1", "content": "hello", "status": "draft"}
    assert json.loads(seen[3][2]) == {"status": "publishing"}
    assert seen[0][3]["Authorization"] == "Bearer k"


def test_selector_prefers_trypost_when_configured(monkeypatch):
    monkeypatch.setenv("TRYPOST_URL", "https://post.example")
    monkeypatch.setenv("TRYPOST_API_KEY", "k")
    assert isinstance(trypostclient.client(live=False), trypostclient.TryPostClient)
    monkeypatch.delenv("TRYPOST_API_KEY")
    assert isinstance(trypostclient.client(live=False), xclient.XClient)
