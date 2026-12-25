"""8KE-33: nothing that spends a metered API runs for a caller without an account.

Supabase, OpenRouter and YouTube are never reached: _identify is patched to stand in for a
verified session, and the ingest thread is replaced so no yt-dlp or analyze.py ever starts.
"""
import json
import os
import unittest
from typing import override
from unittest.mock import patch

import serve

LEARNER = {"handle": "auth-learner", "email": "l@example.com", "is_admin": False,
           "is_anonymous": False}
ADMIN = {"handle": "auth-admin", "email": "a@example.com", "is_admin": True,
         "is_anonymous": False}
GUEST = {"handle": "auth-anon", "email": "", "is_admin": False, "is_anonymous": True}


def _payload(result: object) -> dict[str, object]:
    assert isinstance(result, dict)
    return {str(key): value for key, value in result.items()}


def _as(identity):
    def identify(authorization):
        if not isinstance(authorization, str) or not authorization.startswith("Bearer "):
            raise serve.CloudUnavailable("cloud requires signing in")
        return identity
    return patch.object(serve, "_identify", side_effect=identify)


class NoThread:
    started = []

    def __init__(self, target=None, args=(), daemon=None):
        self.target, self.args = target, args

    def start(self):
        NoThread.started.append(self)


class LedgerDB:
    """claim_daily_use / release_daily_use as agent/db.py implements them, in memory."""

    def __init__(self):
        self.rows = []

    def claim_daily_use(self, handle, reason, limit, model=""):
        used = self.daily_use(handle, reason)
        if used >= limit:
            return None
        self.rows.append((handle, reason))
        return used + 1

    def release_daily_use(self, handle, reason, model=""):
        self.rows.append((handle, reason + " refund"))

    def daily_use(self, handle, reason):
        return (sum(1 for h, r in self.rows if h == handle and r == reason)
                - sum(1 for h, r in self.rows if h == handle and r == reason + " refund"))


class IngestGateTests(unittest.TestCase):
    @override
    def setUp(self):
        serve._jobs.clear()
        serve._ingest_mem.clear()
        NoThread.started.clear()
        self.patches = [patch.object(serve.threading, "Thread", NoThread),
                        patch.dict("os.environ", {"KEDU_INGEST_PER_DAY": "1"})]
        for p in self.patches:
            p.start()

    @override
    def tearDown(self):
        for p in self.patches:
            p.stop()
        serve._jobs.clear()
        serve._ingest_mem.clear()

    def _ingest(self, vid, authorization="Bearer t"):
        out = serve.ingest(serve.IngestReq(video=vid), authorization)
        if isinstance(out, serve.JSONResponse):
            return out.status_code, json.loads(bytes(out.body))
        return 200, out

    def test_an_anonymous_caller_is_refused_and_nothing_starts(self):
        with _as(LEARNER), patch.object(serve, "_db", None):
            status, body = self._ingest("aaaaaaaaaaa", authorization=None)
        self.assertEqual(status, 401)
        self.assertTrue(body["signin"])
        self.assertEqual(NoThread.started, [])
        self.assertNotIn("aaaaaaaaaaa", serve._jobs)  # status stays idle for everyone else

    def test_a_guest_supabase_session_is_refused(self):
        with _as(GUEST), patch.object(serve, "_db", None):
            status, body = self._ingest("aaaaaaaaaaa")
        self.assertEqual(status, 401)
        self.assertEqual(NoThread.started, [])

    def test_the_daily_quota_is_enforced_without_a_database(self):
        with _as(LEARNER), patch.object(serve, "_db", None):
            results = [self._ingest(v)[0] for v in ("aaaaaaaaaaa", "bbbbbbbbbbb", "ccccccccccc")]
        self.assertEqual(results, [200, 429, 429])
        self.assertEqual(len(NoThread.started), 1)
        self.assertNotIn("bbbbbbbbbbb", serve._jobs)

    def test_the_default_is_one_analysis_per_day(self):
        with patch.dict("os.environ", {}, clear=False):
            os.environ.pop("KEDU_INGEST_PER_DAY", None)
            self.assertEqual(serve._ingest_per_day(), 1)

    def test_the_quota_is_kept_in_the_credit_ledger(self):
        db = LedgerDB()
        with _as(LEARNER), patch.object(serve, "_db", db):
            self._ingest("aaaaaaaaaaa")
            status, body = self._ingest("bbbbbbbbbbb")
        self.assertEqual(status, 429)
        self.assertTrue(body["limit_reached"])
        self.assertEqual(db.rows, [("auth-learner", "video ingest")])

    def test_ingest_never_spends_learner_credits(self):
        class NoCreditsDB(LedgerDB):
            def spend_credit(self, *_args):
                raise AssertionError("ingest must not spend credits")

            def refund_credit(self, *_args):
                raise AssertionError("ingest must not refund credits")

        db = NoCreditsDB()
        with _as(LEARNER), patch.object(serve, "_db", db):
            self.assertEqual(self._ingest("aaaaaaaaaaa")[0], 200)
        self.assertEqual(db.rows, [("auth-learner", "video ingest")])

    def test_a_failed_job_gives_the_slot_back(self):
        db = LedgerDB()
        with _as(LEARNER), patch.object(serve, "_db", db):
            self._ingest("aaaaaaaaaaa")
            on_fail = NoThread.started[0].args[0]
            on_fail()
            self.assertEqual(db.daily_use("auth-learner", "video ingest"), 0)
            self.assertEqual(self._ingest("bbbbbbbbbbb")[0], 200)

    def test_an_admin_is_not_counted(self):
        db = LedgerDB()
        with _as(ADMIN), patch.object(serve, "_db", db):
            results = [self._ingest(v)[0] for v in ("aaaaaaaaaaa", "bbbbbbbbbbb", "ccccccccccc")]
        self.assertEqual(results, [200, 200, 200])
        self.assertEqual(db.rows, [])

    def test_a_running_job_is_reported_not_charged_again(self):
        db = LedgerDB()
        with _as(LEARNER), patch.object(serve, "_db", db):
            self._ingest("aaaaaaaaaaa")
            status, body = self._ingest("aaaaaaaaaaa")
        self.assertEqual((status, body["state"]), (200, "running"))
        self.assertEqual(len(db.rows), 1)

    def test_the_frame_limit_is_clamped_for_non_admins(self):
        captured = {}
        with _as(LEARNER), patch.object(serve, "_db", None), \
                patch.object(serve, "_run_ingest", side_effect=lambda *a, **_: captured.update(limit=a[2])):
            serve.ingest(serve.IngestReq(video="aaaaaaaaaaa", limit=5000), "Bearer t")
            NoThread.started[0].target(*NoThread.started[0].args)
        self.assertEqual(captured["limit"], 8)

    def test_admins_can_use_the_full_frame_cap(self):
        captured = {}
        with _as(ADMIN), patch.object(serve, "_db", None), \
                patch.object(serve, "_run_ingest", side_effect=lambda *a, **_: captured.update(limit=a[2])):
            serve.ingest(serve.IngestReq(video="aaaaaaaaaaa", limit=5000), "Bearer t")
            NoThread.started[0].target(*NoThread.started[0].args)
        self.assertEqual(captured["limit"], serve.INGEST_MAX_FRAMES)

    def test_the_free_frame_cap_is_configurable(self):
        captured = {}
        with patch.dict("os.environ", {"KEDU_INGEST_FREE_MAX_FRAMES": "4"}):
            with _as(LEARNER), patch.object(serve, "_db", None), \
                    patch.object(serve, "_run_ingest", side_effect=lambda *a, **_: captured.update(limit=a[2])):
                serve.ingest(serve.IngestReq(video="aaaaaaaaaaa", limit=12), "Bearer t")
                NoThread.started[0].target(*NoThread.started[0].args)
        self.assertEqual(captured["limit"], 4)

    def test_an_analysis_with_no_widgets_is_a_failure(self):
        refunded = []
        with patch.object(serve, "_needs_download", return_value=False), \
                patch.object(serve, "_db", None), \
                patch.object(serve.subprocess, "run"), \
                patch.object(serve, "ROOT", serve.Path("/nonexistent-root")):
            serve._run_ingest("aaaaaaaaaaa", "u", 3, "vllm", lambda: refunded.append(1))
        self.assertEqual(serve._jobs["aaaaaaaaaaa"]["state"], "error")
        self.assertEqual(refunded, [1])


class Backend:
    def __init__(self):
        self.calls = 0

    def ask(self, *_a, **_k):
        self.calls += 1
        return ('{"has_concept":true,"widget":"softmax","title":"Softmax",'
                '"explanation":"Normalize","params":{"logits":[1,2]}}')


class Credits:
    def __init__(self, credits=5):
        self.credits, self.spent = credits, []

    def user_billing(self, handle):
        return {"handle": handle, "credits": self.credits, "has_own_key": False}

    def spend_credit(self, handle, model, n):
        self.spent.append(handle)
        self.credits -= n
        return self.credits

    def refund_credit(self, handle, model, n):
        self.credits += n


class DefaultEngineTests(unittest.TestCase):
    """A request naming no engine runs on serve.py's --backend. When that is a cloud one it is
    the metered path, and must be gated and charged like the explicit one."""

    def _widget(self, backend_name, authorization, db=None):
        backend = Backend()
        with patch.object(serve, "backend", backend), \
                patch.dict(serve.info, {"backend": backend_name, "model": "m"}), \
                patch.object(serve, "_db", db), \
                patch.object(serve, "nearest_frame", return_value={"file": "f.jpg", "time": 1.0}), \
                patch.object(serve, "resolve_frame", return_value=(serve.Path("f.jpg"), "off", 0)), \
                patch.object(serve, "_genre_for", return_value="general"), \
                patch.object(serve, "_cache_get_first", return_value=None), \
                patch.object(serve, "_cache_put"), patch.object(serve, "_fire_event"), \
                patch.object(serve, "_collect_transcript"), \
                _as(LEARNER):
            out = serve.make_widget(serve.Ask(text="logits", time=1), authorization, None)
        return _payload(out), backend

    def test_a_local_default_needs_no_account(self):
        out, backend = self._widget("lmstudio", None)
        self.assertEqual(out.get("widget"), "softmax")
        self.assertEqual(backend.calls, 1)

    def test_a_cloud_default_refuses_an_anonymous_caller(self):
        out, backend = self._widget("openrouter", None, Credits())
        self.assertTrue(out["need_credits"])
        error = out["error"]
        assert isinstance(error, str)
        self.assertIn("sign in", error)
        self.assertTrue(out.get("need_account"))  # the page opens its sign-in dialog on this
        self.assertEqual(backend.calls, 0)

    def test_a_cloud_default_charges_the_signed_in_learner(self):
        db = Credits(5)
        out, backend = self._widget("openrouter", "Bearer t", db)
        self.assertEqual(backend.calls, 1)
        self.assertEqual(db.spent, ["auth-learner"])
        self.assertEqual(out["credits"], 4)

    def test_a_cloud_default_with_no_credits_is_refused(self):
        out, backend = self._widget("openrouter", "Bearer t", Credits(0))
        error = out["error"]
        assert isinstance(error, str)
        self.assertIn("out of credits", error)
        self.assertNotIn("need_account", out)  # signing in again would not help
        self.assertEqual(backend.calls, 0)

    def test_a_cloud_default_without_billing_is_refused(self):
        out, backend = self._widget("openrouter", "Bearer t", None)
        self.assertEqual(backend.calls, 0)

    def test_a_guest_session_cannot_spend_the_cloud_default(self):
        with patch.dict(serve._auth_cache, {"t": {**GUEST, "expires_at": 9e18}}):
            with patch.object(serve, "_authenticated_handle", return_value="auth-anon"), \
                    patch.dict(serve.info, {"backend": "openrouter"}), \
                    patch.object(serve, "_db", Credits()):
                with self.assertRaises(serve.CloudUnavailable) as refused:
                    serve._server_default("Bearer t")
                self.assertTrue(refused.exception.account)

    def test_an_explicit_openrouter_engine_is_charged_without_the_cloud_flag(self):
        db = Credits(5)
        backend = Backend()
        with patch.object(serve, "_resolve_engine", return_value=(backend, True, "or-model")), \
                patch.object(serve, "_authenticated_handle", return_value="auth-learner"), \
                patch.object(serve, "_db", db), \
                patch.object(serve, "nearest_frame", return_value={"file": "f.jpg", "time": 1.0}), \
                patch.object(serve, "resolve_frame", return_value=(serve.Path("f.jpg"), "off", 0)), \
                patch.object(serve, "_genre_for", return_value="general"), \
                patch.object(serve, "_cache_get_first", return_value=None), \
                patch.object(serve, "_cache_put"), patch.object(serve, "_fire_event"), \
                patch.object(serve, "_collect_transcript"):
            out = serve.make_widget(serve.Ask(text="x", time=1, engine="openrouter"), "Bearer t", None)
        out = _payload(out)
        self.assertEqual(db.spent, ["auth-learner"])
        self.assertTrue(out["cloud"])


if __name__ == "__main__":
    unittest.main()
