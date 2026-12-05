"""The extension captures frames out of the learner's own player, so the server never sees a
canonical keyframe for them. The load-bearing behaviour is therefore the cache key: if an
arbitrary float timestamp became its own key, every learner would pay for their own inference
and the shared-cache economics would invert."""
import base64
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from typing import override
from unittest.mock import patch

from fastapi.responses import JSONResponse
from PIL import Image

import serve
from agent import widget_store


def payload(result: object) -> dict[str, object]:
    assert isinstance(result, dict), result
    return {str(key): value for key, value in result.items()}


def refusal(result: object) -> JSONResponse:
    assert isinstance(result, JSONResponse), result
    return result


SPEC = ('{"has_concept":true,"widget":"softmax","title":"Softmax",'
        '"explanation":"Normalize logits","params":{"logits":[1,2]}}')
VIDEO = "kCc8FmEb1nY"


def a_capture(width=640, height=360) -> str:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), "white").save(buf, format="JPEG")
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


class FakeBackend:
    def __init__(self, raw=SPEC):
        self.raw = raw
        self.calls = 0

    def ask(self, _frame, _context, **_kwargs):
        self.calls += 1
        return self.raw


class CaptureTestCase(unittest.TestCase):
    @override
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.events = []
        serve._lru.clear()
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(serve._lru.clear)

    @contextlib.contextmanager
    def _serving(self, backend, frame=None):
        with contextlib.ExitStack() as stack:
            for p in (
                patch.object(serve, "backend", backend),
                patch.object(serve, "_db", None),
                patch.object(serve, "DATA", self.root),
                patch.object(widget_store, "DATA", self.root),
                patch.object(serve, "nearest_frame", return_value=frame),
                patch.object(serve, "_genre_for", return_value="general"),
                patch.object(serve, "_fire_event", self.events.append),
                patch.object(serve, "_owner_for", return_value="auth-alice"),
                patch.dict(serve.info, {"model": "test-model"}),
            ):
                stack.enter_context(p)
            yield

    def _capture(self, time_s, backend, frame=None, **kwargs) -> dict[str, object]:
        with self._serving(backend, frame=frame):
            req = serve.FrameAsk(video=VIDEO, time=time_s, image=a_capture(),
                                 text="the language model head", **kwargs)
            return payload(serve.make_frame_widget(req, authorization="Bearer t"))


class MomentCacheTests(CaptureTestCase):
    def test_two_learners_at_the_same_moment_pay_for_one_inference(self):
        backend = FakeBackend()

        first = self._capture(3537.0, backend)
        second = self._capture(3539.4, backend)

        self.assertEqual(backend.calls, 1)
        self.assertTrue(second["cached"])
        self.assertEqual(first["widget"], second["widget"])

    def test_moments_further_apart_than_the_grid_are_generated_separately(self):
        backend = FakeBackend()

        self._capture(3537.0, backend)
        self._capture(3537.0 + serve.CAPTURE_GRID_S * 2, backend)

        self.assertEqual(backend.calls, 2)

    def test_a_processed_video_keys_on_its_own_keyframe(self):
        """Sharing a key with /api/region is what puts an extension widget on the same
        timeline as the pipeline's own concepts."""
        frame = {"file": "f_003540.jpg", "time": 3540.0}

        with patch.object(serve, "nearest_frame", return_value=frame):
            self.assertEqual(serve._moment_key(VIDEO, 3537.0), "f_003540.jpg")
            self.assertEqual(serve._moment_key(VIDEO, 3543.2), "f_003540.jpg")

    def test_an_unprocessed_video_quantizes_onto_the_sampling_floor(self):
        with patch.object(serve, "nearest_frame", return_value=None):
            self.assertEqual(serve._moment_key(VIDEO, 3537.0),
                             serve._moment_key(VIDEO, 3539.4))


class CapturePersistenceTests(CaptureTestCase):
    def test_a_capture_is_saved_and_marked_as_extension_made(self):
        result = self._capture(3537.0, FakeBackend())

        self.assertEqual(result["widget"], "softmax")
        self.assertTrue(result["saved"])
        self.assertEqual(result["source"], "extension")
        with patch.object(widget_store, "DATA", self.root):
            self.assertEqual(len(widget_store.load(VIDEO)), 1)

    def test_a_video_id_that_is_not_youtube_never_reaches_the_filesystem(self):
        backend = FakeBackend()
        with self._serving(backend):
            req = serve.FrameAsk(video="../../etc", time=1.0, image=a_capture())
            result = serve.make_frame_widget(req, authorization=None)

        self.assertEqual(refusal(result).status_code, 400)
        self.assertEqual(backend.calls, 0)

    def test_an_unreadable_capture_is_refused_before_inference(self):
        backend = FakeBackend()
        with self._serving(backend):
            req = serve.FrameAsk(video=VIDEO, time=1.0, image="not base64 at all")
            result = serve.make_frame_widget(req, authorization=None)

        self.assertEqual(refusal(result).status_code, 400)
        self.assertEqual(backend.calls, 0)


class RegionTests(CaptureTestCase):
    def test_a_degenerate_box_falls_back_to_the_whole_frame(self):
        img = Image.new("RGB", (640, 360), "white")
        req = serve.FrameAsk(video=VIDEO, time=1.0, image="x", x=0.5, y=0.5, w=0.0, h=0.0)

        crop, box = serve._capture_region(img, req)

        self.assertEqual(box, "")
        self.assertEqual(crop.size, (640, 360))

    def test_a_small_selection_is_upscaled_so_the_model_can_read_it(self):
        img = Image.new("RGB", (640, 360), "white")
        req = serve.FrameAsk(video=VIDEO, time=1.0, image="x", x=0.1, y=0.1, w=0.1, h=0.1)

        crop, box = serve._capture_region(img, req)

        self.assertGreaterEqual(crop.width, serve.CAPTURE_MIN_PX)
        self.assertTrue(box)

    def test_a_region_and_a_whole_frame_at_one_moment_are_different_widgets(self):
        backend = FakeBackend()

        self._capture(3537.0, backend)
        self._capture(3537.0, backend, x=0.1, y=0.1, w=0.3, h=0.3)

        self.assertEqual(backend.calls, 2)


class TranscriptTests(CaptureTestCase):
    def _post(self, video, cues) -> dict[str, object]:
        with patch.object(serve, "DATA", self.root):
            return payload(serve.put_transcript(serve.TranscriptPost(video=video, cues=cues)))

    def test_cues_from_a_learner_are_stored_for_an_unprocessed_video(self):
        result = self._post(VIDEO, [{"start": 1.5, "end": 4.0, "text": "hello"}])

        self.assertTrue(result["stored"])
        stored = json.loads((self.root / VIDEO / "transcript.json").read_text())
        self.assertEqual(stored[0]["text"], "hello")

    def test_a_pipeline_transcript_is_never_replaced(self):
        (self.root / VIDEO).mkdir(parents=True)
        (self.root / VIDEO / "transcript.json").write_text('[{"start":0,"end":1,"text":"real"}]')

        result = self._post(VIDEO, [{"start": 0, "text": "impostor"}])

        self.assertFalse(result["stored"])
        stored = json.loads((self.root / VIDEO / "transcript.json").read_text())
        self.assertEqual(stored[0]["text"], "real")

    def test_malformed_cues_are_dropped_rather_than_failing_the_batch(self):
        result = self._post(VIDEO, [{"start": "nope"}, {"text": ""},
                                    {"start": 2.0, "text": "kept"}])

        self.assertEqual(result["cues"], 1)
