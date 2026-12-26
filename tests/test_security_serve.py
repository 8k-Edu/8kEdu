"""Security regressions for serve.py: SSRF, on-disk cloud keys, path escapes, HTML reflection,
and exception text leaking to clients."""
import contextlib
import io
import json
import socket
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.responses import FileResponse, JSONResponse

import serve
from agent import flags, free_models, widget_store


def _payload(result: object) -> dict[str, object]:
    assert isinstance(result, dict), result
    return {str(key): value for key, value in result.items()}


def _json_response(result: object) -> JSONResponse:
    assert isinstance(result, JSONResponse), result
    return result


def _body_text(response: JSONResponse) -> str:
    return bytes(response.body).decode()


def _addrinfo(ip: str) -> list[tuple[int, int, int, str, tuple[str, int]]]:
    family = socket.AF_INET6 if ":" in ip else socket.AF_INET
    return [(family, socket.SOCK_STREAM, 6, "", (ip, 80))]


class TestOutboundUrl:
    def test_blocks_metadata_and_non_http_targets_before_opening(self, monkeypatch):
        called = []
        monkeypatch.setattr(serve, "urlopen", lambda *a, **k: called.append(a))

        for url in (
            "ftp://192.168.1.5/v1",
            "file:///etc/passwd",
            "http://169.254.169.254/latest/meta-data/",
            "http://[fe80::1]/v1",
            "http://[::ffff:169.254.169.254]/v1",
            "http://[fd00:ec2::254]/v1",
            "http://0.0.0.0/v1",
            "http://metadata.google.internal/v1",
            "http://user:pass@192.168.1.5/v1",
        ):
            assert serve._model_payload(url) == {}, url

        assert called == []

    def test_blocks_hostnames_that_resolve_to_link_local(self, monkeypatch):
        monkeypatch.setattr(socket, "getaddrinfo",
                            lambda *_a, **_k: _addrinfo("169.254.169.254"))
        called = []
        monkeypatch.setattr(serve, "urlopen", lambda *a, **k: called.append(a))

        assert serve._model_payload("http://dgx.example:8000/v1/models") == {}
        assert called == []

    @pytest.mark.parametrize("ip", ["127.0.0.1", "192.168.1.50", "10.0.0.8"])
    def test_loopback_and_lan_endpoints_still_work(self, monkeypatch, ip):
        monkeypatch.setattr(
            serve, "urlopen",
            lambda *a, **k: contextlib.closing(io.BytesIO(b'{"data":[{"id":"m1"}]}')))
        url = f"http://{ip}:8000/v1/models"
        assert serve._model_payload(url) == {"data": [{"id": "m1"}]}

    def test_a_hostname_resolving_to_lan_is_allowed(self, monkeypatch):
        monkeypatch.setattr(socket, "getaddrinfo",
                            lambda *_a, **_k: _addrinfo("192.168.1.20"))
        monkeypatch.setattr(
            serve, "urlopen",
            lambda *a, **k: contextlib.closing(io.BytesIO(b'{"data":[{"id":"m1"}]}')))

        assert serve._model_payload("http://dgx.lan:8000/v1/models") == {
            "data": [{"id": "m1"}]}

    def test_redirects_to_blocked_targets_are_refused(self, monkeypatch):
        handler = serve._SafeRedirectHandler()
        request = serve.Request("http://192.168.1.5/v1")
        with pytest.raises(ValueError):
            handler.redirect_request(request, None, 302, "Found", {}, "http://169.254.169.254/")

        monkeypatch.setattr(serve.HTTPRedirectHandler, "redirect_request",
                            lambda *_a, **_k: request)
        assert handler.redirect_request(request, None, 302, "Found", {},
                                        "http://192.168.1.5/other") is request


class TestCloudConfig:
    def test_setting_endpoint_never_writes_the_api_key(self, monkeypatch, tmp_path):
        cfg_file = tmp_path / ".cloud_endpoint.json"
        monkeypatch.setattr(serve, "_CLOUD_CFG_FILE", cfg_file)
        monkeypatch.setattr(serve, "_cloud_cfg", {})
        monkeypatch.setattr(serve, "_identify", lambda _auth: {"is_admin": True})

        out = serve.set_cloud_endpoint(serve.CloudEndpointReq(
            base_url="http://192.168.1.5:8000/v1", model="m1", api_key="operator-secret"))

        assert out["ok"] is True
        assert "operator-secret" not in cfg_file.read_text()
        assert json.loads(cfg_file.read_text()) == {
            "base_url": "http://192.168.1.5:8000/v1", "model": "m1"}
        assert serve._cloud_cfg["api_key"] == "operator-secret"

    def test_a_legacy_disk_key_is_ignored_stripped_and_replaced_from_env(self, monkeypatch, tmp_path):
        cfg_file = tmp_path / ".cloud_endpoint.json"
        cfg_file.write_text(json.dumps({
            "base_url": "http://192.168.1.5:8000/v1", "model": "m1",
            "api_key": "legacy-disk-secret"}))
        monkeypatch.setattr(serve, "_CLOUD_CFG_FILE", cfg_file)
        monkeypatch.setenv("KEDU_CLOUD_API_KEY", "env-secret")
        monkeypatch.setattr(serve, "_cloud_cfg", {})

        serve._load_cloud_cfg()

        assert serve._cloud_cfg == {
            "base_url": "http://192.168.1.5:8000/v1", "model": "m1",
            "api_key": "env-secret"}
        raw = cfg_file.read_text()
        assert "legacy-disk-secret" not in raw
        assert json.loads(raw) == {"base_url": "http://192.168.1.5:8000/v1", "model": "m1"}


class TestPathSafety:
    def test_data_paths_cannot_escape_the_data_root(self, monkeypatch, tmp_path):
        root = tmp_path / "data"
        (root / "vid").mkdir(parents=True)
        outside = tmp_path / "outside"
        outside.mkdir()
        (root / "vid" / "link").symlink_to(outside)
        monkeypatch.setattr(serve, "DATA", root)

        assert serve._safe_data_path("vid", "frames.json") == (root / "vid" / "frames.json").resolve()
        for pieces in (("..",), ("../outside",), ("/etc/passwd",), ("vid", "..", "..", "etc")):
            with pytest.raises(ValueError):
                serve._safe_data_path(*pieces)
        with pytest.raises(ValueError):
            serve._safe_data_path("vid", "link", "secret.txt")

    def test_traversal_ids_never_read_or_write_outside_data(self, monkeypatch, tmp_path):
        root = tmp_path / "data"
        root.mkdir()
        outside = tmp_path / "secret"
        outside.mkdir()
        (outside / "transcript.json").write_text('[{"start": 0, "text": "outside"}]')
        (outside / "frames.json").write_text('[{"time": 0, "file": "x.jpg"}]')
        monkeypatch.setattr(serve, "DATA", root)
        monkeypatch.setattr(serve, "_db", None)

        assert serve.frames_for("../secret") == []
        assert serve._window_around("../secret", 1) == ""
        assert serve._ensure_transcript("../secret") == []
        assert serve.have_transcript("../secret")["have"] is False
        refused = _json_response(serve.put_transcript(serve.TranscriptPost(
            video="../secret", cues=[{"start": 0, "text": "overwrite"}])))
        assert refused.status_code == 400
        assert (outside / "transcript.json").read_text() == '[{"start": 0, "text": "outside"}]'

    def test_upload_files_reject_traversal_names(self, monkeypatch, tmp_path):
        root = tmp_path / "data"
        vid = "up-0123456789ab"
        (root / vid).mkdir(parents=True)
        (root / vid / "concepts.json").write_text("[]")
        (tmp_path / "secret.txt").write_text("secret")
        monkeypatch.setattr(serve, "DATA", root)

        refused = _json_response(serve.upload_file(vid, "../secret.txt"))
        assert refused.status_code == 404
        served = serve.upload_file(vid, "concepts.json")
        assert isinstance(served, FileResponse)
        assert served.path == root / vid / "concepts.json"


class TestSharePageEscaping:
    def test_bare_index_escapes_href_and_script_values(self):
        page = serve._bare_index('"><script>alert(1)</script>')

        assert "<script>alert(1)" not in page
        assert "&quot;&gt;&lt;script&gt;" in page
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in page

    def test_share_page_rejects_a_script_tag_id_without_reflecting_it(self):
        response = serve.video_share_page("<script>alert(1)</script>")

        assert response.status_code == 404
        assert b"alert(1)" not in response.body


class TestStackTracesAreNotExposed:
    def test_save_rejections_return_curated_policy_messages(self, monkeypatch):
        spec: dict[str, object] = {"widget": "softmax", "title": "S", "time": 1, "params": {}}

        def sign_in_boom(*_a, **_k):
            raise widget_store.SaveRejected(
                "guest widgets aren't being kept — sign in to save this at /secret")

        monkeypatch.setattr(widget_store, "save", sign_in_boom)
        refused = serve._persisted(spec, "vid", "guest", {})
        assert refused["saved"] is False
        assert "sign in" in str(refused["save_error"])
        assert "/secret" not in str(refused["save_error"])

        def boom(*_a, **_k):
            raise widget_store.SaveRejected("internal /secret/path detail")

        monkeypatch.setattr(widget_store, "save", boom)
        refused = serve._persisted(spec, "vid", "auth-u", {})
        assert refused["saved"] is False
        error = str(refused["save_error"])
        assert "/secret" not in error
        assert "internal" not in error

    def test_saved_widgets_storage_errors_are_generic(self, monkeypatch):
        def bad(_video):
            raise widget_store.BadVideoId("unusable video id: '../../secret'")

        monkeypatch.setattr(widget_store, "load", bad)
        response = _json_response(serve.saved_widgets("../../secret"))
        assert response.status_code == 400
        assert "secret" not in _body_text(response)

        def down(_video):
            raise widget_store.StoreUnavailable("/srv/data/vid/user_concepts.json: boom")

        monkeypatch.setattr(widget_store, "load", down)
        response = _json_response(serve.saved_widgets("vid"))
        assert response.status_code == 503
        assert "/srv" not in _body_text(response)
        assert "boom" not in _body_text(response)

    def test_transcript_write_failure_does_not_leak_os_error(self, monkeypatch, tmp_path):
        monkeypatch.setattr(serve, "DATA", tmp_path)

        def fail(_self, _data, **_kwargs):
            raise OSError("/secret/disk/path is full")

        monkeypatch.setattr(Path, "write_text", fail)
        response = _json_response(serve.put_transcript(serve.TranscriptPost(
            video="kCc8FmEb1nY", cues=[{"start": 0, "text": "x"}])))
        assert response.status_code == 503
        assert "/secret" not in _body_text(response)

    def test_flag_write_failure_does_not_leak_os_error(self, monkeypatch):
        monkeypatch.setattr(serve, "_team_member", lambda _auth: "teammate")

        def fail(_changes):
            raise OSError("/secret/disk/flags.json is full")

        monkeypatch.setattr(flags, "update", fail)
        response = _json_response(serve.set_flags(
            serve.FlagUpdate(guest_saves=False), "Bearer t"))
        assert response.status_code == 503
        assert "/secret" not in _body_text(response)

    def test_model_failures_keep_typed_messages_without_raw_text(self):
        busy = serve._ask_failure(free_models.FreeTierBusyError(
            "free models busy — internal /secret token=opaque"))
        assert busy is not None
        assert busy["busy"] is True
        assert "free models busy" in str(busy["error"])
        assert "/secret" not in str(busy["error"])
        assert "opaque" not in str(busy["error"])

        failed = serve._ask_failure(free_models.AllModelsFailedError(
            "all failed at /secret with header Bearer opaque"))
        assert failed is not None
        assert "all free models failed" in str(failed["error"])
        assert "/secret" not in str(failed["error"])

        expired = serve._ask_failure(serve.CloudUnavailable(
            "ChatGPT sign-in expired — sign in again (/secret token=opaque)"))
        assert expired is not None
        assert "expired" in str(expired["error"])
        assert "/secret" not in str(expired["error"])

    def test_transcript_answer_free_model_failure_is_curated(self, monkeypatch, tmp_path):
        root = tmp_path / "data"
        (root / "KfODG5REyss").mkdir(parents=True)
        (root / "KfODG5REyss" / "transcript.json").write_text(
            json.dumps([{"start": 0, "end": 1, "text": "hi"}]))
        monkeypatch.setattr(serve, "DATA", root)

        class Broken:
            @staticmethod
            def ask_text(prompt: str, system: str | None = None) -> str:
                raise free_models.FreeTierBusyError("free models busy — /secret detail")

        req = serve.Ask(text="", time=1, video="KfODG5REyss", ask="?")
        out = serve._transcript_answer(req, Broken(), "m")
        assert out is not None
        error = str(out["error"])
        assert "free models busy" in error
        assert "/secret" not in error
