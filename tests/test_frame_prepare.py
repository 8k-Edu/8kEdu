"""The learner's own key makes the call, so the server only ever hands out the prompt and takes
the answer back. These tests pin that contract: preparing needs no key at all, the prompt is the
server's own and stays versioned, and whatever the client brings back still has to pass the same
validation and caching as a server-made generation.
"""
import contextlib
import json
import tempfile
import unittest
from pathlib import Path
from typing import override
from unittest.mock import patch

from fastapi.responses import JSONResponse

import serve
from agent import widget_store

VIDEO = "kCc8FmEb1nY"
ORIGIN = "chrome-extension://abc"
ENGINE = "byok:openai"
AT = 3537.0
SPEC = ('{"has_concept":true,"widget":"softmax","title":"Softmax",'
        '"explanation":"Normalize logits","params":{"logits":[1,2]}}')


def payload(result: object) -> dict[str, object]:
    assert isinstance(result, dict), result
    return {str(key): value for key, value in result.items()}


def refusal(result: object) -> JSONResponse:
    assert isinstance(result, JSONResponse), result
    return result


class NoLimit:
    def hit(self, _identity: str) -> int | None:
        return None


class PrepareTestCase(unittest.TestCase):
    @override
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.events: list[dict[str, object]] = []
        serve._lru.clear()
        with serve._prepared_lock:
            serve._prepared.clear()
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(serve._lru.clear)

    @contextlib.contextmanager
    def _serving(self):
        with contextlib.ExitStack() as stack:
            for p in (
                patch.object(serve, "_db", None),
                patch.object(serve, "DATA", self.root),
                patch.object(widget_store, "DATA", self.root),
                patch.object(serve, "nearest_frame", return_value=None),
                patch.object(serve, "_genre_for", return_value="general"),
                patch.object(serve, "_fire_event", self.events.append),
                patch.object(serve, "_owner_for", return_value="auth-alice"),
                patch.object(serve, "_collect_transcript", lambda *_: None),
                patch.object(serve, "_window_around", return_value="teacher explains softmax"),
                patch.object(serve, "_byok_analysis_limiter", NoLimit()),
                patch.dict(serve.info, {"model": "test-model"}),
            ):
                stack.enter_context(p)
            yield

    def _prepare(self, **kwargs) -> dict[str, object]:
        with self._serving():
            req = serve.PrepareAsk(video=VIDEO, time=AT, engine=ENGINE, **kwargs)
            return payload(serve.prepare_frame_widget(req, None, ORIGIN))

    def _finalize(self, request_id: str, output: str) -> object:
        with self._serving():
            return serve.finalize_frame_widget(
                serve.FinalizeAsk(request_id=request_id, output=output), None, ORIGIN)


class PrepareTests(PrepareTestCase):
    def test_the_prompt_comes_from_the_server_and_no_key_is_involved(self):
        out = self._prepare()

        self.assertEqual(out["system"], serve.compose_system("general"))
        self.assertIn("teacher explains softmax", str(out["user"]))
        self.assertEqual(out["model"], "gpt-5")
        self.assertEqual(out["prompt_version"], serve.PROMPT_VERSION)
        endpoint = payload(out["endpoint"])
        self.assertEqual(endpoint["engine"], ENGINE)
        self.assertEqual(endpoint["base_url"], "https://api.openai.com/v1")
        self.assertNotIn("sk-", json.dumps(out))

    def test_an_engine_the_client_cannot_run_is_refused(self):
        with self._serving():
            out = serve.prepare_frame_widget(
                serve.PrepareAsk(video=VIDEO, time=AT, engine="openrouter"), None, ORIGIN)

        self.assertEqual(refusal(out).status_code, 400)

    def test_a_region_keys_the_same_as_the_server_side_path(self):
        out = self._prepare(x=0.1, y=0.2, w=0.3, h=0.4)

        held = serve._prepared[str(out["request_id"])]
        expected = serve._region_hash(VIDEO, str(held["key"]), 0.1, 0.2, 0.3, 0.4,
                                      "general", "gpt-5")
        self.assertEqual(held["hash"], expected)

    def test_the_whole_frame_keys_the_same_as_the_server_side_path(self):
        out = self._prepare()

        held = serve._prepared[str(out["request_id"])]
        expected = serve._prompt_hash(VIDEO, str(held["key"]),
                                      "teacher explains softmax", "general", "gpt-5")
        self.assertEqual(held["hash"], expected)


class FinalizeTests(PrepareTestCase):
    def test_an_answer_finalizes_into_a_saved_spec(self):
        prepared = self._prepare()

        out = payload(self._finalize(str(prepared["request_id"]), SPEC))

        self.assertEqual(out["widget"], "softmax")
        self.assertEqual(out["source"], "extension")
        self.assertTrue(out["saved"])
        with patch.object(widget_store, "DATA", self.root):
            self.assertEqual(len(widget_store.load(VIDEO)), 1)

    def test_the_next_prepare_is_served_from_the_cache_without_a_model_call(self):
        prepared = self._prepare()
        self._finalize(str(prepared["request_id"]), SPEC)

        again = self._prepare()

        self.assertTrue(again["cached"])
        self.assertEqual(payload(again["result"])["widget"], "softmax")
        self.assertNotIn("request_id", again)

    def test_a_request_is_single_use(self):
        prepared = self._prepare()
        self._finalize(str(prepared["request_id"]), SPEC)

        second = self._finalize(str(prepared["request_id"]), SPEC)

        self.assertEqual(refusal(second).status_code, 410)

    def test_an_expired_request_is_refused(self):
        prepared = self._prepare()
        with serve._prepared_lock:
            serve._prepared[str(prepared["request_id"])]["expires_at"] = 0.0

        self.assertEqual(refusal(self._finalize(str(prepared["request_id"]), SPEC)).status_code, 410)

    def test_an_unknown_request_is_refused(self):
        self.assertEqual(refusal(self._finalize("not-a-request", SPEC)).status_code, 410)

    def test_unreadable_output_does_not_become_a_widget(self):
        prepared = self._prepare()

        out = payload(self._finalize(str(prepared["request_id"]), "I could not read that."))

        self.assertIn("error", out)
        self.assertNotIn("widget", out)

    def test_a_conceptual_answer_survives_as_an_answer(self):
        prepared = self._prepare()
        answer = ('{"has_concept":false,"widget":"none","explanation":"That is a definition, '
                  'not a manipulable quantity."}')

        out = payload(self._finalize(str(prepared["request_id"]), answer))

        self.assertEqual(out["answer"], "That is a definition, not a manipulable quantity.")
        self.assertNotIn("widget", out)

    def test_an_oversized_answer_is_refused(self):
        prepared = self._prepare()

        out = self._finalize(str(prepared["request_id"]), "x" * (serve._OUTPUT_MAX_CHARS + 1))

        self.assertEqual(refusal(out).status_code, 413)
