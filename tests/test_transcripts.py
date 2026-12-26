import json
import threading
import time
import unittest
import urllib.error
from email.message import Message
from pathlib import Path
from typing import TypedDict, cast, override
from unittest.mock import patch

import transcripts


class WidgetReply(TypedDict, total=False):
    grounded: str
    error: str


def widget_body(out: object) -> WidgetReply:
    """make_widget returns a plain dict on the happy path and a JSONResponse on refusals."""
    assert isinstance(out, dict)
    return cast(WidgetReply, out)


class CueMappingTests(unittest.TestCase):
    def test_segments_become_cues(self):
        cues = transcripts.cues_from([
            {"start": 0.18, "end": 1.68, "text": "- This is liquid helium."},
            {"start": 1.68, "end": 5.55, "text": "It's at negative 269 degrees."},
        ])

        self.assertEqual(cues, [
            {"start": 0.18, "end": 1.68, "text": "- This is liquid helium."},
            {"start": 1.68, "end": 5.55, "text": "It's at negative 269 degrees."},
        ])

    def test_unusable_segments_are_dropped_not_fatal(self):
        cues = transcripts.cues_from([
            {"start": 1, "text": "   "},          # blank after stripping
            {"start": "x", "text": "bad start"},  # unparseable
            {"text": "no start at all"},
            {"start": 2, "text": "keeps this one"},
        ])

        self.assertEqual([c["text"] for c in cues], ["keeps this one"])

    def test_a_cue_never_ends_before_it_starts(self):
        """end is derived from the next segment's start, so a malformed pair can arrive
        reversed — a negative window would break any search over it."""
        cues = transcripts.cues_from([{"start": 10, "end": 4, "text": "reversed"}])

        self.assertEqual(cues[0]["end"], 10)

    def test_a_missing_end_falls_back_to_the_start(self):
        self.assertEqual(transcripts.cues_from([{"start": 7, "text": "x"}])[0]["end"], 7)

    def test_long_text_and_long_transcripts_are_capped(self):
        many = [{"start": i, "text": "x" * 900} for i in range(transcripts.MAX_CUES + 50)]
        cues = transcripts.cues_from(many)

        self.assertEqual(len(cues), transcripts.MAX_CUES)
        self.assertEqual(len(cues[0]["text"]), transcripts.MAX_CUE_CHARS)

    def test_nothing_at_all_is_not_a_crash(self):
        self.assertEqual(transcripts.cues_from(None), [])


class FetchTests(unittest.TestCase):
    @override
    def setUp(self):
        transcripts._in_flight.clear()
        transcripts._no_captions.clear()
        key = patch.dict("os.environ", {"KEDU_TRANSCRIPT_KEY": "secret-key"})
        key.start()
        self.addCleanup(key.stop)

    @override
    def tearDown(self):
        transcripts._in_flight.clear()
        transcripts._no_captions.clear()

    def _reply(self, payload):
        import contextlib
        import io
        return contextlib.closing(io.BytesIO(json.dumps(payload).encode()))

    def test_only_the_id_is_sent_even_though_the_service_accepts_urls(self):
        """A caller may hold a full URL; passing one on would let a crafted link steer what
        this server asks for."""
        seen = {}

        def capture(req, *a, **k):
            seen["url"] = req.full_url
            return self._reply({"segments": [{"start": 0, "text": "hi"}]})

        with patch.object(transcripts.urllib.request, "urlopen", capture):
            transcripts.fetch("KfODG5REyss")

        self.assertIn("url=KfODG5REyss", seen["url"])
        self.assertNotIn("youtube.com", seen["url"])

    def test_an_invalid_id_never_reaches_the_network(self):
        with patch.object(transcripts.urllib.request, "urlopen") as net:
            for bad in ("", "short", "../../etc/passwd", "https://evil.example/x"):
                with self.assertRaises(transcripts.Unavailable):
                    transcripts.fetch(bad)
        net.assert_not_called()

    def test_a_video_without_captions_is_remembered_so_we_stop_asking(self):
        """Live fetches cost the service real proxy bandwidth."""
        import io
        err = urllib.error.HTTPError("u", 502, "Bad Gateway", Message(), io.BytesIO(b""))
        with patch.object(transcripts.urllib.request, "urlopen", side_effect=err):
            with self.assertRaises(transcripts.Unavailable):
                transcripts.fetch("KfODG5REyss")

        self.assertFalse(transcripts.claim("KfODG5REyss"))

    def test_an_empty_transcript_also_counts_as_absent(self):
        with patch.object(transcripts.urllib.request, "urlopen",
                          lambda *a, **k: self._reply({"segments": []})):
            with self.assertRaises(transcripts.Unavailable):
                transcripts.fetch("KfODG5REyss")

        self.assertFalse(transcripts.claim("KfODG5REyss"))

    def test_a_timeout_is_reported_not_raised_raw(self):
        with patch.object(transcripts.urllib.request, "urlopen",
                          side_effect=TimeoutError("timed out")):
            with self.assertRaises(transcripts.Unavailable):
                transcripts.fetch("KfODG5REyss")

    def test_metadata_comes_back_with_the_cues(self):
        with patch.object(transcripts.urllib.request, "urlopen",
                          lambda *a, **k: self._reply({
                              "video_id": "KfODG5REyss", "title": "T", "channel": "C",
                              "language": "en", "source": "cache",
                              "segments": [{"start": 0, "end": 1, "text": "hi"}]})):
            found = transcripts.fetch("KfODG5REyss")

        self.assertEqual(found["title"], "T")
        self.assertEqual(found["source"], "cache")
        self.assertEqual(len(found["cues"]), 1)

    def test_the_key_goes_in_the_bearer_header_the_service_reads(self):
        seen = {}

        def capture(req, *a, **k):
            seen.update(req.headers)
            return self._reply({"segments": [{"start": 0, "text": "hi"}]})

        with patch.object(transcripts.urllib.request, "urlopen", capture):
            transcripts.fetch("KfODG5REyss")

        # X-API-Key alone was a 401 on every video, which surfaced as "not processed yet".
        self.assertEqual(seen.get("Authorization"), "Bearer secret-key")

    def test_no_key_says_so_instead_of_asking_and_being_refused(self):
        with patch.dict("os.environ", {"KEDU_TRANSCRIPT_KEY": ""}):
            with patch.object(transcripts.urllib.request, "urlopen") as net:
                with self.assertRaises(transcripts.Unavailable) as e:
                    transcripts.fetch("KfODG5REyss")
        net.assert_not_called()
        self.assertIn("KEDU_TRANSCRIPT_KEY", str(e.exception))

    def test_a_refused_key_is_named_and_not_mistaken_for_missing_captions(self):
        def refuse(*a, **k):
            raise urllib.error.HTTPError("u", 401, "no", Message(), None)
        with patch.object(transcripts.urllib.request, "urlopen", refuse):
            with self.assertRaises(transcripts.Unavailable) as e:
                transcripts.fetch("KfODG5REyss")
        self.assertIn("refused our key", str(e.exception))
        self.assertTrue(transcripts.claim("KfODG5REyss"))


class ClaimTests(unittest.TestCase):
    @override
    def setUp(self):
        transcripts._in_flight.clear()
        transcripts._no_captions.clear()

    tearDown = setUp

    def test_two_widgets_on_one_lecture_make_one_fetch(self):
        self.assertTrue(transcripts.claim("KfODG5REyss"))
        self.assertFalse(transcripts.claim("KfODG5REyss"))

    def test_releasing_lets_a_later_request_try_again(self):
        transcripts.claim("KfODG5REyss")
        transcripts.release("KfODG5REyss")

        self.assertTrue(transcripts.claim("KfODG5REyss"))

    def test_concurrent_claims_elect_exactly_one_winner(self):
        wins = []
        threads = [threading.Thread(target=lambda: wins.append(transcripts.claim("KfODG5REyss")))
                   for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(wins.count(True), 1)


if __name__ == "__main__":
    unittest.main()


class ServeLookupTests(unittest.TestCase):
    """Order matters: disk, then the database, then the service. Each step exists to avoid
    spending the service's proxy bandwidth on a video someone already paid to fetch."""

    @override
    def setUp(self):
        import serve
        self.serve = serve
        transcripts._in_flight.clear()
        transcripts._no_captions.clear()

    tearDown = setUp

    def _tmp(self):
        import tempfile
        return Path(tempfile.mkdtemp())

    def test_disk_wins_and_nothing_else_is_asked(self):
        root = self._tmp()
        (root / "KfODG5REyss").mkdir()
        (root / "KfODG5REyss" / "transcript.json").write_text(
            json.dumps([{"start": 0, "end": 1, "text": "on disk"}]))

        with patch.object(self.serve, "DATA", root), \
                patch.object(transcripts, "fetch") as remote:
            cues = self.serve._ensure_transcript("KfODG5REyss")

        self.assertEqual(cues[0]["text"], "on disk")
        remote.assert_not_called()

    def test_the_database_is_tried_before_the_service(self):
        root = self._tmp()

        class DB:
            @staticmethod
            def get_transcript(_v):
                return [{"start": 0, "end": 1, "text": "from the db"}]

            @staticmethod
            def put_transcript(*a, **k):
                return True

        with patch.object(self.serve, "DATA", root), \
                patch.object(self.serve, "_db", DB()), \
                patch.object(transcripts, "fetch") as remote:
            cues = self.serve._ensure_transcript("KfODG5REyss")

        self.assertEqual(cues[0]["text"], "from the db")
        remote.assert_not_called()
        # a database hit is written to disk, so the next read never leaves the machine
        self.assertTrue((root / "KfODG5REyss" / "transcript.json").exists())

    def test_the_service_is_the_last_resort_and_its_result_is_kept(self):
        root = self._tmp()
        found = {"video_id": "KfODG5REyss", "title": "T", "channel": "C", "language": "en",
                 "source": "cache", "cues": [{"start": 0, "end": 1, "text": "collected"}]}

        with patch.object(self.serve, "DATA", root), \
                patch.object(self.serve, "_db", None), \
                patch.object(transcripts, "fetch", return_value=found):
            cues = self.serve._ensure_transcript("KfODG5REyss")

        self.assertEqual(cues[0]["text"], "collected")
        self.assertTrue((root / "KfODG5REyss" / "transcript.json").exists())

    def test_an_unreachable_database_does_not_stop_collection(self):
        """Their Supabase can be down; a transcript still has to be gettable."""
        root = self._tmp()

        class Broken:
            @staticmethod
            def get_transcript(_v):
                raise RuntimeError("tenant not found")

            @staticmethod
            def put_transcript(*a, **k):
                raise RuntimeError("tenant not found")

        found = {"cues": [{"start": 0, "end": 1, "text": "still works"}]}
        with patch.object(self.serve, "DATA", root), \
                patch.object(self.serve, "_db", Broken()), \
                patch.object(transcripts, "fetch", return_value=found):
            cues = self.serve._ensure_transcript("KfODG5REyss")

        self.assertEqual(cues[0]["text"], "still works")

    def test_an_ingest_transcript_is_never_replaced(self):
        root = self._tmp()
        (root / "KfODG5REyss").mkdir()
        original = [{"start": 0, "end": 1, "text": "deduped and chaptered"}]
        (root / "KfODG5REyss" / "transcript.json").write_text(json.dumps(original))

        with patch.object(self.serve, "DATA", root), patch.object(self.serve, "_db", None):
            self.serve._store_transcript("KfODG5REyss", {"cues": [{"start": 0, "text": "newer"}]})

        kept = json.loads((root / "KfODG5REyss" / "transcript.json").read_text())
        self.assertEqual(kept, original)

    def test_a_bad_id_is_refused_before_anything_is_touched(self):
        with patch.object(transcripts, "fetch") as remote:
            self.assertEqual(self.serve._ensure_transcript("../../etc/passwd"), [])
        remote.assert_not_called()

    def test_collection_never_delays_the_request_that_triggered_it(self):
        """A learner making a widget must not wait on a transcript they did not ask for."""
        root = self._tmp()
        held = threading.Event()

        with patch.object(self.serve, "DATA", root), \
                patch.object(transcripts, "fetch", side_effect=lambda v: held.wait(10)):
            started = time.perf_counter()
            self.serve._collect_transcript("KfODG5REyss")
            elapsed = time.perf_counter() - started
        held.set()

        self.assertLess(elapsed, 0.5)

    def test_the_context_window_is_filled_from_what_was_collected(self):
        root = self._tmp()
        (root / "KfODG5REyss").mkdir()
        (root / "KfODG5REyss" / "transcript.json").write_text(json.dumps([
            {"start": 10, "end": 12, "text": "near the moment"},
            {"start": 900, "end": 902, "text": "far away"},
        ]))

        with patch.object(self.serve, "DATA", root):
            window = self.serve._window_around("KfODG5REyss", 11)

        self.assertIn("near the moment", window)
        self.assertNotIn("far away", window)

    def test_no_transcript_means_an_empty_window_not_an_error(self):
        with patch.object(self.serve, "DATA", self._tmp()):
            self.assertEqual(self.serve._window_around("KfODG5REyss", 11), "")


class TranscriptAnswerTests(unittest.TestCase):
    """A question is not a widget: it does not need the picture. Every backend's ask() takes a
    frame, so on a lecture nobody has ingested a plain question used to die on "no keyframe
    manifest" even with a perfectly good transcript already collected."""

    @override
    def setUp(self):
        import serve
        self.serve = serve
        transcripts._in_flight.clear()
        transcripts._no_captions.clear()

    tearDown = setUp

    def _with_transcript(self, cues):
        import tempfile
        root = Path(tempfile.mkdtemp())
        (root / "KfODG5REyss").mkdir()
        (root / "KfODG5REyss" / "transcript.json").write_text(json.dumps(cues))
        return root

    class Backend:
        model_name = "test-model"

        def __init__(self):
            self.prompt: str = ""

        def ask_text(self, prompt: str, system: str | None = None) -> str:
            self.prompt = prompt
            return "He explains how helium was sourced."

        def ask(self, *_a, **_k) -> str:
            raise AssertionError("the widget path must not run for an answer request")

    def test_a_question_is_answered_from_the_transcript(self):
        root = self._with_transcript([{"start": 600, "end": 602, "text": "helium came from sand"}])
        req = self.serve.Ask(text="", time=600, video="KfODG5REyss", ask="what is explained?")
        with patch.object(self.serve, "DATA", root):
            out = self.serve._transcript_answer(req, self.Backend(), "a-model")

        assert out is not None
        self.assertEqual(out["grounded"], "transcript")
        answer = out["answer"]
        assert isinstance(answer, str)
        self.assertIn("helium", answer)

    def test_the_prompt_carries_the_moment_being_asked_about(self):
        root = self._with_transcript([
            {"start": 600, "end": 602, "text": "near the question"},
            {"start": 3000, "end": 3002, "text": "far from it"},
        ])
        backend = self.Backend()
        req = self.serve.Ask(text="", time=600, video="KfODG5REyss", ask="what is this?")
        with patch.object(self.serve, "DATA", root):
            self.serve._transcript_answer(req, backend, "a-model")

        self.assertIn("near the question", backend.prompt)
        self.assertIn("10:00", backend.prompt)
        # This used to assert the far cue was absent, which is how "summarize this video"
        # came to summarize one minute of an eight-minute lecture. The whole transcript goes
        # now; the moment is carried by the marker instead of by cutting everything else.
        self.assertIn("far from it", backend.prompt)
        self.assertIn("the student is here, at 10:00", backend.prompt)
        near, far = backend.prompt.index("near the question"), backend.prompt.index("far from it")
        marker = backend.prompt.index("the student is here")
        self.assertLess(near, marker)
        self.assertLess(marker, far)

    def test_no_transcript_means_no_answer_rather_than_a_guess(self):
        import tempfile
        with patch.object(self.serve, "DATA", Path(tempfile.mkdtemp())), \
                patch.object(transcripts, "fetch", side_effect=transcripts.Unavailable("none")):
            req = self.serve.Ask(text="", time=1, video="KfODG5REyss", ask="?")
            self.assertIsNone(self.serve._transcript_answer(req, self.Backend(), "m"))

    def test_a_backend_that_cannot_answer_without_a_frame_is_skipped(self):
        root = self._with_transcript([{"start": 1, "end": 2, "text": "something"}])
        req = self.serve.Ask(text="", time=1, video="KfODG5REyss", ask="?")

        class FrameOnly:
            model_name = "vision-only"

            def ask(self, *_a, **_k) -> str:
                return ""

        with patch.object(self.serve, "DATA", root):
            self.assertIsNone(self.serve._transcript_answer(req, FrameOnly(), "m"))

    def _broken(self, message):
        class Broken:
            model_name = "broken"

            @staticmethod
            def ask_text(_p, system=None):
                raise RuntimeError(message)

            @staticmethod
            def ask(*_a, **_k) -> str:
                raise RuntimeError(message)
        return Broken()

    def test_a_model_failure_falls_back_rather_than_surfacing_raw(self):
        root = self._with_transcript([{"start": 1, "end": 2, "text": "something"}])
        req = self.serve.Ask(text="", time=1, video="KfODG5REyss", ask="?")
        with patch.object(self.serve, "DATA", root):
            self.assertIsNone(self.serve._transcript_answer(req, self._broken("boom"), "m"))

    def test_a_swap_refusal_is_surfaced_because_it_is_actionable(self):
        """Falling through to "no keyframe manifest" would blame the wrong thing entirely."""
        root = self._with_transcript([{"start": 1, "end": 2, "text": "something"}])
        req = self.serve.Ask(text="", time=1, video="KfODG5REyss", ask="?")
        with patch.object(self.serve, "DATA", root), \
                patch.object(self.serve, "_loaded_model", return_value="loaded-one"):
            out = self.serve._transcript_answer(
                req, self._broken("Error code: 409 - Model swap is locked"), "asked-for")

        assert out is not None
        self.assertTrue(out["model_locked"])
        error = out["error"]
        assert isinstance(error, str)
        self.assertIn("loaded-one", error)

    def test_the_endpoint_answers_instead_of_reporting_no_manifest(self):
        root = self._with_transcript([{"start": 1, "end": 2, "text": "helium came from sand"}])
        with patch.object(self.serve, "DATA", root), \
                patch.object(self.serve, "nearest_frame", return_value=None), \
                patch.object(self.serve, "backend", self.Backend()), \
                patch.object(self.serve, "_fire_event"):
            out = widget_body(self.serve.make_widget(
                self.serve.Ask(text="", time=1, video="KfODG5REyss", ask="what?"), None, None))

        self.assertEqual(out.get("grounded"), "transcript")
        self.assertNotIn("error", out)


class HaveTranscriptTests(unittest.TestCase):
    """The assistant asks this on open to decide whether to offer a fetch — so it must not
    perform one. A live fetch costs the grabber service real proxy bandwidth."""

    @override
    def setUp(self):
        import serve
        self.serve = serve

    def test_it_reports_what_is_on_disk_without_fetching(self):
        import tempfile
        root = Path(tempfile.mkdtemp())
        (root / "KfODG5REyss").mkdir()
        (root / "KfODG5REyss" / "transcript.json").write_text(json.dumps([{"start": 0, "text": "x"}]))

        with patch.object(self.serve, "DATA", root), patch.object(transcripts, "fetch") as remote:
            out = self.serve.have_transcript("KfODG5REyss")

        self.assertTrue(out["have"])
        self.assertEqual(out["cues"], 1)
        remote.assert_not_called()

    def test_a_missing_transcript_is_reported_not_collected(self):
        import tempfile
        with patch.object(self.serve, "DATA", Path(tempfile.mkdtemp())), \
                patch.object(self.serve, "_db", None), \
                patch.object(transcripts, "fetch") as remote:
            out = self.serve.have_transcript("KfODG5REyss")

        self.assertFalse(out["have"])
        remote.assert_not_called()

    def test_a_bad_id_is_refused(self):
        self.assertFalse(self.serve.have_transcript("../../etc/passwd")["have"])


class LoadedModelTests(unittest.TestCase):
    """A router that serves one model at a time lists everything it *could* serve, and refuses
    every id but the resident one. The picker has to show which that is, or a learner chooses
    from a list where all but one choice fails."""

    @override
    def setUp(self):
        import serve
        self.serve = serve

    def _rows(self, payload):
        import contextlib
        import io
        import socket

        def resolve(*_args, **_kwargs):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.0.2.1", 80))]

        stack = contextlib.ExitStack()
        stack.enter_context(patch.object(
            self.serve, "urlopen",
            lambda *a, **k: contextlib.closing(io.BytesIO(json.dumps(payload).encode()))))
        stack.enter_context(patch.object(socket, "getaddrinfo", resolve))
        return stack

    LISTING = {"data": [
        {"id": "cosmos-reason2-8b", "name": "Small ≤10B · Cosmos"},
        {"id": "qwen3-vl-30b-a3b-gguf", "name": "● LOADED 🔒 · Qwen · Qwen3-VL-30B (Q4_K_M)"},
        {"id": "qwen3-vl-32b-instruct-gguf", "name": "Qwen · Qwen3-VL-32B"},
    ]}

    def test_the_resident_model_is_found_and_listed_first(self):
        with self._rows(self.LISTING):
            rows = self.serve._model_rows("http://router/v1")

        self.assertEqual(rows[0]["id"], "qwen3-vl-30b-a3b-gguf")
        self.assertTrue(rows[0]["loaded"])
        self.assertFalse(any(r["loaded"] for r in rows[1:]))

    def test_the_display_name_is_kept_so_the_picker_can_show_it(self):
        with self._rows(self.LISTING):
            rows = self.serve._model_rows("http://router/v1")

        self.assertIn("LOADED", rows[0]["label"])

    def test_a_provider_without_names_still_yields_ids(self):
        with self._rows({"data": [{"id": "gpt-5"}, {"id": "gpt-4"}]}):
            rows = self.serve._model_rows("http://router/v1")

        self.assertEqual(sorted(r["id"] for r in rows), ["gpt-4", "gpt-5"])
        self.assertFalse(any(r["loaded"] for r in rows))
        self.assertEqual(rows[0]["label"], rows[0]["id"])  # label falls back to the id

    def test_a_provider_that_will_not_answer_offers_nothing(self):
        with patch.object(self.serve, "urlopen", side_effect=OSError("refused")):
            self.assertEqual(self.serve._model_rows("http://127.0.0.1/v1"), [])
            self.assertIsNone(self.serve._loaded_model("http://127.0.0.1/v1"))

    def test_discover_models_keeps_its_old_shape(self):
        """engine_catalogue and the byok entries still want plain ids."""
        with self._rows(self.LISTING):
            ids = self.serve._discover_models("http://router/v1")

        self.assertTrue(all(isinstance(i, str) for i in ids))
        self.assertIn("qwen3-vl-32b-instruct-gguf", ids)


class SwapRefusedTests(unittest.TestCase):
    """409 from a locked router reads as a generic server error. Name both models instead —
    the learner can act on "X is loaded, you asked for Y"."""

    @override
    def setUp(self):
        import serve
        self.serve = serve

    def test_it_names_the_resident_and_the_requested_model(self):
        with patch.object(self.serve, "_loaded_model", return_value="qwen3-vl-30b-a3b-gguf"):
            msg = self.serve._swap_refused(
                RuntimeError("Error code: 409 - {'message': 'Model swap is locked'}"),
                "qwen3-vl-32b-instruct-gguf")

        assert msg is not None
        self.assertIn("qwen3-vl-30b-a3b-gguf", msg)
        self.assertIn("qwen3-vl-32b-instruct-gguf", msg)

    def test_an_unrelated_failure_is_left_alone(self):
        self.assertIsNone(self.serve._swap_refused(RuntimeError("500 boom"), "x"))
        self.assertIsNone(self.serve._swap_refused(RuntimeError("409 conflict elsewhere"), "x"))

    def test_the_endpoint_reports_it_rather_than_a_raw_500(self):
        with patch.object(self.serve, "_loaded_model", return_value="loaded-one"):
            out = self.serve._ask_failure(
                RuntimeError("Error code: 409 - Model swap is locked"), "asked-for")

        assert out is not None
        self.assertTrue(out["model_locked"])
        error = out["error"]
        assert isinstance(error, str)
        self.assertIn("loaded-one", error)


class PromptMomentTests(unittest.TestCase):
    """"What is on the current timestamp" has nothing to resolve against unless the prompt says
    which moment the student is at — the model answered that the transcript mentions no
    timestamp, which was true of the prompt it was given."""

    @override
    def setUp(self):
        import serve
        self.serve = serve

    class Backend:
        model_name = "test-model"

        def __init__(self):
            self.prompt: str = ""

        def ask_text(self, prompt: str, system: str | None = None) -> str:
            self.prompt = prompt
            return "- 4:35"

        def ask(self, *_a, **_k) -> str:
            raise AssertionError("the widget path must not run for an answer request")

    def _answer(self, cues, at):
        import tempfile
        root = Path(tempfile.mkdtemp())
        (root / "vid00000000").mkdir()
        (root / "vid00000000" / "transcript.json").write_text(json.dumps(cues))
        backend = self.Backend()
        req = self.serve.Ask(text="", time=at, video="vid00000000", ask="what am I at?")
        with patch.object(self.serve, "DATA", root):
            self.serve._transcript_answer(req, backend, "m")
        return backend.prompt

    def test_the_prompt_names_the_moment_in_clock_time(self):
        prompt = self._answer([{"start": 275, "end": 277, "text": "layoffs"}], 275)

        self.assertIn("4:35", prompt)

    def test_the_passage_carries_timestamps_so_they_can_be_cited(self):
        prompt = self._answer([
            {"start": 270, "end": 272, "text": "before"},
            {"start": 280, "end": 282, "text": "after"},
        ], 275)

        self.assertIn("[4:30] before", prompt)
        self.assertIn("[4:40] after", prompt)

    def test_it_asks_for_one_item_per_line(self):
        prompt = self._answer([{"start": 1, "end": 2, "text": "x"}], 1)

        self.assertIn("own line", prompt)

    def test_clock_formats_minutes_and_seconds(self):
        self.assertEqual(self.serve._clock(275), "4:35")
        self.assertEqual(self.serve._clock(5), "0:05")
        self.assertEqual(self.serve._clock(0), "0:00")
