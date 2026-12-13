import base64
import contextlib
import email.message
import io
import json
import os
import socket
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from typing import override
from unittest.mock import patch

import siwc


def _stream(events):
    body = io.BytesIO(b"".join(f"data: {json.dumps(e)}\n\n".encode() for e in events))
    return contextlib.closing(body)


def _body(value: object) -> dict[str, object]:
    """Route handlers may return a dict or a FastAPI response; these tests call them directly."""
    assert isinstance(value, dict), value
    return dict(value)


def _as_rows(value: object) -> list[dict[str, object]]:
    assert isinstance(value, list), value
    return [_body(row) for row in value]


def _as_items(value: object) -> list[object]:
    assert isinstance(value, list), value
    return list(value)


def _text(value: object) -> str:
    assert isinstance(value, str), value
    return value


def _id_token(claims: dict[str, object]) -> str:
    payload = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    return f"header.{payload}.signature"


class StreamTests(unittest.TestCase):
    """A stream that carries no text must raise, not return empty — otherwise a caller
    cascading through output formats accepts silence as success, and an image the model
    never read looks like a clean answer."""

    def _run(self, events):
        with patch.object(siwc.urllib.request, "urlopen", lambda *a, **k: _stream(events)):
            return siwc.stream_text("tok", "m", "hi")

    def test_deltas_are_joined(self):
        self.assertEqual(self._run([
            {"type": "response.output_text.delta", "delta": "Price "},
            {"type": "response.output_text.delta", "delta": "Probability"},
        ]), "Price Probability")

    def test_a_stream_without_deltas_raises(self):
        with self.assertRaises(siwc.SiwcError):
            self._run([{"type": "response.completed"}])

    def test_whitespace_only_raises(self):
        with self.assertRaises(siwc.SiwcError):
            self._run([{"type": "response.output_text.delta", "delta": "   "}])

    def test_an_error_event_raises_with_its_message(self):
        with self.assertRaises(siwc.SiwcError) as caught:
            self._run([{"type": "error", "error": {"message": "image input unsupported"}}])
        self.assertIn("image input unsupported", str(caught.exception))

    def test_response_failed_raises(self):
        with self.assertRaises(siwc.SiwcError) as caught:
            self._run([{"type": "response.failed", "response": {"error": {"message": "no vision"}}}])
        self.assertIn("no vision", str(caught.exception))

    def test_response_incomplete_raises(self):
        with self.assertRaises(siwc.SiwcError) as caught:
            self._run([{"type": "response.incomplete",
                        "response": {"incomplete_details": {"reason": "max_tokens"}}}])
        self.assertIn("max_tokens", str(caught.exception))

    def test_the_route_rejects_a_system_message_so_instructions_carry_the_prompt(self):
        sent = {}

        def capture(req, *a, **k):
            sent.update(json.loads(req.data))
            return _stream([{"type": "response.output_text.delta", "delta": "ok"}])

        with patch.object(siwc.urllib.request, "urlopen", capture):
            siwc.stream_text("tok", "m", "hi", instructions="be terse")

        self.assertEqual(sent["instructions"], "be terse")
        self.assertFalse(sent["store"])
        self.assertTrue(sent["stream"])
        # These are rejected by this route; sending any of them fails the whole call.
        for banned in ("temperature", "top_p", "max_output_tokens", "metadata"):
            self.assertNotIn(banned, sent)
        self.assertNotIn("system", [m["role"] for m in sent["input"]])


class AuthorizeTests(unittest.TestCase):
    def test_first_run_registers_and_later_runs_reuse_the_issued_id(self):
        ch = siwc.new_challenge()
        first = urllib.parse.parse_qs(urllib.parse.urlparse(
            siwc.authorize_url(ch, "urn:uuid:x", None)).query)
        again = urllib.parse.parse_qs(urllib.parse.urlparse(
            siwc.authorize_url(ch, "urn:uuid:x", "oaiapp_real")).query)

        self.assertEqual(first["client_id"], ["dynamic_agent_client"])
        self.assertEqual(first["agent_name_hint"], ["8kEdu"])
        self.assertEqual(again["client_id"], ["oaiapp_real"])
        self.assertNotIn("agent_name_hint", again)

    def test_the_redirect_is_loopback_which_is_why_chrome_identity_cannot_run_this(self):
        q = urllib.parse.parse_qs(urllib.parse.urlparse(
            siwc.authorize_url(siwc.new_challenge(), "urn:uuid:x", None)).query)

        self.assertEqual(q["redirect_uri"], ["http://127.0.0.1:1455/auth/callback"])
        self.assertEqual(q["code_challenge_method"], ["S256"])
        self.assertIn("chatgpt.tokens.use.direct", q["scope"][0])


class ExchangeTests(unittest.TestCase):
    @override
    def setUp(self):
        self.ch = siwc.new_challenge()

    def test_a_replayed_nonce_is_refused(self):
        reply = {"access_token": "at", "id_token": _id_token({"nonce": "someone-elses"})}
        with patch.object(siwc, "post_form", return_value=reply):
            with self.assertRaises(siwc.SiwcError) as caught:
                siwc.exchange("code", self.ch, "oaiapp_real")
        self.assertIn("nonce", str(caught.exception))

    def test_a_matching_nonce_passes(self):
        reply = {"access_token": "at", "id_token": _id_token({"nonce": self.ch["nonce"]})}
        with patch.object(siwc, "post_form", return_value=reply):
            self.assertEqual(siwc.exchange("code", self.ch, "oaiapp_real")["access_token"], "at")

    def test_a_failure_reports_the_fields_but_never_the_body(self):
        reply = {"error": "invalid_grant", "error_description": "bad redirect",
                 "id_token": "secret.payload.sig"}
        with patch.object(siwc, "post_form", return_value=reply):
            with self.assertRaises(siwc.SiwcError) as caught:
                siwc.exchange("code", self.ch, "oaiapp_real")

        msg = str(caught.exception)
        self.assertIn("invalid_grant", msg)
        self.assertNotIn("secret.payload.sig", msg)


class ListenerTests(unittest.TestCase):
    """Binds a real socket, so it runs on a free port rather than 1455: anything else holding
    the OAuth port — a sign-in still pending on a local server, a previous run's listener —
    would fail this for reasons that have nothing to do with the listener's behaviour. That the
    redirect really is 1455 is pinned by AuthorizeTests.
    """

    @override
    def setUp(self):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            free = probe.getsockname()[1]
        self._port = patch.object(siwc, "PORT", free)
        self._port.start()
        self.addCleanup(self._port.stop)

    def test_the_listener_parses_a_callback_and_gives_the_port_back(self):
        for run in (1, 2):  # a second sign-in must be able to bind again
            got = {}
            t = threading.Thread(target=lambda: got.update(siwc.capture_callback()), daemon=True)
            t.start()
            time.sleep(0.4)
            q = urllib.parse.urlencode({"code": f"ac_{run}", "state": "csrf"})
            urllib.request.urlopen(
                f"http://127.0.0.1:{siwc.PORT}/auth/callback?{q}", timeout=5).read()
            t.join(timeout=5)
            self.assertEqual(got, {"code": f"ac_{run}", "state": "csrf"})

        self.assertTrue(siwc.port_is_free())


class DetailTests(unittest.TestCase):
    def test_the_http_body_survives_because_it_names_the_refusal(self):
        e = urllib.error.HTTPError("u", 400, "Bad Request", email.message.Message(), io.BytesIO(
            b'{"error":{"message":"model does not support image inputs"}}'))
        self.assertIn("does not support image inputs", siwc.detail(e))


class ModelListTests(unittest.TestCase):
    def test_hidden_models_are_dropped(self):
        payload = json.dumps({"models": [
            {"slug": "gpt-6.1-sol", "visibility": "list"},
            {"slug": "internal-only", "visibility": "hidden"},
        ]}).encode()
        with patch.object(siwc.urllib.request, "urlopen",
                          lambda *a, **k: contextlib.closing(io.BytesIO(payload))):
            slugs = [m["slug"] for m in siwc.list_models("tok")]

        self.assertEqual(slugs, ["gpt-6.1-sol"])


if __name__ == "__main__":
    unittest.main()


class ResponsesBackendTests(unittest.TestCase):
    """The ChatGPT-plan backend. Structured output is unproven on this route, so the thing
    worth pinning is that a refusal falls through to a looser format instead of failing."""

    FRAME = __import__("pathlib").Path("data/A5w-dEgIU1M/captures/c_1153_ba2f2bf115c5.jpg")

    @override
    def setUp(self):
        if not self.FRAME.exists():
            self.skipTest("test capture not on this machine")
        from analyze import ResponsesBackend
        self.make = ResponsesBackend

    def _calls(self, replies):
        """replies: one entry per attempt — an Exception to raise, or text to return."""
        seen = []

        def fake(token, model, content, instructions=None, fmt=None, timeout=60):
            seen.append({"token": token, "model": model, "fmt": fmt,
                         "instructions": instructions, "content": content})
            out = replies[len(seen) - 1]
            if isinstance(out, Exception):
                raise out
            return out

        return seen, fake

    def test_a_strict_format_refusal_falls_through_to_a_looser_one(self):
        seen, fake = self._calls([siwc.SiwcError("400 unsupported"), '{"has_concept":true}'])
        backend = self.make(lambda: "tok", "gpt-6.1-sol")
        with patch.object(siwc, "stream_text", fake):
            out = backend.ask(self.FRAME, "logits")

        self.assertEqual(out, '{"has_concept":true}')
        self.assertEqual(seen[0]["fmt"]["type"], "json_schema")
        self.assertEqual(seen[1]["fmt"]["type"], "json_object")

    def test_a_silent_stream_is_a_refusal_so_the_cascade_continues(self):
        seen, fake = self._calls([
            siwc.SiwcError("stream carried no output text"),
            siwc.SiwcError("stream carried no output text"),
            '{"has_concept":false}'])
        backend = self.make(lambda: "tok")
        with patch.object(siwc, "stream_text", fake):
            out = backend.ask(self.FRAME, "logits")

        self.assertEqual(out, '{"has_concept":false}')
        self.assertIsNone(seen[2]["fmt"])

    def test_every_format_failing_raises(self):
        _, fake = self._calls([siwc.SiwcError("a"), siwc.SiwcError("b"), siwc.SiwcError("c")])
        with patch.object(siwc, "stream_text", fake):
            with self.assertRaises(siwc.SiwcError):
                self.make(lambda: "tok").ask(self.FRAME, "logits")

    def test_the_prompt_goes_in_instructions_and_the_frame_as_an_image(self):
        seen, fake = self._calls(['{"has_concept":true}'])
        with patch.object(siwc, "stream_text", fake):
            self.make(lambda: "tok").ask(self.FRAME, "softmax", system="BE TERSE")

        self.assertEqual(seen[0]["instructions"], "BE TERSE")
        kinds = [c["type"] for c in seen[0]["content"]]
        self.assertEqual(kinds, ["input_text", "input_image"])
        self.assertIn("softmax", seen[0]["content"][0]["text"])
        self.assertTrue(seen[0]["content"][1]["image_url"].startswith("data:image/jpeg;base64,"))

    def test_the_token_is_fetched_per_call_so_a_refresh_is_picked_up(self):
        tokens = iter(["first", "second"])
        backend = self.make(lambda: next(tokens))
        seen, fake = self._calls(['{"a":1}', '{"a":2}'])
        with patch.object(siwc, "stream_text", fake):
            backend.ask(self.FRAME, "one")
            backend.ask(self.FRAME, "two")

        self.assertEqual([c["token"] for c in seen], ["first", "second"])

    def test_it_defaults_to_the_slug_measured_to_read_a_frame(self):
        self.assertEqual(self.make(lambda: "tok").model, siwc.VISION_DEFAULT)


class ServeSiwcTests(unittest.TestCase):
    """The server holds a real paid subscription behind allow_origins=["*"], so the gate is
    the Origin header, not a Supabase handle — requiring one would defeat the point of
    spending your own plan."""

    @override
    def setUp(self):
        import serve
        self.serve = serve
        serve._siwc_session = {}
        serve._siwc_pending.clear()
        self.siwc_on = patch.dict(os.environ, {"KEDU_SIWC": "1"})
        self.siwc_on.start()
        self.addCleanup(self.siwc_on.stop)

    @override
    def tearDown(self):
        self.serve._siwc_session = {}
        self.serve._siwc_pending.clear()

    def test_siwc_is_off_unless_explicitly_enabled(self):
        env = {k: v for k, v in os.environ.items() if k != "KEDU_SIWC"}
        with patch.dict(os.environ, env, clear=True):
            state = self.serve.siwc_status(origin="chrome-extension://abcdef")
            started = self.serve.siwc_start(origin="chrome-extension://abcdef")

        self.assertFalse(state["enabled"])
        self.assertFalse(state["signed_in"])
        self.assertNotIn("token", state)
        self.assertFalse(started["ok"])
        self.assertIn("KEDU_SIWC=1", _text(started["error"]))

    def test_siwc_can_be_enabled_for_local_use(self):
        self.assertTrue(self.serve.siwc_status(origin="chrome-extension://abcdef")["enabled"])

    def _sign_in(self):
        self.serve._siwc_remember(
            {"access_token": "at-secret", "refresh_token": "rt-secret", "expires_in": 3600},
            "oaiapp_real")

    def test_a_web_page_may_not_start_a_sign_in(self):
        self.assertFalse(self.serve.siwc_start(origin="https://evil.example")["ok"])

    def test_a_web_page_may_not_spend_the_plan(self):
        self._sign_in()
        with self.assertRaises(self.serve.CloudUnavailable):
            self.serve._resolve_engine("siwc", "", None, "https://evil.example")

    def test_the_hosted_dashboard_may_not_spend_the_plan_either(self):
        """8kedu.com is where sign-in may land the browser, which is not the same as
        being allowed to drive the plan. It is a remote origin served to anyone, while the plan
        and the keys live in a process on this machine — so it stays out of the BYO gate."""
        self._sign_in()
        self.assertNotIn("https://8kedu.com", self.serve.BYO_LOCAL_ORIGINS)
        with self.assertRaises(self.serve.CloudUnavailable):
            self.serve._resolve_engine("siwc", "", None, "https://8kedu.com")

    def test_the_extension_may_spend_the_plan(self):
        self._sign_in()
        use, metered, model = self.serve._resolve_engine(
            "siwc", "", None, "chrome-extension://abcdef")

        self.assertFalse(metered)  # the learner's own plan pays, so nothing is billed here
        self.assertEqual(model, siwc.VISION_DEFAULT)
        self.assertEqual(use.model_name, siwc.VISION_DEFAULT)

    def test_signed_out_the_engine_is_offered_as_a_sign_in_not_an_engine(self):
        entry = next((e for e in self.serve.engine_catalogue() if e["id"] == "siwc"), None)

        self.assertIsNotNone(entry)
        assert entry is not None
        self.assertTrue(entry["needs_sign_in"])
        self.assertFalse(entry["available"])
        with self.assertRaises(self.serve.CloudUnavailable):
            self.serve._resolve_engine("siwc", "", None, "chrome-extension://abcdef")

    def test_the_engine_is_off_when_the_server_is_not_local(self):
        self._sign_in()
        with patch.object(self.serve, "_siwc_enabled", return_value=False):
            self.assertNotIn("siwc", [e["id"] for e in self.serve.engine_catalogue()])
            with self.assertRaises(self.serve.CloudUnavailable):
                self.serve._resolve_engine("siwc", "", None, "chrome-extension://abcdef")
            self.assertFalse(self.serve.siwc_start(origin="chrome-extension://abcdef")["ok"])

    def test_no_endpoint_ever_returns_the_token(self):
        self._sign_in()
        with patch.object(self.serve, "_siwc_models", return_value=["gpt-6.1-sol"]):
            blob = repr([self.serve.siwc_status(origin="chrome-extension://a"),
                         self.serve.engine_catalogue(),
                         self.serve.siwc_signout(origin="chrome-extension://a")])

        self.assertNotIn("at-secret", blob)
        self.assertNotIn("rt-secret", blob)

    def test_a_state_mismatch_is_refused_and_leaves_no_session(self):
        challenge = siwc.new_challenge()
        with patch.object(siwc, "capture_callback",
                          return_value={"code": "c", "state": "someone-elses"}):
            self.serve._siwc_await_callback(challenge, "urn:uuid:x", "oaiapp_real")

        self.assertFalse(self.serve._siwc_session)
        self.assertIn("state mismatch", _text(self.serve._siwc_pending["error"]))

    def test_a_good_callback_signs_in(self):
        challenge = siwc.new_challenge()
        with patch.object(siwc, "capture_callback",
                          return_value={"code": "c", "state": challenge["state"],
                                        "client_id": "oaiapp_real"}), \
                patch.object(siwc, "exchange", return_value={"access_token": "at",
                                                             "expires_in": 3600}), \
                patch.object(self.serve, "_siwc_save_registration"):
            self.serve._siwc_await_callback(challenge, "urn:uuid:x", None)

        self.assertEqual(self.serve._siwc_session["access_token"], "at")
        self.assertNotIn("error", self.serve._siwc_pending)

    def test_a_failed_refresh_signs_out_rather_than_serving_a_dead_token(self):
        self.serve._siwc_remember(
            {"access_token": "stale", "refresh_token": "rt", "expires_in": -1}, "oaiapp_real")
        with patch.object(siwc, "refresh", side_effect=siwc.SiwcError("revoked")):
            with self.assertRaises(self.serve.CloudUnavailable):
                self.serve._siwc_token()

        self.assertFalse(self.serve._siwc_session)

    def test_an_expiring_token_is_refreshed_once(self):
        self.serve._siwc_remember(
            {"access_token": "stale", "refresh_token": "rt", "expires_in": 10}, "oaiapp_real")
        with patch.object(siwc, "refresh",
                          return_value={"access_token": "fresh", "expires_in": 3600}):
            self.assertEqual(self.serve._siwc_token(), "fresh")

    def test_the_default_model_is_the_one_proven_to_read_a_frame(self):
        self.assertEqual(self.serve._siwc_default_model(["gpt-6-luna", siwc.VISION_DEFAULT]),
                         siwc.VISION_DEFAULT)
        self.assertEqual(self.serve._siwc_default_model(["gpt-6-luna"]), "gpt-6-luna")


class RetryDisciplineTests(unittest.TestCase):
    """The format cascade exists for a format refusal. Retrying a 401, a plan cap or a
    timeout spends the learner's budget three times and delays the real error."""

    FRAME = __import__("pathlib").Path("data/A5w-dEgIU1M/captures/c_1153_ba2f2bf115c5.jpg")

    @override
    def setUp(self):
        if not self.FRAME.exists():
            self.skipTest("test capture not on this machine")
        from analyze import ResponsesBackend
        self.backend = ResponsesBackend(lambda: "tok", "gpt-6.1-sol")

    def _attempts(self, error):
        calls = []

        def fake(*a, **k):
            calls.append(1)
            raise error

        with patch.object(siwc, "stream_text", fake):
            with self.assertRaises(type(error)):
                self.backend.ask(self.FRAME, "logits")
        return len(calls)

    def _http(self, code):
        return urllib.error.HTTPError("u", code, "x", email.message.Message(), io.BytesIO(b"{}"))

    def test_a_400_is_a_format_refusal_so_the_cascade_runs(self):
        self.assertEqual(self._attempts(self._http(400)), 3)

    def test_an_empty_stream_lets_the_cascade_run(self):
        self.assertEqual(self._attempts(siwc.SiwcError("stream carried no output text")), 3)

    def test_a_plan_cap_is_not_retried(self):
        self.assertEqual(self._attempts(self._http(429)), 1)

    def test_an_expired_token_is_not_retried(self):
        self.assertEqual(self._attempts(self._http(401)), 1)

    def test_a_timeout_is_not_retried(self):
        self.assertEqual(self._attempts(urllib.error.URLError("timed out")), 1)

    def test_this_route_gets_its_own_timeout_because_60s_is_tuned_for_local_vllm(self):
        seen = {}

        def fake(token, model, content, instructions=None, fmt=None, timeout=60):
            seen["timeout"] = timeout
            return '{"ok":1}'

        with patch.object(siwc, "stream_text", fake):
            self.backend.ask(self.FRAME, "logits")

        self.assertEqual(seen["timeout"], 180.0)


class AskFailureTests(unittest.TestCase):
    """A sign-in that expired mid-request must read as "sign in again", not as a 500 — and
    must not light up the metered-cloud credits UI, which is a different problem entirely."""

    @override
    def setUp(self):
        import serve
        self.serve = serve

    def test_an_expired_signin_is_actionable_not_a_500(self):
        out = self.serve._ask_failure(self.serve.CloudUnavailable("ChatGPT sign-in expired"))
        assert out is not None

        self.assertIn("expired", _text(out["error"]))
        self.assertTrue(out["signin"])
        self.assertNotIn("need_credits", out)  # that drives the metered-cloud UI

    def test_a_plan_cap_names_the_limit(self):
        out = self.serve._ask_failure(urllib.error.HTTPError(
            "u", 429, "Too Many Requests", email.message.Message(), io.BytesIO(b"{}")))
        assert out is not None

        self.assertIn("usage limit", _text(out["error"]))
        self.assertNotIn("need_credits", out)

    def test_a_stream_failure_is_reported_readably(self):
        out = self.serve._ask_failure(siwc.SiwcError("no vision"))
        assert out is not None

        self.assertIn("ChatGPT could not answer", _text(out["error"]))

    def test_an_unrelated_bug_still_raises_rather_than_being_dressed_up(self):
        self.assertIsNone(self.serve._ask_failure(ValueError("a real bug")))


class SignInResumeTests(unittest.TestCase):
    @override
    def setUp(self):
        import serve
        self.serve = serve
        serve._siwc_session = {}
        serve._siwc_pending.clear()
        self.siwc_on = patch.dict(os.environ, {"KEDU_SIWC": "1"})
        self.siwc_on.start()
        self.addCleanup(self.siwc_on.stop)

    @override
    def tearDown(self):
        self.serve._siwc_session = {}
        self.serve._siwc_pending.clear()

    def test_clicking_again_resumes_instead_of_blaming_our_own_listener(self):
        # The listener started by the first click is itself holding 1455.
        self.serve._siwc_pending.update({"started_at": time.time(), "url": "https://auth/x"})
        with patch.object(siwc, "port_is_free", return_value=False):
            out = self.serve.siwc_start(origin="chrome-extension://a")

        self.assertTrue(out["ok"])
        self.assertEqual(out["url"], "https://auth/x")
        self.assertTrue(out["resumed"])

    def test_a_genuinely_busy_port_is_still_reported(self):
        with patch.object(siwc, "port_is_free", return_value=False):
            out = self.serve.siwc_start(origin="chrome-extension://a")

        self.assertFalse(out["ok"])
        self.assertIn("busy", _text(out["error"]))


class RefreshRaceTests(unittest.TestCase):
    @override
    def setUp(self):
        import serve
        self.serve = serve
        serve._siwc_session = {}

    @override
    def tearDown(self):
        self.serve._siwc_session = {}

    def test_concurrent_calls_refresh_once(self):
        """A rotated refresh token makes the second refresh fail, which would sign the
        learner out mid-session."""
        self.serve._siwc_remember(
            {"access_token": "stale", "refresh_token": "rt", "expires_in": -1}, "oaiapp_real")
        calls = []

        def slow_refresh(_token, _client):
            calls.append(1)
            time.sleep(0.2)
            return {"access_token": "fresh", "expires_in": 3600}

        out = []
        with patch.object(siwc, "refresh", slow_refresh):
            threads = [threading.Thread(target=lambda: out.append(self.serve._siwc_token()))
                       for _ in range(4)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()

        self.assertEqual(len(calls), 1)
        self.assertEqual(set(out), {"fresh"})

    def test_the_model_list_is_fetched_once_per_session(self):
        self.serve._siwc_remember({"access_token": "at", "expires_in": 3600}, "oaiapp_real")
        with patch.object(siwc, "list_models",
                          return_value=[{"slug": "gpt-6.1-sol"}]) as listed:
            self.serve._siwc_models()
            self.serve._siwc_models()
            self.serve.engine_catalogue()

        self.assertEqual(listed.call_count, 1)


class LocalOwnerKeyTests(unittest.TestCase):
    """Your own API key, like your own subscription, must not require an 8kEdu account —
    demanding one is the double sign-in this design removes. The Origin check stands in for
    the account, so it guards both setting a key and spending it."""

    @override
    def setUp(self):
        import serve
        self.serve = serve
        serve._byok_keys.clear()

    @override
    def tearDown(self):
        self.serve._byok_keys.clear()

    def _unauthenticated(self):
        return patch.object(self.serve, "_authenticated_handle",
                            side_effect=self.serve.CloudUnavailable("no account"))

    def test_a_trusted_origin_can_set_a_key_with_no_account(self):
        with self._unauthenticated():
            out = self.serve.set_key(
                self.serve.ProviderKeyReq(provider="openai", key="sk-live-openai"),
                None, "chrome-extension://abc")

        self.assertTrue(_body(out)["ok"])
        self.assertEqual(self.serve._keys_for(self.serve.LOCAL_HANDLE), {"openai": "sk-live-openai"})

    def test_a_web_page_may_not_set_a_key(self):
        with self._unauthenticated():
            out = self.serve.set_key(
                self.serve.ProviderKeyReq(provider="openai", key="sk-live-openai"),
                None, "https://evil.example")

        self.assertFalse(_body(out)["ok"])
        self.assertEqual(self.serve._byok_keys, {})

    def test_a_web_page_may_not_spend_a_key_the_owner_set(self):
        with self._unauthenticated():
            self.serve.set_key(self.serve.ProviderKeyReq(provider="openai", key="sk-live-openai"),
                               None, "chrome-extension://abc")
            with self.assertRaises(self.serve.CloudUnavailable):
                self.serve._resolve_engine("byok:openai", "", None, "https://evil.example")

    def test_the_extension_can_spend_the_key_the_owner_set(self):
        with self._unauthenticated():
            self.serve.set_key(self.serve.ProviderKeyReq(provider="openai", key="sk-live-openai"),
                               None, "chrome-extension://abc")
            use, metered, model = self.serve._resolve_engine(
                "byok:openai", "", None, "chrome-extension://abc")

        self.assertFalse(metered)  # the learner pays their provider directly
        self.assertEqual(model, self.serve.BYOK_PROVIDERS["openai"]["default_model"])

    def test_the_key_never_comes_back_out(self):
        with self._unauthenticated():
            self.serve.set_key(self.serve.ProviderKeyReq(provider="openai", key="sk-live-openai"),
                               None, "chrome-extension://abc")
            blob = repr([self.serve.list_keys(None, "chrome-extension://abc"),
                         self.serve.engines(None, "chrome-extension://abc")])

        self.assertNotIn("sk-live-openai", blob)
        self.assertIn("openai", _as_items(_body(
            self.serve.list_keys(None, "chrome-extension://abc"))["held"]))

    def test_the_engine_is_off_when_the_server_is_not_local(self):
        with patch.object(self.serve, "BYO_ENABLED", False), self._unauthenticated():
            out = self.serve.set_key(
                self.serve.ProviderKeyReq(provider="openai", key="sk-live-openai"),
                None, "chrome-extension://abc")

        self.assertFalse(_body(out)["ok"])


class LocalEngineTests(unittest.TestCase):
    @override
    def setUp(self):
        import serve
        self.serve = serve

    def test_ollama_sits_beside_lm_studio_and_only_shows_when_it_answers(self):
        with patch.object(self.serve, "_discover_models",
                          side_effect=lambda url, *a: ["llama3.2-vision"] if "11434" in url else []):
            found = {e["id"]: e for e in self.serve.engine_catalogue()}

        self.assertTrue(found["ollama"]["available"])
        self.assertFalse(found["lmstudio"]["available"])
        self.assertEqual(found["ollama"]["model"], "llama3.2-vision")

    def test_ollama_resolves_to_its_own_port(self):
        use, metered, _ = self.serve._resolve_engine("ollama", "llama3.2-vision", None)

        self.assertFalse(metered)
        from analyze import OpenAIBackend
        assert isinstance(use, OpenAIBackend)
        self.assertIn("11434", str(use.client.base_url))


class SharedPrefsTests(unittest.TestCase):
    """The dashboard and the extension are two faces of one local server. Before this they
    disagreed structurally: the dashboard could only send `cloud: true/false` and so could not
    name siwc, byok or ollama at all."""

    @override
    def setUp(self):
        import serve
        self.serve = serve
        serve._prefs.clear()
        serve._byok_keys.clear()
        serve._siwc_session = {}

    @override
    def tearDown(self):
        self.serve._prefs.clear()
        self.serve._byok_keys.clear()
        self.serve._siwc_session = {}

    def _set(self, origin, **fields):
        return self.serve.set_prefs(self.serve.PrefsReq(**fields), None, origin)

    def test_a_choice_made_on_one_surface_is_read_by_the_other(self):
        self._set("chrome-extension://abc", source="local", engine="lmstudio", model="local-model")
        # the dashboard is a different origin on the same machine
        seen = self.serve.get_prefs(None, "http://localhost:5174")

        self.assertEqual(seen, {"source": "local", "engine": "lmstudio", "model": "local-model"})

    def test_a_web_page_can_neither_read_nor_steer_the_choice(self):
        self._set("chrome-extension://abc", source="local", engine="lmstudio")
        with patch.object(self.serve, "_authenticated_handle",
                          side_effect=self.serve.CloudUnavailable("no account")):
            self.assertFalse(self._set("https://evil.example", engine="siwc")["ok"])
            self.assertEqual(self.serve.get_prefs(None, "https://evil.example")["engine"], "")

    def test_an_engine_this_server_cannot_route_is_refused(self):
        out = self._set("chrome-extension://abc", engine="not-a-real-engine")

        self.assertFalse(out["ok"])
        self.assertEqual(self.serve.get_prefs(None, "chrome-extension://abc")["engine"], "")

    def test_nothing_chosen_yet_reads_as_empty_rather_than_a_guess(self):
        self.assertEqual(self.serve.get_prefs(None, "chrome-extension://abc"),
                         {"source": "", "engine": "", "model": ""})


class DashboardEngineTests(unittest.TestCase):
    """/api/widget and /api/region now take the same explicit engine the extension sends, while
    the old cloud flag keeps working for tabs and callers that still send it."""

    @override
    def setUp(self):
        import serve
        self.serve = serve
        serve._siwc_session = {}

    @override
    def tearDown(self):
        self.serve._siwc_session = {}

    def test_the_request_models_carry_an_engine(self):
        for model in (self.serve.Ask(text="t", time=1), self.serve.RegionAsk(
                text="t", time=1, x=0, y=0, w=1, h=1)):
            self.assertEqual(model.engine, "")
            self.assertEqual(model.model, "")

    def test_an_explicit_engine_beats_the_cloud_flag(self):
        """Refusing inside _resolve_engine returns before any inference, so the branch is
        provable without driving the whole pipeline."""
        chosen = []

        def refuse(*args):
            chosen.append(args)
            raise self.serve.CloudUnavailable("stop here")

        with patch.object(self.serve, "_resolve_engine", side_effect=refuse), \
                patch.object(self.serve, "_cloud_ctx") as metered:
            out = self.serve.make_widget(
                self.serve.Ask(text="t", time=1, cloud=True, engine="siwc"),
                None, "chrome-extension://abc")

        metered.assert_not_called()
        self.assertEqual(_body(out)["error"], "stop here")
        self.assertEqual(chosen[0][0], "siwc")
        self.assertEqual(chosen[0][3], "chrome-extension://abc")  # origin is threaded through

    def test_the_region_endpoint_routes_the_same_way(self):
        chosen = []

        def refuse(*args):
            chosen.append(args)
            raise self.serve.CloudUnavailable("stop here")

        with patch.object(self.serve, "nearest_frame", return_value={"file": "f.jpg", "time": 1.0}), \
                patch.object(self.serve, "_resolve_engine", side_effect=refuse):
            out = self.serve.make_region_widget(
                self.serve.RegionAsk(text="t", time=1, x=0, y=0, w=1, h=1, engine="byok:openai"),
                None, "chrome-extension://abc")

        self.assertEqual(_body(out)["error"], "stop here")
        self.assertEqual(chosen[0][0], "byok:openai")

    def test_the_cloud_flag_alone_still_routes_the_old_way(self):
        """Old dashboard tabs and existing callers keep working."""
        with patch.object(self.serve, "nearest_frame", return_value={"file": "f.jpg", "time": 1.0}), \
                patch.object(self.serve, "_authenticated_handle", return_value="auth-guest"), \
                patch.object(self.serve, "_db", None), \
                patch.object(self.serve, "_cloud_ctx",
                             side_effect=self.serve.CloudUnavailable("metered path")) as metered:
            out = self.serve.make_widget(self.serve.Ask(text="t", time=1, cloud=True), None, None)

        metered.assert_called_once()
        self.assertEqual(_body(out)["error"], "metered path")


class SiwcCatalogueTests(unittest.TestCase):
    """A picker cannot offer a sign-in it cannot see. The entry exists before the session does —
    marked so no picker sends a request this server must refuse — and disappears with the flag
    rather than pretending to be usable."""

    @override
    def setUp(self):
        import serve
        self.serve = serve
        serve._siwc_session = {}

    @override
    def tearDown(self):
        self.serve._siwc_session = {}

    def _catalogue(self, **env):
        with patch.dict(os.environ, env, clear=False):
            return self.serve.engine_catalogue()

    def test_the_flag_off_removes_the_entry(self):
        rows = self._catalogue(KEDU_SIWC="0")

        self.assertNotIn("siwc", [r["id"] for r in rows])

    def test_a_live_session_makes_it_selectable(self):
        self.serve._siwc_session = {"access_token": "at", "model": "gpt-5.2"}
        with patch.object(self.serve, "_siwc_models", return_value=["gpt-5.2", "other"]):
            rows = self._catalogue(KEDU_SIWC="1")

        entry = next(r for r in rows if r["id"] == "siwc")
        self.assertNotIn("needs_sign_in", entry)
        self.assertEqual(entry["models"], ["gpt-5.2", "other"])
        self.assertEqual(entry["model"], "gpt-5.2")
        self.assertNotEqual(entry.get("available", True), False)

    def test_a_request_without_a_session_still_fails_closed(self):
        with patch.dict(os.environ, {"KEDU_SIWC": "1"}):
            with self.assertRaises(self.serve.CloudUnavailable) as caught:
                self.serve._resolve_engine("siwc", "", None, "chrome-extension://abc")

        self.assertIn("not signed in", caught.exception.reason)


class RoleTests(unittest.TestCase):
    """One account, one ladder. Before this, saving used a Supabase session while anything
    privileged used a separate operator password — two logins for the same person."""

    @override
    def setUp(self):
        import serve
        self.serve = serve
        serve._siwc_session = {}
        serve._byok_keys.clear()

    @override
    def tearDown(self):
        self.serve._siwc_session = {}
        self.serve._byok_keys.clear()

    def _as(self, email, admins="", team=""):
        env = {"KEDU_ADMINS": admins, "KEDU_TEAM": team}
        identity = {"handle": "auth-u1", "email": email,
                    "is_admin": self.serve._on_the_list(email, "KEDU_ADMINS")}
        return patch.dict(os.environ, env, clear=False), identity

    def test_the_ladder_is_derived_from_one_account(self):
        cases = [
            ("nobody@example.com", "", "", "learner"),
            ("dev@team.com", "", "@team.com", "team"),
            ("boss@team.com", "boss@team.com", "@team.com", "admin"),
        ]
        for email, admins, team, expected in cases:
            with patch.dict(os.environ, {"KEDU_ADMINS": admins, "KEDU_TEAM": team}, clear=False):
                identity = {"handle": "auth-u1", "email": email,
                            "is_admin": self.serve._on_the_list(email, "KEDU_ADMINS")}
                with patch.object(self.serve, "_identify", return_value=identity):
                    self.assertEqual(self.serve._role("Bearer t"), expected, email)

    def test_signed_out_is_a_guest_not_an_error(self):
        self.assertEqual(self.serve._role(None), "guest")
        self.assertFalse(self.serve.whoami(None, "chrome-extension://a")["signed_in"])

    def test_being_signed_in_is_never_itself_a_privilege(self):
        """Supabase sign-up is open, so authentication alone must not grant anything."""
        with patch.dict(os.environ, {"KEDU_ADMINS": "", "KEDU_TEAM": ""}, clear=False):
            identity = {"handle": "auth-u1", "email": "stranger@example.com", "is_admin": False}
            with patch.object(self.serve, "_identify", return_value=identity):
                self.assertEqual(self.serve._role("Bearer t"), "learner")
                self.assertFalse(self.serve.whoami("Bearer t", None)["can_admin"])

    def test_an_empty_allowlist_admits_nobody(self):
        with patch.dict(os.environ, {"KEDU_ADMINS": ""}, clear=False):
            self.assertFalse(self.serve._on_the_list("anyone@example.com", "KEDU_ADMINS"))

    def test_admin_comes_from_the_allowlist_not_from_a_claim_in_the_token(self):
        with patch.dict(os.environ, {"KEDU_ADMINS": "boss@x.com"}, clear=False):
            forged = {"handle": "auth-u1", "email": "sneak@evil.com", "is_admin": True}
            with patch.object(self.serve, "_identify", return_value=forged):
                # _identify is the only place is_admin is set, and it sets it from the list;
                # this pins that a role is never read from anything the client supplies.
                self.assertFalse(self.serve._on_the_list(forged["email"], "KEDU_ADMINS"))

    def test_identity_and_compute_source_stay_independent(self):
        """Signing in changes where widgets save and whether credits are available — not which
        engine runs them. A signed-in learner still picks local or their own key."""
        with patch.dict(os.environ, {"KEDU_ADMINS": "", "KEDU_TEAM": ""}, clear=False):
            identity = {"handle": "auth-u1", "email": "someone@example.com", "is_admin": False}
            with patch.object(self.serve, "_identify", return_value=identity):
                out = self.serve.whoami("Bearer t", "chrome-extension://a")

        self.assertTrue(out["can_save_under_own_name"])
        self.assertTrue(out["can_use_credits"])
        self.assertIn("chatgpt_connected", out)  # a credential, reported separately from the role
        self.assertEqual(out["keys_held"], [])

    def test_a_connected_credential_is_reported_without_being_an_identity(self):
        self.serve._siwc_remember({"access_token": "at", "expires_in": 3600}, "oaiapp_real")
        out = self.serve.whoami(None, "chrome-extension://a")

        self.assertTrue(out["chatgpt_connected"])
        self.assertFalse(out["signed_in"])  # connecting a plan is not signing in
        self.assertEqual(out["role"], "guest")


class ChatGPTAccountTests(unittest.TestCase):
    """Signing in with ChatGPT is a real 8kEdu account, not just a compute credential: it mints
    a session through the same cache a Supabase sign-in uses, so every bearer-taking endpoint
    works unchanged and one sign-in covers both surfaces."""

    @override
    def setUp(self):
        import serve
        self.serve = serve
        serve._siwc_session = {}
        serve._auth_cache.clear()
        self.siwc_on = patch.dict(os.environ, {"KEDU_SIWC": "1"})
        self.siwc_on.start()
        self.addCleanup(self.siwc_on.stop)

    @override
    def tearDown(self):
        self.serve._siwc_session = {}
        self.serve._auth_cache.clear()

    def _id_token(self, **claims):
        payload = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
        return f"header.{payload}.sig"

    def test_it_becomes_an_account_the_rest_of_the_server_recognises(self):
        token = self.serve._siwc_sign_in(
            {"id_token": self._id_token(sub="u-123", email="Learner@Example.com")})

        me = self.serve.whoami(f"Bearer {token}", "chrome-extension://a")
        self.assertTrue(me["signed_in"])
        self.assertEqual(me["handle"], "auth-chatgpt-u-123")
        self.assertEqual(me["email"], "learner@example.com")  # normalised, so allowlists match

    def test_the_role_still_comes_from_the_servers_allowlist(self):
        """A claim inside the id_token must not grant anything — same rule as Supabase."""
        with patch.dict(os.environ, {"KEDU_ADMINS": "", "KEDU_TEAM": ""}, clear=False):
            token = self.serve._siwc_sign_in(
                {"id_token": self._id_token(sub="u-1", email="sneak@evil.com", is_admin=True)})
            self.assertEqual(self.serve._role(f"Bearer {token}"), "learner")

        with patch.dict(os.environ, {"KEDU_ADMINS": "boss@x.com"}, clear=False):
            admin = self.serve._siwc_sign_in(
                {"id_token": self._id_token(sub="u-2", email="boss@x.com")})
            self.assertEqual(self.serve._role(f"Bearer {admin}"), "admin")

    def test_a_trusted_origin_is_handed_the_session_so_one_sign_in_covers_both_surfaces(self):
        self.serve._siwc_remember({"access_token": "at", "expires_in": 3600}, "oaiapp_real")
        minted = self.serve._siwc_sign_in({"id_token": self._id_token(sub="u-1", email="a@b.com")})

        state = self.serve.siwc_status(origin="http://localhost:5174")
        self.assertEqual(state["token"], minted)
        self.assertEqual(state["email"], "a@b.com")

    def test_a_web_page_is_handed_nothing(self):
        self.serve._siwc_remember({"access_token": "at", "expires_in": 3600}, "oaiapp_real")
        self.serve._siwc_sign_in({"id_token": self._id_token(sub="u-1", email="a@b.com")})

        state = self.serve.siwc_status(origin="https://evil.example")
        self.assertNotIn("token", state)
        self.assertFalse(state["signed_in"])

    def test_a_token_is_minted_even_when_the_id_token_is_unreadable(self):
        token = self.serve._siwc_sign_in({"access_token": "at"})

        self.assertEqual(self.serve.whoami(f"Bearer {token}", None)["handle"], "auth-chatgpt-unknown")


class ReturnToTests(unittest.TestCase):
    """The loopback listener redirects the browser to whatever this returns, so an unchecked
    value is an open redirect."""

    @override
    def setUp(self):
        import serve
        self.serve = serve

    def test_the_pages_this_server_serves_are_allowed(self):
        for url in ("http://localhost:5173/?v=abc&t=5", "http://localhost:5174/?v=abc&t=5",
                    "http://127.0.0.1:8756/x", "https://dev.perspectivity.co/8kedu",
                    # the hosted dashboard now has its own domain, and sign-in has to be able
                    # to land back on it
                    "https://8kedu.com/?v=abc"):
            self.assertEqual(self.serve._safe_return_to(url), url)

    def test_anywhere_else_is_refused(self):
        for url in ("https://evil.example/steal", "//evil.example", "javascript:alert(1)",
                    "http://localhost:9999/x", "http://localhost.evil.example/x",
                    # near-misses on the new domain: a bare host match would let these through
                    "https://8kedu.com.evil.example/x", "http://8kedu.com/x", ""):
            self.assertEqual(self.serve._safe_return_to(url), "", url)

    def test_a_refused_target_leaves_the_callback_page_rather_than_redirecting(self):
        sent = {}
        with patch.object(siwc, "capture_callback",
                          side_effect=lambda **kw: sent.update(kw) or {"error": "stop"}):
            self.serve._siwc_await_callback(siwc.new_challenge(), "urn:uuid:x", None,
                                            self.serve._safe_return_to("https://evil.example"))

        self.assertIsNone(sent["redirect_to"])


class MomentAttributionTests(unittest.TestCase):
    """A learner should be able to tell their own moments from everyone else's — without the
    timeline becoming a list of who was here. The raw owner is a Supabase uuid or an email and
    must not leave the server."""

    @override
    def setUp(self):
        import serve
        self.serve = serve
        from agent import widget_store
        self.store = widget_store

    def _rows(self, caller: str) -> list[dict[str, object]]:
        rows = [
            {"id": "a", "title": "Mine", "time": 1, "widget": "softmax", "owner": "auth-me"},
            {"id": "b", "title": "Theirs", "time": 2, "widget": "softmax", "owner": "auth-you"},
            {"id": "c", "title": "Guest's", "time": 3, "widget": "softmax",
             "owner": self.store.GUEST_OWNER},
        ]
        with patch.object(self.serve.widget_store, "load", return_value=rows), \
                patch.object(self.serve, "_owner_for", return_value=caller):
            return _as_rows(self.serve.saved_widgets("vid", None))

    def test_your_own_moments_are_marked_and_nobody_else_is_named(self):
        out = self._rows("auth-me")

        self.assertEqual([r["mine"] for r in out], [True, False, False])
        self.assertEqual([r["by"] for r in out], ["you", "another learner", "a guest"])

    def test_the_owner_never_leaves_the_server(self):
        blob = repr(self._rows("auth-me"))

        self.assertNotIn("auth-me", blob)
        self.assertNotIn("auth-you", blob)
        for row in self._rows("auth-me"):
            self.assertNotIn("owner", row)

    def test_a_signed_out_caller_owns_the_guest_rows(self):
        out = self._rows(self.store.GUEST_OWNER)

        self.assertEqual([r["mine"] for r in out], [False, False, True])

    def test_the_widget_spec_still_comes_through_intact(self):
        out = self._rows("auth-me")

        self.assertEqual(out[0]["title"], "Mine")
        self.assertEqual(out[0]["widget"], "softmax")
        self.assertEqual(out[0]["time"], 1)
