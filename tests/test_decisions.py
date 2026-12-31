import io
import json
import urllib.error
from email.message import Message
from typing import Any, cast

import pytest
from pydantic import ValidationError

from agent import decisions

_ANSWERS: dict[str, Any] = {
    "pick": {
        "type": "choice", "choice": "b",
        "probabilities": {"a": 0.2, "b": 0.8}, "confidence": 0.8,
    },
    "level": {
        "type": "score", "score": 1.5,
        "probabilities": {"0": 0.1, "1": 0.3, "2": 0.6}, "confidence": 0.6,
    },
    "yes": {"type": "noul", "noul": 0.7, "confidence": 0.7},
}


class _Response:
    def __init__(self, payload: Any) -> None:
        self._body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> "_Response":
        return self

    def __exit__(self, *_args: Any) -> None:
        return None


def _http_error(code: int, detail: str = "") -> urllib.error.HTTPError:
    return urllib.error.HTTPError(
        "https://decision.test", code, "boom", Message(), io.BytesIO(detail.encode()))


def _scripted(monkeypatch, outcomes: list[Any]) -> dict[str, Any]:
    captured: dict[str, Any] = {"requests": []}

    def fake_urlopen(request, timeout):
        captured["requests"].append({"body": json.loads(request.data.decode()),
                                     "headers": dict(request.header_items()),
                                     "timeout": timeout})
        outcome = outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return _Response(outcome)

    monkeypatch.setattr(decisions.urllib.request, "urlopen", fake_urlopen)
    return captured


def _questions() -> dict[str, decisions.Question]:
    return {
        "yes": decisions.noul("is it taught?", "taught", "not taught"),
        "level": decisions.score("how important?", ["skip", "minor", "core"]),
        "pick": decisions.choice("which is better?", {"a": "first", "b": "second"}),
    }


def test_decision_client_sends_typed_request_and_parses_answers(monkeypatch):
    captured = _scripted(monkeypatch, [{"answers": _ANSWERS,
                                        "usage": {"input_tokens": 12}}])
    client = decisions.DecisionClient(api_key="key", session="session")
    answers = client.ask("state", _questions(), assets={"notes": "n"})

    request = captured["requests"][0]
    body = request["body"]
    assert request["headers"]["User-agent"] == "8kEdu-analysis/1.0"
    assert request["headers"]["X-opencode-session"] == "session"
    assert request["timeout"] == 60.0
    assert body["model"] == "gemini-decision-2"
    assert body["state"] == "state"
    assert body["assets"] == {"notes": "n"}
    assert body["questions"]["yes"] == {
        "type": "noul", "instructions": "is it taught?",
        "criteria": {"true": "taught", "false": "not taught"},
    }
    assert body["questions"]["level"]["criteria"] == ["skip", "minor", "core"]
    assert body["questions"]["pick"]["criteria"] == {"a": "first", "b": "second"}

    assert answers.choice("pick") == "b"
    assert answers.probability("pick", "b") == pytest.approx(0.8)
    assert answers.level("level") == pytest.approx(1.5)
    assert answers.fraction("level") == pytest.approx(0.75)
    assert answers.noul("yes") == pytest.approx(0.7)
    assert len(answers) == 3
    assert set(answers.names()) == {"yes", "level", "pick"}
    assert "yes" in answers
    assert client.calls == 1
    assert client.usage == [{"input_tokens": 12}]


def test_decision_client_omits_absent_assets(monkeypatch):
    captured = _scripted(monkeypatch, [{"answers": {"yes": _ANSWERS["yes"]}}])
    decisions.DecisionClient(api_key="key").ask(
        "state", {"yes": decisions.noul("q", "yes", "no")})
    assert "assets" not in captured["requests"][0]["body"]


def test_decision_client_sends_text_and_image_state_blocks(monkeypatch, tmp_path):
    frame = tmp_path / "frame.jpg"
    frame.write_bytes(b"jpeg")
    monkeypatch.setattr(decisions.analyze, "_jpeg_bytes", lambda path, max_px: b"raw")
    captured = _scripted(monkeypatch, [{"answers": {"yes": _ANSWERS["yes"]}}])
    decisions.DecisionClient(api_key="key").ask(
        [{"type": "text", "text": "look"}, decisions.image_block(frame)],
        {"yes": decisions.noul("q", "yes", "no")})
    state = captured["requests"][0]["body"]["state"]
    assert state[0] == {"type": "text", "text": "look"}
    assert state[1]["type"] == "image_url"
    assert state[1]["image_url"]["url"].startswith("data:image/jpeg;base64,")


def test_question_factories_are_indexable_mappings():
    question = decisions.noul("is it taught?", "taught", "not taught")
    assert isinstance(question, dict)
    assert question["type"] == "noul"
    assert question["criteria"] == {"true": "taught", "false": "not taught"}
    assert question.get("instructions") == "is it taught?"
    assert "criteria" in question
    assert json.loads(json.dumps(question)) == dict(question)
    assert isinstance(question.body, decisions.NoulQuestion)
    assert question.body.criteria.true == "taught"

    assert decisions.score("q", ["a", "b"])["criteria"] == ["a", "b"]
    assert decisions.choice("q", {"a": "A"})["criteria"] == {"a": "A"}


def test_question_factories_reject_empty_criteria():
    with pytest.raises(ValidationError):
        decisions.score("how important?", [])
    with pytest.raises(ValidationError):
        decisions.choice("which is better?", {})


def test_ask_rejects_malformed_questions_before_posting(monkeypatch):
    monkeypatch.setattr(decisions.urllib.request, "urlopen",
                        lambda *args, **kwargs: pytest.fail("posted a malformed request"))
    client = decisions.DecisionClient(api_key="key")
    with pytest.raises(decisions.DecisionUnavailable):
        client.ask("state", cast(Any, {
            "yes": {"type": "noul", "instructions": "missing criteria"}}))
    with pytest.raises(decisions.DecisionUnavailable):
        client.ask("state", cast(Any, {"yes": {"type": "verdict", "instructions": "x"}}))


def test_ask_rejects_malformed_state_before_posting(monkeypatch):
    monkeypatch.setattr(decisions.urllib.request, "urlopen",
                        lambda *args, **kwargs: pytest.fail("posted a malformed state"))
    client = decisions.DecisionClient(api_key="key")
    with pytest.raises(decisions.DecisionUnavailable):
        client.ask([{"type": "text"}], {"yes": decisions.noul("q", "yes", "no")})
    with pytest.raises(decisions.DecisionUnavailable):
        client.ask([{"type": "audio", "url": "x"}], {"yes": decisions.noul("q", "yes", "no")})


@pytest.mark.parametrize("answers", [
    {"yes": {"type": "noul"}},
    {"yes": {"type": "noul", "noul": 1.5}},
    {"yes": {"type": "verdict", "verdict": "yes"}},
    {"level": {"type": "score", "probabilities": {"high": 1.0}}},
    {"level": {"type": "score", "probabilities": {"1": 2.0}}},
    {"yes": {"type": "noul", "noul": 0.5, "confidence": -0.2}},
])
def test_decision_client_rejects_malformed_answers(monkeypatch, answers):
    _scripted(monkeypatch, [{"answers": answers}])
    client = decisions.DecisionClient(api_key="key")
    with pytest.raises(decisions.DecisionUnavailable):
        client.ask("state", {"yes": decisions.noul("q", "yes", "no")})


@pytest.mark.parametrize("payload", [
    b"not json",
    b"[]",
    {},
    {"error": {"message": "bad"}},
    {"answers": []},
    {"answers": {}},
    {"answers": _ANSWERS, "usage": {"input_tokens": "lots"}},
])
def test_decision_client_rejects_unusable_responses(monkeypatch, payload):
    _scripted(monkeypatch, [payload])
    client = decisions.DecisionClient(api_key="key")
    with pytest.raises(decisions.DecisionUnavailable):
        client.ask("state", {"yes": decisions.noul("q", "yes", "no")})
    assert client.usage == []


def test_decision_client_keeps_extra_usage_fields(monkeypatch):
    _scripted(monkeypatch, [{"answers": {"yes": _ANSWERS["yes"]},
                             "usage": {"input_tokens": 12, "cache_read": 3}}])
    client = decisions.DecisionClient(api_key="key")
    client.ask("state", {"yes": decisions.noul("q", "yes", "no")})
    assert client.usage == [{"input_tokens": 12, "cache_read": 3}]


def test_decision_client_retries_retryable_http_errors(monkeypatch):
    sleeps: list[float] = []
    monkeypatch.setattr(decisions.time, "sleep", sleeps.append)
    _scripted(monkeypatch, [_http_error(503), {"answers": {"yes": _ANSWERS["yes"]}}])
    client = decisions.DecisionClient(api_key="key")
    answers = client.ask("state", {"yes": decisions.noul("q", "yes", "no")})
    assert answers.noul("yes") == pytest.approx(0.7)
    assert client.calls == 2
    assert sleeps == [0.5]


def test_decision_client_does_not_retry_client_errors(monkeypatch):
    sleeps: list[float] = []
    monkeypatch.setattr(decisions.time, "sleep", sleeps.append)
    _scripted(monkeypatch, [_http_error(400, "bad request")])
    client = decisions.DecisionClient(api_key="key")
    with pytest.raises(decisions.DecisionUnavailable, match="HTTP 400: bad request"):
        client.ask("state", {"yes": decisions.noul("q", "yes", "no")})
    assert client.calls == 1
    assert sleeps == []


def test_decision_client_gives_up_after_attempts(monkeypatch):
    sleeps: list[float] = []
    monkeypatch.setattr(decisions.time, "sleep", sleeps.append)
    failure = urllib.error.URLError("offline")
    _scripted(monkeypatch, [failure, failure, failure])
    client = decisions.DecisionClient(api_key="key")
    with pytest.raises(decisions.DecisionUnavailable, match="decision request failed"):
        client.ask("state", {"yes": decisions.noul("q", "yes", "no")})
    assert client.calls == 3
    assert sleeps == [0.5, 1.0]


def test_decision_client_unavailable_without_key():
    client = decisions.DecisionClient(api_key="")
    assert not client.available
    with pytest.raises(decisions.DecisionUnavailable):
        client.ask("state", {"q": decisions.noul("q", "yes", "no")})


def test_decision_answer_expected_level_normalizes_probability_mass():
    answer = decisions.DecisionAnswer(
        kind="score", raw={"type": "score", "probabilities": {"0": 1.0, "4": 1.0}})
    assert answer.expected_level() == pytest.approx(2.0)
    assert answer.probability("4") == pytest.approx(1.0)
    assert answer.probability("9") == pytest.approx(0.0)
    assert answer.probability("core") == pytest.approx(0.0)


def test_decision_answer_falls_back_to_scalar_score_and_confidence():
    score = decisions.DecisionAnswer(kind="score", raw={"type": "score", "score": 3.0})
    assert score.expected_level() == pytest.approx(3.0)

    pick = decisions.DecisionAnswer(
        kind="choice", raw={"type": "choice", "choice": "b", "confidence": 0.9})
    assert pick.probability("b") == pytest.approx(0.9)
    assert pick.probability("a") == pytest.approx(0.0)

    yes = decisions.DecisionAnswer(kind="noul", raw={"type": "noul", "noul": 0.7})
    assert yes.expected_level() == pytest.approx(0.0)
    assert yes.choice() == ""
    assert yes.confidence == pytest.approx(0.0)


def test_decision_answer_rejects_mismatched_kind_and_raw():
    assert decisions.DecisionAnswer(
        kind="noul", raw={"type": "noul", "noul": 0.4}).kind == "noul"
    with pytest.raises(ValidationError):
        decisions.DecisionAnswer(kind="score", raw={"type": "noul", "noul": 0.4})
    with pytest.raises(ValidationError):
        decisions.DecisionAnswer(kind="noul", raw=cast(Any, "not an answer"))


def _answers(questions: dict[str, decisions.Question],
             raw: dict[str, Any]) -> decisions.DecisionAnswers:
    return decisions.DecisionAnswers(
        questions,
        {name: decisions.DecisionAnswer(kind=str(body.get("type")), raw=body)
         for name, body in raw.items()})


@pytest.mark.parametrize("raw", [
    {"yes": _ANSWERS["yes"]},
    {"yes": _ANSWERS["yes"], "level": _ANSWERS["level"], "pick": _ANSWERS["pick"],
     "surprise": _ANSWERS["yes"]},
    {"yes": _ANSWERS["yes"], "level": _ANSWERS["pick"], "pick": _ANSWERS["pick"]},
])
def test_answers_reject_missing_extra_and_wrong_kind(raw):
    with pytest.raises(decisions.DecisionUnavailable):
        _answers(_questions(), raw)


def test_answers_fraction_is_relative_to_its_own_scale():
    questions = {
        "three": decisions.score("q", ["a", "b", "c"]),
        "five": decisions.score("q", ["a", "b", "c", "d", "e"]),
        "one": decisions.score("q", ["only"]),
    }
    answers = _answers(questions, {
        "three": {"type": "score", "probabilities": {"2": 1.0}},
        "five": {"type": "score", "probabilities": {"4": 1.0}},
        "one": {"type": "score", "probabilities": {"0": 1.0}},
    })
    assert answers.fraction("three") == pytest.approx(1.0)
    assert answers.fraction("five") == pytest.approx(1.0)
    assert answers.fraction("one") == pytest.approx(0.0)
    assert answers.level("three") == pytest.approx(2.0)


def test_answers_accessors_reject_the_wrong_kind_and_unknown_names():
    answers = _answers(_questions(), dict(_ANSWERS))
    with pytest.raises(TypeError):
        answers.noul("pick")
    with pytest.raises(TypeError):
        answers.fraction("yes")
    with pytest.raises(KeyError):
        answers.noul("absent")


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
