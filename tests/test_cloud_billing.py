import unittest
from pathlib import Path
from typing import cast, override
from unittest.mock import patch

import serve
from agent import free_models


def _payload(result: object) -> dict[str, object]:
    assert isinstance(result, dict)
    return {str(key): value for key, value in result.items()}


class FakeBillingDB:
    @staticmethod
    def user_billing(handle):
        return {"handle": handle, "credits": 5, "has_own_key": False}


class CloudKeyTests(unittest.TestCase):
    @override
    def setUp(self):
        serve._byok_keys.clear()

    @override
    def tearDown(self):
        serve._byok_keys.clear()

    def test_rejects_non_openrouter_key(self):
        with patch.object(serve, "_db", FakeBillingDB()), \
                patch.object(serve, "_authenticated_handle", return_value="auth-guest"):
            result = serve.set_openrouter_key(serve.KeyReq(key="not-a-key"), "Bearer test")

        result = _payload(result)
        self.assertFalse(result["ok"])
        self.assertNotIn("auth-guest", serve._byok_keys)

    def test_key_is_held_but_never_returned(self):
        key = "sk-or-v1-test-only"
        with patch.object(serve, "_db", FakeBillingDB()), \
                patch.object(serve, "_authenticated_handle", return_value="auth-guest"):
            result = serve.set_openrouter_key(serve.KeyReq(key=key), "Bearer test")

        result = _payload(result)
        self.assertTrue(result["ok"])
        self.assertTrue(result["has_own_key"])
        self.assertEqual(serve._byok_keys["auth-guest"], {"openrouter": key})
        self.assertNotIn(key, repr(result))

    def test_billing_reports_any_held_provider_key(self):
        serve._store_key("auth-guest", "openai", "sk-live-openai")
        with patch.object(serve, "_db", FakeBillingDB()), \
                patch.object(serve, "_identify", return_value={"handle": "auth-guest"}):
            result = _payload(serve.billing("Bearer test"))

        self.assertTrue(result["has_own_key"])
        self.assertEqual(result["providers"], ["openai"])
        self.assertNotIn("sk-live-openai", repr(result))


class ProviderKeyTests(unittest.TestCase):
    """One learner may hold several providers' keys at once. The endpoints report which
    providers are held and never return the keys themselves."""

    @override
    def setUp(self):
        serve._byok_keys.clear()

    @override
    def tearDown(self):
        serve._byok_keys.clear()

    def _set(self, provider, key):
        with patch.object(serve, "_db", FakeBillingDB()), \
                patch.object(serve, "_authenticated_handle", return_value="auth-guest"):
            result = serve.set_key(serve.ProviderKeyReq(provider=provider, key=key), "Bearer t")
        return _payload(result)

    def _list(self):
        with patch.object(serve, "_authenticated_handle", return_value="auth-guest"):
            return serve.list_keys("Bearer t")

    def test_several_providers_are_held_side_by_side(self):
        self.assertTrue(self._set("openai", "sk-live-openai")["ok"])
        self.assertTrue(self._set("gemini", "AIzaTestKey")["ok"])

        self.assertEqual(sorted(serve._byok_keys["auth-guest"]), ["gemini", "openai"])
        self.assertEqual(self._list()["held"], ["gemini", "openai"])

    def test_a_listing_names_providers_and_never_keys(self):
        self._set("openai", "sk-live-openai")
        listed = self._list()

        held = listed["held"]
        assert isinstance(held, list)
        self.assertIn("openai", held)
        self.assertNotIn("sk-live-openai", repr(listed))

    def test_clearing_one_provider_leaves_the_others(self):
        self._set("openai", "sk-live-openai")
        self._set("gemini", "AIzaTestKey")
        self._set("openai", "")

        self.assertEqual(self._list()["held"], ["gemini"])

    def test_a_wrong_looking_key_is_refused_before_it_is_stored(self):
        result = self._set("openai", "not-a-key")

        self.assertFalse(result["ok"])
        self.assertEqual(serve._keys_for("auth-guest"), {})

    def test_an_unknown_provider_is_refused(self):
        self.assertFalse(self._set("hal9000", "sk-whatever")["ok"])

    def test_a_byok_engine_appears_only_for_the_learner_holding_that_key(self):
        self._set("openai", "sk-live-openai")
        with patch.object(serve, "_discover_models", return_value=[]):
            with patch.object(serve, "_authenticated_handle", return_value="auth-guest"):
                mine = [e["id"] for e in serve.engines("Bearer t")["engines"]]
            with patch.object(serve, "_authenticated_handle", return_value="auth-other"):
                theirs = [e["id"] for e in serve.engines("Bearer other")["engines"]]

        self.assertIn("byok:openai", mine)
        self.assertNotIn("byok:openai", theirs)


class CreditReservationTests(unittest.TestCase):
    def test_credit_is_reserved_before_cloud_call(self):
        order = []

        class MeteredDB(FakeBillingDB):
            @staticmethod
            def spend_credit(_handle, _model, _n):
                order.append("spend")
                return 4

        class CloudBackend:
            @staticmethod
            def ask(*_args, **_kwargs):
                order.append("ask")
                return '{"has_concept":true,"widget":"softmax","title":"Softmax","explanation":"Normalize logits","params":{"logits":[1,2]}}'

        with patch.object(serve, "_db", MeteredDB()), \
                patch.object(serve, "_authenticated_handle", return_value="auth-guest"), \
                patch.object(serve, "_cloud_ctx", return_value=(CloudBackend(), True, "cloud-model")), \
                patch.object(serve, "nearest_frame", return_value={"file": "frame.jpg", "time": 1.0}), \
                patch.object(serve, "resolve_frame", return_value=(Path("frame.jpg"), "off", 0)), \
                patch.object(serve, "_genre_for", return_value="general"), \
                patch.object(serve, "_cache_get_first", return_value=None), \
                patch.object(serve, "_cache_put"), \
                patch.object(serve, "_fire_event"):
            result = serve.make_widget(serve.Ask(text="logits", time=1, cloud=True), "Bearer test")

        result = _payload(result)
        self.assertEqual(order, ["spend", "ask"])
        self.assertEqual(result["credits"], 4)


class FreeCreditGrantTests(unittest.TestCase):
    def test_new_accounts_start_with_five_credits_without_rewriting_balances(self):
        migration = next(Path(__file__).resolve().parent.parent.glob(
            "supabase/migrations/*_five_free_credits.sql"))
        sql = " ".join(migration.read_text().lower().split())

        self.assertEqual(sql, "alter table public.learners alter column credits set default 5;")


class MeteredDB:
    def __init__(self, credits: int = 20):
        self.credits = credits

    def user_billing(self, handle):
        return {"handle": handle, "credits": self.credits, "has_own_key": False}

    def spend_credit(self, _handle, _model, _n):
        self.credits -= 1
        return self.credits

    def refund_credit(self, _handle, _model, _n):
        self.credits += 1


class FreeChainLoggingTests(unittest.TestCase):
    def test_widget_event_records_every_model_attempt_and_final_model(self):
        class AttemptBackend:
            last_attempts = [
                {"model": "free/a:free", "attempt": 1, "status": "upstream_429",
                 "final_model": "free/b:free"},
                {"model": "free/b:free", "attempt": 2, "status": "ok",
                 "final_model": "free/b:free"},
            ]
            final_model = "free/b:free"

            @staticmethod
            def ask(*_args, **_kwargs):
                return '{"has_concept":true,"widget":"softmax","title":"Softmax","explanation":"Normalize logits","params":{"logits":[1,2]}}'

        events: list[dict[str, object]] = []
        with patch.object(serve, "_db", MeteredDB()), \
                patch.object(serve, "_authenticated_handle", return_value="auth-guest"), \
                patch.object(serve, "_cloud_ctx", return_value=(AttemptBackend(), True, "free/a:free")), \
                patch.object(serve, "nearest_frame", return_value={"file": "frame.jpg", "time": 1.0}), \
                patch.object(serve, "resolve_frame", return_value=(Path("frame.jpg"), "off", 0)), \
                patch.object(serve, "_genre_for", return_value="general"), \
                patch.object(serve, "_cache_get_first", return_value=None), \
                patch.object(serve, "_cache_put"), \
                patch.object(serve, "_fire_event", side_effect=events.append), \
                patch.object(serve, "_collect_transcript"):
            serve.make_widget(serve.Ask(text="logits", time=1, cloud=True), "Bearer test")

        event = events[-1]
        attempts = event["model_attempts"]
        assert isinstance(attempts, list)
        rows = cast(list[dict[str, object]], attempts)
        self.assertEqual([item["model"] for item in rows], ["free/a:free", "free/b:free"])
        self.assertEqual(event["final_model"], "free/b:free")

    def test_all_free_models_failing_refunds_the_credit_and_returns_an_error(self):
        class FailingBackend:
            last_attempts = [{"model": "free/a:free", "attempt": 1, "status": "http_500"}]

            @staticmethod
            def ask(*_args, **_kwargs):
                raise free_models.AllModelsFailedError(
                    "all certified free OpenRouter models failed",
                    attempts=[{"model": "free/a:free", "attempt": 1, "status": "http_500"}])

        db = MeteredDB(5)
        with patch.object(serve, "_db", db), \
                patch.object(serve, "_authenticated_handle", return_value="auth-guest"), \
                patch.object(serve, "_cloud_ctx", return_value=(FailingBackend(), True, "free/a:free")), \
                patch.object(serve, "nearest_frame", return_value={"file": "frame.jpg", "time": 1.0}), \
                patch.object(serve, "resolve_frame", return_value=(Path("frame.jpg"), "off", 0)), \
                patch.object(serve, "_genre_for", return_value="general"), \
                patch.object(serve, "_cache_get_first", return_value=None), \
                patch.object(serve, "_cache_put"), patch.object(serve, "_fire_event"), \
                patch.object(serve, "_collect_transcript"):
            result = serve.make_widget(serve.Ask(text="logits", time=1, cloud=True), "Bearer test")

        result = _payload(result)
        self.assertIn("error", result)
        self.assertEqual(db.credits, 5)


if __name__ == "__main__":
    unittest.main()
