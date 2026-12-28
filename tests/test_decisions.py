import io
import json
from typing import Any

import pytest

from agent import decisions


class _Response:
    def __init__(self, payload: dict[str, Any]) -> None:
        self._body = json.dumps(payload).encode()

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> "_Response":
        return self

    def __exit__(self, *_args: Any) -> None:
        return None


def test_decision_client_parses_answers_and_sets_user_agent(monkeypatch):
    captured: dict[str, Any] = {}

    def fake_urlopen(request, timeout):
        captured["url"] = request.full_url
        captured["headers"] = dict(request.header_items())
        captured["body"] = json.loads(request.data.decode())
        captured["timeout"] = timeout
        return _Response({
            "answers": {
                "pick": {
                    "type": "choice", "choice": "b",
                    "probabilities": {"a": 0.2, "b": 0.8}, "confidence": 0.8,
                },
                "level": {
                    "type": "score", "score": 1.5,
                    "probabilities": {"0": 0.1, "1": 0.3, "2": 0.6},
                    "confidence": 0.6,
                },
                "yes": {"type": "noul", "noul": 0.7, "confidence": 0.7},
            },
            "usage": {"input_tokens": 12},
        })

    monkeypatch.setattr(decisions.urllib.request, "urlopen", fake_urlopen)
    client = decisions.DecisionClient(api_key="key", session="session")
    answers = client.ask(
        "state",
        {"pick": decisions.choice("choose", {"a": "A", "b": "B"})},
    )
    assert captured["headers"]["User-agent"] == "8kEdu-analysis/1.0"
    assert captured["body"]["model"] == "gemini-decision-2"
    assert captured["timeout"] == 60.0
    assert answers["pick"].choice() == "b"
    assert answers["pick"].probability("b") == pytest.approx(0.8)
    assert answers["level"].expected_level() == pytest.approx(1.5)
    assert answers["yes"].noul == pytest.approx(0.7)
    assert client.calls == 1
    assert client.usage == [{"input_tokens": 12}]


def test_decision_client_unavailable_without_key():
    client = decisions.DecisionClient(api_key="")
    assert not client.available
    with pytest.raises(decisions.DecisionUnavailable):
        client.ask("state", {"q": decisions.noul("q", "yes", "no")})


def test_decision_client_rejects_error_payload(monkeypatch):
    monkeypatch.setattr(
        decisions.urllib.request, "urlopen",
        lambda request, timeout: _Response({"error": {"message": "bad"}}))
    client = decisions.DecisionClient(api_key="key")
    with pytest.raises(decisions.DecisionUnavailable):
        client.ask("state", {"q": decisions.noul("q", "yes", "no")})


def test_decision_image_block_encodes_frame(monkeypatch, tmp_path):
    frame = tmp_path / "frame.jpg"
    frame.write_bytes(b"jpeg-bytes")
    monkeypatch.setattr(decisions.analyze, "_jpeg_bytes", lambda path, max_px: b"raw")
    block = decisions.image_block(frame, max_px=512)
    assert block["type"] == "image_url"
    assert block["image_url"]["url"].startswith("data:image/jpeg;base64,")
    buffer = io.BytesIO()
    buffer.write(frame.read_bytes())
    assert buffer.getvalue() == b"jpeg-bytes"
