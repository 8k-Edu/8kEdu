"""/v/<id>: the public share page and the link-preview tags crawlers read from it."""
import json
import re

from fastapi.testclient import TestClient

import serve
from agent import video_page

VID = "kCc8FmEb1nY"
INDEX = ('<!doctype html><html><head><meta charset="UTF-8" />'
         '<title>8kEdu — old</title>'
         '<script type="module" src="/assets/index.js"></script></head>'
         '<body><div id="root"></div></body></html>')


def _site(tmp_path, monkeypatch, concepts, meta=None):
    data = tmp_path / "data"
    (data / VID).mkdir(parents=True)
    (data / VID / "concepts.json").write_text(json.dumps(concepts))
    if meta:
        (data / VID / "metadata.json").write_text(json.dumps(meta))
    monkeypatch.setattr(video_page, "DATA", data)
    root, sub = tmp_path / "dist-root", tmp_path / "dist"
    root.mkdir()
    sub.mkdir()
    (root / "index.html").write_text(INDEX)
    (sub / "index.html").write_text(INDEX.replace("/assets/", "/8kedu/assets/"))
    monkeypatch.setattr(serve, "SITE_BUILDS", {"": root, "/8kedu": sub})
    monkeypatch.delenv("KEDU_PUBLIC_URL", raising=False)
    return TestClient(serve.app)


def _meta(page: str, prop: str) -> str | None:
    m = re.search(rf'<meta (?:property|name)="{re.escape(prop)}" content="([^"]*)"', page)
    if m is None:
        return None
    value = m.group(1)
    assert isinstance(value, str)
    return value


SPECS = [
    {"has_concept": True, "widget": "softmax", "title": "Softmax", "explanation": "x", "params": {"logits": [1, 2]}, "time": 5},
    {"has_concept": True, "widget": "attention", "title": "Attention", "explanation": "y", "params": {}, "time": 9},
]


def test_share_page_carries_per_video_preview_tags(tmp_path, monkeypatch):
    client = _site(tmp_path, monkeypatch, SPECS, {"title": "Let's build GPT"})
    r = client.get(f"/v/{VID}")
    assert r.status_code == 200
    page = r.text
    assert _meta(page, "og:title") == "Let&#x27;s build GPT — interactive"
    description = _meta(page, "og:description")
    assert description is not None
    assert "2 interactive widgets (softmax, attention)" in description
    assert _meta(page, "og:image") == f"https://i.ytimg.com/vi/{VID}/hqdefault.jpg"
    assert _meta(page, "og:url") == f"https://8kedu.com/v/{VID}"
    assert _meta(page, "twitter:card") == "summary_large_image"
    assert "<title>Let&#x27;s build GPT — interactive</title>" in page
    assert 'src="/assets/index.js"' in page  # the root build, so its assets resolve


def test_values_are_html_escaped(tmp_path, monkeypatch):
    client = _site(tmp_path, monkeypatch, SPECS, {"title": '"><script>alert(1)</script>'})
    page = client.get(f"/v/{VID}").text
    assert "<script>alert(1)" not in page
    assert "&quot;&gt;&lt;script&gt;" in page


def test_subpath_host_gets_its_own_build_and_url(tmp_path, monkeypatch):
    client = _site(tmp_path, monkeypatch, SPECS)
    page = client.get(f"/v/{VID}", headers={"X-Forwarded-Prefix": "/8kedu"}).text
    assert 'src="/8kedu/assets/index.js"' in page
    assert _meta(page, "og:url") == f"https://dev.perspectivity.co/8kedu/v/{VID}"


def test_unknown_video_still_serves_the_app(tmp_path, monkeypatch):
    client = _site(tmp_path, monkeypatch, SPECS)
    r = client.get("/v/AAAAAAAAAAA")
    assert r.status_code == 200
    assert _meta(r.text, "og:url") == "https://8kedu.com/v/AAAAAAAAAAA"
    assert '<div id="root">' in r.text


def test_malformed_id_is_404(tmp_path, monkeypatch):
    client = _site(tmp_path, monkeypatch, SPECS)
    assert client.get("/v/not-an-id").status_code == 404


def test_missing_build_falls_back_to_a_redirect(tmp_path, monkeypatch):
    client = _site(tmp_path, monkeypatch, SPECS)
    monkeypatch.setattr(serve, "SITE_BUILDS", {"": tmp_path / "nowhere", "/8kedu": tmp_path / "nowhere"})
    page = client.get(f"/v/{VID}").text
    assert f"/?v={VID}" in page
    assert _meta(page, "og:url") == f"https://8kedu.com/v/{VID}"


def test_public_url_honours_the_env(monkeypatch):
    monkeypatch.setenv("KEDU_PUBLIC_URL", "https://example.org/")
    assert video_page.public_url(VID) == f"https://example.org/v/{VID}"


def test_duration_falls_back_to_pipeline_outputs(tmp_path):
    (tmp_path / VID).mkdir()
    (tmp_path / VID / "transcript.json").write_text(json.dumps([{"start": 0, "end": 120.5, "text": "hi"}]))
    (tmp_path / VID / "frames.json").write_text(json.dumps([{"time": 99.0, "file": "f.jpg"}]))
    assert video_page.duration(VID, tmp_path) == 120.5
    (tmp_path / VID / "metadata.json").write_text(json.dumps({"duration": 400.0}))
    assert video_page.duration(VID, tmp_path) == 400.0
