"""The bug these cover: the assistant answered questions by grepping the cues for the words
the student typed, and the one server path that did call a model sent only the cues within
35 seconds of the playhead. "Summarize this video" therefore matched nothing on the video page, and
on the server summarized about a minute of an eight-minute lecture — confidently, with no
sign that the rest had never been read.

So: a question must reach the model, it must carry the whole transcript, and a request that
asks for an answer must never be handed a widget or a keyframe error instead.
"""
import unittest
from typing import TypedDict, cast
from unittest.mock import patch

import serve


class WidgetReply(TypedDict, total=False):
    grounded: str
    answer: str
    error: str
    need_transcript: bool
    widget: str


class TextBackend:
    """A backend that can answer prose, and records what it was asked."""

    def __init__(self, reply="an answer"):
        self.reply = reply
        self.prompts = []

    def ask_text(self, prompt, system=""):
        self.prompts.append(prompt)
        return self.reply

    def ask(self, *_a, **_k):  # a widget backend too, so the widget path stays reachable
        raise AssertionError("the widget path must not run for an answer request")


class FrameOnlyBackend:
    """An engine with no ask_text — a vision-only route the student may have selected."""

    def ask(self, *_a, **_k):
        raise AssertionError("not reached")


CUES: list[serve._Cue] = (
    [{"start": 0.0, "end": 5.0, "text": "Today we begin with the Euler identity."}]
    + [{"start": float(t), "end": float(t + 5), "text": f"filler line at {t}"}
       for t in range(10, 400, 10)]
    + [{"start": 400.0, "end": 405.0, "text": "And that is why the proof closes."}]
)


def ask_for(question, at=215.0, answer=True):
    return serve.Ask(text="", time=at, ask=question, video="vid123", answer=answer)


def widget_body(out: object) -> WidgetReply:
    """make_widget returns a plain dict on the happy path and a JSONResponse on refusals."""
    assert isinstance(out, dict)
    return cast(WidgetReply, out)


class TranscriptLines(unittest.TestCase):
    def test_carries_the_whole_lecture_not_a_window(self):
        """The regression itself: a cue 215 seconds from the playhead must still be sent."""
        lines = serve._transcript_lines(CUES, 215.0)
        self.assertIn("Euler identity", lines)        # at 0:00, 215s away
        self.assertIn("the proof closes", lines)      # at 6:40, 185s away

    def test_marks_where_the_student_is(self):
        """Without the marker, 'what is he saying now' has nothing to resolve against once
        the window is gone."""
        lines = serve._transcript_lines(CUES, 215.0)
        self.assertIn("the student is here, at 3:35", lines)
        before, after = lines.split("the student is here")[0], lines.split("the student is here")[1]
        self.assertIn("Euler identity", before)
        self.assertIn("the proof closes", after)

    def test_a_lecture_over_budget_is_centred_on_the_playhead(self):
        long_cues: list[serve._Cue] = [
            {"start": float(t), "end": float(t + 2), "text": "x" * 200}
            for t in range(0, 4000, 2)
        ]
        lines = serve._transcript_lines(long_cues, 2000.0)
        self.assertLessEqual(len(lines), serve.TRANSCRIPT_BUDGET + 600)
        self.assertIn("the student is here, at 33:20", lines)


class AnswerRequests(unittest.TestCase):
    def test_answers_from_the_transcript_even_when_keyframes_exist(self):
        """An ingested lecture has frames, so without the flag the widget path would reply to
        'summarize this' with a slider."""
        backend = TextBackend("- first point\n- second point")
        frame = {"file": "f.jpg", "t_s": 215.0}
        with patch.object(serve, "_ensure_transcript", return_value=CUES), \
             patch.object(serve, "nearest_frame", return_value=frame), \
             patch.object(serve, "backend", backend), \
             patch.dict(serve.info, {"model": "test-model"}, clear=False):
            out = widget_body(serve.make_widget(ask_for("summarize this video")))
        self.assertEqual(out["grounded"], "transcript")
        self.assertIn("first point", out["answer"])
        self.assertIn("Euler identity", backend.prompts[0])

    def test_an_engine_that_cannot_answer_says_so_by_name(self):
        with patch.object(serve, "_ensure_transcript", return_value=CUES), \
             patch.object(serve, "nearest_frame", return_value={"file": "f.jpg"}), \
             patch.object(serve, "backend", FrameOnlyBackend()), \
             patch.dict(serve.info, {"model": "vision-only"}, clear=False):
            out = widget_body(serve.make_widget(ask_for("summarize this video")))
        self.assertIn("vision-only", out["error"])
        self.assertNotIn("answer", out)

    def test_no_transcript_asks_for_one_rather_than_blaming_keyframes(self):
        with patch.object(serve, "_ensure_transcript", return_value=[]), \
             patch.object(serve, "nearest_frame", return_value={"file": "f.jpg"}), \
             patch.object(serve, "backend", TextBackend()), \
             patch.dict(serve.info, {"model": "test-model"}, clear=False):
            out = widget_body(serve.make_widget(ask_for("summarize this video")))
        self.assertTrue(out["need_transcript"])
        self.assertNotIn("keyframe", out["error"])

    def test_a_refused_grabber_is_reported_not_blamed_on_keyframes(self):
        """An older panel sends no answer flag, so the question takes the no-keyframe path."""
        def refused(video):
            serve._transcript_miss[video] = "the transcript service refused our key"
            return []
        with patch.object(serve, "_ensure_transcript", side_effect=refused), \
             patch.object(serve, "nearest_frame", return_value=None), \
             patch.object(serve, "backend", TextBackend()), \
             patch.dict(serve.info, {"model": "test-model"}, clear=False):
            out = widget_body(serve.make_widget(serve.Ask(text="", video="KfODG5REyss", time=240, ask="what is this about?")))
        serve._transcript_miss.clear()
        self.assertIn("refused our key", out["error"])
        self.assertNotIn("keyframe", out["error"])

    def test_a_passage_still_builds_a_widget(self):
        """answer defaults off, so selecting a passage is untouched by any of this."""
        self.assertFalse(serve.Ask(text="some passage", time=1.0).answer)


if __name__ == "__main__":
    unittest.main()
