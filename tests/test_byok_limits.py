import json
import unittest
from typing import override
from unittest.mock import patch

from fastapi.responses import JSONResponse

import serve


def payload(result: object) -> dict[str, object]:
    assert isinstance(result, dict), result
    return {str(key): value for key, value in result.items()}


def refusal(result: object) -> JSONResponse:
    assert isinstance(result, JSONResponse), result
    return result


class WindowLimiterTests(unittest.TestCase):
    def test_refuses_after_the_limit_with_a_retry_hint(self):
        limiter = serve._WindowLimiter(2, 60)

        self.assertIsNone(limiter.hit("a"))
        self.assertIsNone(limiter.hit("a"))
        wait = limiter.hit("a")

        assert isinstance(wait, int), wait
        self.assertGreater(wait, 0)

    def test_identities_get_separate_windows(self):
        limiter = serve._WindowLimiter(1, 60)

        self.assertIsNone(limiter.hit("a"))
        self.assertIsNone(limiter.hit("b"))
        self.assertIsNotNone(limiter.hit("a"))


class RefusalTests(unittest.TestCase):
    def test_the_refusal_is_a_429_with_retry_after(self):
        response = serve._too_many(7, "key changes")
        body = json.loads(bytes(response.body))

        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.headers["retry-after"], "7")
        self.assertFalse(body["ok"])
        self.assertEqual(body["retry_after"], 7)
        self.assertIn("key changes", body["error"])


class KeyEndpointLimitTests(unittest.TestCase):
    @override
    def setUp(self):
        serve._byok_keys.clear()
        serve._byok_models.clear()
        self._limiter = serve._byok_key_limiter
        serve._byok_key_limiter = serve._WindowLimiter(2, 60)

    @override
    def tearDown(self):
        serve._byok_key_limiter = self._limiter
        serve._byok_keys.clear()
        serve._byok_models.clear()

    def _set(self, key="sk-live-limit-test"):
        with patch.object(serve, "_authenticated_handle", return_value="auth-guest"):
            return serve.set_key(serve.ProviderKeyReq(provider="openai", key=key), "Bearer t")

    def test_the_next_write_is_refused_and_the_held_key_is_untouched(self):
        self.assertTrue(payload(self._set())["ok"])
        self.assertTrue(payload(self._set())["ok"])

        refused = refusal(self._set("sk-live-never-stored"))

        self.assertEqual(refused.status_code, 429)
        self.assertEqual(serve._keys_for("auth-guest"), {"openai": "sk-live-limit-test"})


class AnalysisLimitTests(unittest.TestCase):
    @override
    def setUp(self):
        serve._byok_keys.clear()
        serve._byok_models.clear()
        self._limiter = serve._byok_analysis_limiter
        serve._byok_analysis_limiter = serve._WindowLimiter(2, 60)

    @override
    def tearDown(self):
        serve._byok_analysis_limiter = self._limiter
        serve._byok_keys.clear()
        serve._byok_models.clear()

    def _widget(self, engine):
        backend = type("Backend", (), {
            "ask_text": staticmethod(lambda *_args, **_kwargs: "an answer")})()

        with patch.object(serve, "_collect_transcript"), \
                patch.object(serve, "_byo_handle", return_value="auth-guest"), \
                patch.object(serve, "_pick_engine", return_value=(backend, False, "m", "demo")), \
                patch.object(serve, "_ensure_transcript", return_value=False):
            return serve.make_widget(
                serve.Ask(video="dQw4w9WgXcQ", text="q", time=1.0, answer=True, engine=engine),
                "Bearer t", None)

    def test_key_backed_analysis_is_refused_after_the_limit(self):
        self.assertIn("error", payload(self._widget("byok:openai")))
        self.assertIn("error", payload(self._widget("byok:openai")))

        refused = refusal(self._widget("byok:openai"))

        self.assertEqual(refused.status_code, 429)
        self.assertGreater(json.loads(bytes(refused.body))["retry_after"], 0)

    def test_a_platform_engine_is_not_counted(self):
        for _ in range(3):
            self.assertNotIsInstance(self._widget("default"), JSONResponse)


class KeyHygieneTests(unittest.TestCase):
    @override
    def setUp(self):
        serve._byok_keys.clear()
        serve._byok_models.clear()

    @override
    def tearDown(self):
        serve._byok_keys.clear()
        serve._byok_models.clear()

    def test_a_key_never_appears_in_the_set_response_or_the_listing(self):
        secret = "sk-live-hygiene-check"

        with patch.object(serve, "_authenticated_handle", return_value="auth-guest"):
            saved = serve.set_key(
                serve.ProviderKeyReq(provider="openai", key=secret), "Bearer t")
            listed = serve.list_keys("Bearer t")

        self.assertNotIn(secret, json.dumps(saved))
        self.assertNotIn(secret, json.dumps(listed))
        self.assertEqual(listed["held"], ["openai"])

    def test_an_upstream_error_cannot_echo_the_key(self):
        secret = "AIzaThisKeyHasNoPatternToRelyOn"
        serve._byok_keys["auth-guest"] = {"gemini": secret}

        message = serve._redacted_error(Exception(f"400 invalid key {secret}"), "auth-guest")

        self.assertNotIn(secret, message)
        self.assertIn("[redacted]", message)

    def test_a_stored_event_does_not_carry_the_key(self):
        seen = []

        class Sink:
            @staticmethod
            def enqueue_widget_event(payload):
                seen.append(payload)

        secret = "sk-live-stored-event"
        serve._byok_keys["auth-guest"] = {"openai": secret}
        with patch.object(serve, "_db", Sink()):
            serve._fire_event({"error": serve._redacted_error(
                Exception(f"provider rejected {secret}"), "auth-guest")})

        self.assertNotIn(secret, seen[0]["error"])

    def test_clearing_removes_the_key_from_memory(self):
        with patch.object(serve, "_authenticated_handle", return_value="auth-guest"):
            serve.set_key(serve.ProviderKeyReq(provider="openai", key="sk-live-clear-me"),
                          "Bearer t")
            serve.set_key(serve.ProviderKeyReq(provider="openai", key=""), "Bearer t")

        self.assertNotIn("auth-guest", serve._byok_keys)


if __name__ == "__main__":
    unittest.main()
