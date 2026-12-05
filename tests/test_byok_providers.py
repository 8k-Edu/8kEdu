import json
import unittest
from typing import override
from unittest.mock import patch

import analyze
import serve


REQUIRED_PROVIDERS = {
    "openai", "gemini", "openrouter", "opencode", "anthropic", "groq", "xai",
    "deepseek", "mistral", "together", "fireworks", "cerebras", "perplexity",
    "ollama", "lmstudio",
}
PROVIDER_FIELDS = {
    "id", "label", "prefix", "base_url", "default_model", "models", "vision",
    "docs", "auth",
}
PUBLIC_FIELDS = {
    "id", "label", "prefix", "docs", "vision", "default_model", "models",
    "held", "needs_key",
}


def payload(result: object) -> dict[str, object]:
    assert isinstance(result, dict), result
    return {str(key): value for key, value in result.items()}


def payload_list(value: object) -> list[object]:
    assert isinstance(value, list), value
    return list[object](value)


def payload_dicts(value: object) -> list[dict[str, object]]:
    assert isinstance(value, list), value
    return [payload(item) for item in value]


class FakeBillingDB:
    @staticmethod
    def user_billing(handle):
        return {"handle": handle, "credits": 20, "has_own_key": False}


class RegistryTests(unittest.TestCase):
    def test_every_provider_is_complete(self):
        self.assertEqual(set(serve.BYOK_PROVIDERS), REQUIRED_PROVIDERS)
        for pid, provider in serve.BYOK_PROVIDERS.items():
            with self.subTest(provider=pid):
                self.assertTrue(PROVIDER_FIELDS <= set(provider))
                self.assertEqual(provider["id"], pid)
                self.assertIsInstance(provider["label"], str)
                self.assertTrue(provider["label"])
                self.assertIsInstance(provider["prefix"], str)
                self.assertTrue(provider["base_url"].startswith(("http://", "https://")))
                self.assertIsInstance(provider["vision"], bool)
                self.assertIn(provider["auth"], {"bearer", "x-api-key", "none"})
                self.assertTrue(provider["docs"].startswith("https://"))
                self.assertIsInstance(provider["default_model"], str)
                self.assertIn(provider["default_model"], provider["models"])

    def test_anthropic_uses_the_native_adapter(self):
        self.assertEqual(serve.BYOK_PROVIDERS["anthropic"]["api"], "anthropic")
        self.assertEqual(serve.BYOK_PROVIDERS["anthropic"]["auth"], "x-api-key")
        for pid, provider in serve.BYOK_PROVIDERS.items():
            if pid != "anthropic":
                self.assertNotIn("api", provider)

    def test_opencode_has_its_own_model_list_endpoint(self):
        self.assertEqual(serve.BYOK_PROVIDERS["opencode"]["models_url"],
                         "https://opencode.ai/inference/v1/models")


class ProviderKeyTests(unittest.TestCase):
    @override
    def setUp(self):
        serve._byok_keys.clear()
        serve._byok_models.clear()

    @override
    def tearDown(self):
        serve._byok_keys.clear()
        serve._byok_models.clear()

    def _set(self, provider: str, key: str, model: str = "") -> dict[str, object]:
        with patch.object(serve, "_db", FakeBillingDB()), \
                patch.object(serve, "_authenticated_handle", return_value="auth-guest"):
            return payload(serve.set_key(
                serve.ProviderKeyReq(provider=provider, key=key, model=model), "Bearer t"))

    def _list(self) -> dict[str, object]:
        with patch.object(serve, "_authenticated_handle", return_value="auth-guest"):
            return payload(serve.list_keys("Bearer t"))

    @staticmethod
    def _providers(listed: dict[str, object]) -> dict[str, dict[str, object]]:
        by_id: dict[str, dict[str, object]] = {}
        for provider in payload_dicts(listed["providers"]):
            pid = provider["id"]
            assert isinstance(pid, str)
            by_id[pid] = provider
        return by_id

    def test_keys_are_validated_only_where_a_prefix_is_defined(self):
        self.assertFalse(self._set("openai", "not-a-key")["ok"])
        self.assertFalse(self._set("openrouter", "sk-whatever")["ok"])
        self.assertFalse(self._set("anthropic", "sk-whatever")["ok"])

        for pid, key in (("gemini", "AIzaNotPrefixed"), ("opencode", "console-key"),
                         ("mistral", "any-key"), ("ollama", "")):
            with self.subTest(provider=pid):
                self.assertTrue(self._set(pid, key)["ok"])

    def test_api_keys_contract(self):
        self._set("openai", "sk-live-openai")
        listed = self._list()

        self.assertTrue(listed["ok"])
        self.assertEqual(listed["held"], ["openai"])
        by_id = self._providers(listed)
        self.assertEqual(set(by_id), REQUIRED_PROVIDERS)
        for pid, provider in by_id.items():
            with self.subTest(provider=pid):
                self.assertEqual(set(provider), PUBLIC_FIELDS)
                self.assertIsInstance(provider["models"], list)
                self.assertTrue(provider["models"])
                self.assertEqual(provider["needs_key"],
                                 serve.BYOK_PROVIDERS[pid]["auth"] != "none")
                self.assertEqual(provider["held"], pid == "openai")

    def test_local_providers_need_no_key(self):
        by_id = self._providers(self._list())

        for pid in ("ollama", "lmstudio"):
            self.assertFalse(by_id[pid]["needs_key"])
            self.assertFalse(by_id[pid]["held"])

    def test_a_key_is_never_returned(self):
        secret = "sk-live-never-return-me"
        self._set("openai", secret)
        with patch.object(serve, "_discover_models", return_value=[]):
            with patch.object(serve, "_authenticated_handle", return_value="auth-guest"):
                blob = json.dumps([self._list(), serve.engines("Bearer t")])

        self.assertNotIn(secret, blob)
        self.assertIn("openai", payload_list(self._list()["held"]))

    def test_clearing_a_key_forgets_it(self):
        self._set("openai", "sk-live-openai")
        self._set("openai", "")

        self.assertEqual(self._list()["held"], [])
        self.assertNotIn("auth-guest", serve._byok_keys)

    def test_an_unknown_provider_is_refused(self):
        result = self._set("hal9000", "sk-whatever")

        self.assertFalse(result["ok"])
        error = result["error"]
        assert isinstance(error, str)
        self.assertIn("unknown provider", error)
        self.assertEqual(serve._byok_keys, {})

    def test_anthropic_resolves_to_the_native_backend(self):
        self._set("anthropic", "sk-ant-test")
        with patch.object(serve, "_authenticated_handle", return_value="auth-guest"):
            use, metered, model = serve._resolve_engine("byok:anthropic", "", "Bearer t")

        self.assertIsInstance(use, analyze.AnthropicBackend)
        self.assertFalse(metered)
        self.assertEqual(model, "claude-sonnet-4-6")

    def test_held_engines_use_the_registry_default_model(self):
        self._set("opencode", "console-key")
        with patch.object(serve, "_provider_models", return_value=["m"]), \
                patch.object(serve, "_discover_models", return_value=[]):
            with patch.object(serve, "_authenticated_handle", return_value="auth-guest"):
                found = {e["id"]: e for e in serve.engines("Bearer t")["engines"]}

        self.assertEqual(found["byok:opencode"]["model"], "deepseek-v4.1-flash")
        self.assertEqual(found["byok:opencode"]["label"], "OpenCode Console · BYOK")
        self.assertFalse(found["byok:opencode"]["auth"])


class FakeResponse:
    def __init__(self, payload):
        self._body = json.dumps(payload).encode()

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


class AnthropicAdapterTests(unittest.TestCase):
    def _create(self, **overrides):
        captured = {}

        def fake_urlopen(request, timeout=None):
            captured["request"] = request
            captured["timeout"] = timeout
            return FakeResponse({"content": [{"type": "text", "text": '{"ok":true}'}]})

        kwargs = {"model": "claude-sonnet-4-6", "max_tokens": 123, "temperature": 0.1,
                  "messages": [{"role": "system", "content": "SYSTEM"},
                               {"role": "user", "content": "hello"}]}
        kwargs.update(overrides)
        client = analyze.AnthropicClient("https://api.anthropic.com/v1/", "sk-ant-test", 5.0)
        with patch.object(analyze.urllib.request, "urlopen", side_effect=fake_urlopen):
            result = client.chat.completions.create(**kwargs)
        return captured, result

    def _payload(self, captured):
        return json.loads(captured["request"].data)

    def _headers(self, captured):
        return {k.lower(): v for k, v in captured["request"].headers.items()}

    def test_translates_messages_headers_and_parameters(self):
        captured, result = self._create()

        request = captured["request"]
        self.assertEqual(request.full_url, "https://api.anthropic.com/v1/messages")
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(self._headers(captured)["x-api-key"], "sk-ant-test")
        self.assertEqual(self._headers(captured)["anthropic-version"], "2023-06-01")
        self.assertEqual(captured["timeout"], 5.0)

        payload = self._payload(captured)
        self.assertEqual(payload["model"], "claude-sonnet-4-6")
        self.assertEqual(payload["max_tokens"], 123)
        self.assertEqual(payload["temperature"], 0.1)
        self.assertEqual(payload["system"], "SYSTEM")
        self.assertEqual(payload["messages"], [{"role": "user", "content": [
            {"type": "text", "text": "hello"}]}])
        self.assertNotIn("response_format", payload)
        self.assertEqual(result.choices[0].message.content, '{"ok":true}')

    def test_translates_data_url_images(self):
        captured, _ = self._create(messages=[
            {"role": "system", "content": "SYSTEM"},
            {"role": "user", "content": [
                {"type": "image_url",
                 "image_url": {"url": "data:image/jpeg;base64,QUJD"}},
                {"type": "text", "text": "read this"},
            ]},
        ])

        blocks = self._payload(captured)["messages"][0]["content"]
        self.assertEqual(blocks[0], {"type": "image", "source": {
            "type": "base64", "media_type": "image/jpeg", "data": "QUJD"}})
        self.assertEqual(blocks[1], {"type": "text", "text": "read this"})

    def test_json_object_degrades_to_an_instruction(self):
        captured, _ = self._create(response_format={"type": "json_object"})

        payload = self._payload(captured)
        self.assertNotIn("response_format", payload)
        self.assertIn("only one JSON object", payload["system"])

    def test_json_schema_degrades_to_a_schema_instruction(self):
        captured, _ = self._create(response_format={
            "type": "json_schema",
            "json_schema": {"name": "concept", "schema": {"type": "object"}},
        })

        payload = self._payload(captured)
        self.assertNotIn("response_format", payload)
        self.assertIn("only one JSON object", payload["system"])
        self.assertIn('{"type":"object"}', payload["system"])


if __name__ == "__main__":
    unittest.main()
