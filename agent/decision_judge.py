"""EDU-METER judge backed by the gemini-decision-2 typed decision model."""
from __future__ import annotations

import json
from typing import Any, cast

from agent import decisions, quality

SCALE = [
    "0 - completely wrong, broken or misleading",
    "1 - mostly wrong with major errors",
    "2 - several notable errors or misleading details",
    "3 - somewhat flawed but partially useful",
    "4 - minor issues only",
    "5 - basically correct and useful",
    "6 - solid, accurate and useful",
    "7 - strong, accurate and genuinely helpful",
    "8 - very strong, accurate and illuminating",
    "9 - excellent, faithful and insightful",
    "10 - exceptional, completely faithful and insightful",
]

USEFULNESS_SCALE = [
    "0 - actively hinders understanding",
    "1 - pure filler, teaches nothing",
    "2 - mostly trivial or unrelated",
    "3 - weak, barely adds insight",
    "4 - serviceable but generic",
    "5 - moderately useful",
    "6 - clearly helps understand the concept",
    "7 - strong intuition and engagement",
    "8 - very effective, better than reading the slide",
    "9 - excellent, makes the concept click",
    "10 - exceptional, far better than reading the slide",
]


def _image_block(frame: bytes) -> dict[str, Any]:
    import base64
    encoded = base64.standard_b64encode(frame).decode()
    return {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{encoded}"}}


class DecisionJudge:
    """Judge protocol implementation using typed decision questions.

    Widget verdicts are scored by gemini-decision-2; key-moment discovery falls back to
    the text judge because the decision model cannot generate timestamped moments.
    """

    def __init__(
        self,
        *,
        client: decisions.DecisionClient | None = None,
        model: str | None = None,
        fallback_judge: Any | None = None,
        moments_model: str | None = None,
    ) -> None:
        self.client = client or decisions.DecisionClient(model=model)
        if model is not None:
            self.client.model = model
        self.models = [self.client.model]
        self.model_name = self.client.model
        self._moments_judge = fallback_judge or quality.OpenCodeJudge(
            model=moments_model or quality.DEFAULT_JUDGE_MODEL,
            fallbacks=list(quality.DEFAULT_FALLBACK_MODELS))

    def widget_verdict(self, prompt: quality.WidgetPrompt, *,
                       force: bool = False) -> quality.WidgetVerdict:
        blocks = [
            "Widget spec:\n"
            + json.dumps(prompt.spec, sort_keys=True, ensure_ascii=False, default=str),
        ]
        time_value = prompt.spec.get("time")
        if isinstance(time_value, (int, float)) and not isinstance(time_value, bool):
            blocks.append(
                f"Widget timestamp: {float(time_value):.1f}s. The transcript window is a "
                "wide excerpt around this moment; discussion that continues afterward "
                "does not by itself mean the widget is premature.")
        if prompt.transcript:
            blocks.append("Transcript around this moment:\n" + prompt.transcript)
        if prompt.notes:
            blocks.append("Notes:\n" + "\n".join(f"- {note}" for note in prompt.notes))
        state: list[dict[str, Any]] = [{"type": "text", "text": "\n\n".join(blocks)}]
        if prompt.frame is not None and len(prompt.frame) > 0:
            state.append(_image_block(prompt.frame))
        questions: dict[str, dict[str, Any]] = {
            "correctness": decisions.score(
                "Score correctness (0-100): mathematically and technically correct, faithful "
                "to the lecture frame and transcript, and runnable as specified. Penalize "
                "premature placement only when the widget clearly arrives before the "
                "supporting claim is taught (continuing discussion afterward is fine), "
                "difficulty mismatch, unintroduced terminology, ungrounded numbers/claims, "
                "and controls that contradict a stated bound.",
                SCALE),
            "usefulness": decisions.score(
                "Score usefulness (0-100): would a learner understand the concept better by "
                "manipulating this widget than by reading the slide? Penalize generic "
                "slider-only monotony, filler or cosmetic controls, duplicates, static "
                "recaps, invented visuals, and explanations that advertise the widget "
                "instead of explaining the concept.",
                USEFULNESS_SCALE),
            "premature": decisions.noul(
                "Does the widget clearly appear before the teacher finished explaining "
                "its supporting claim? The window includes later discussion, so answer "
                "true only when the claim or its key terms are not yet explained by the "
                "widget timestamp.",
                "claim is not yet explained at the widget timestamp",
                "claim is already taught at or before the widget timestamp"),
            "ungrounded": decisions.noul(
                "Does the widget use numbers, terms, visuals or claims not present in the "
                "transcript/frame and not plainly defined?",
                "invents or misstates material", "grounded in the lecture"),
            "difficulty": decisions.noul(
                "Is the widget at a difficulty/vocabulary level mismatched with the "
                "transcript section?",
                "mismatched or unexplained jargon", "matches the section"),
            "dead_control": decisions.noul(
                "Are controls cosmetic, dead, or always-true without meaningful output?"
                , "controls do not meaningfully change the output",
                "controls materially change the output"),
            "monotony": decisions.noul(
                "Is this a repeated generic slider-only layout where the concept could "
                "support richer interaction?",
                "generic repeated slider-only layout", "varied or natural interaction"),
            "meta_copy": decisions.noul(
                "Does the explanation advertise/justify the widget or misattribute the "
                "claim to the teacher?",
                "contains meta/self-justifying or misattributed copy",
                "concept-focused accurate copy"),
            "bounds": decisions.noul(
                "Does any control or output contradict a numeric bound or claim stated in "
                "the video?",
                "contradicts a stated bound/claim", "consistent with the video"),
        }
        answers = self.client.ask(state, questions)
        correctness = int(round(max(0.0, min(100.0,
            (answers["correctness"].expected_level() if "correctness" in answers else 0.0)
            * 10.0))))
        usefulness = int(round(max(0.0, min(100.0,
            (answers["usefulness"].expected_level() if "usefulness" in answers else 0.0)
            * 10.0))))
        c_issues: list[str] = []
        u_issues: list[str] = []
        checks = [
            ("premature", "premature placement", c_issues),
            ("ungrounded", "ungrounded or unexplained material", c_issues),
            ("difficulty", "difficulty or vocabulary mismatch", c_issues),
            ("dead_control", "cosmetic or dead controls", c_issues),
            ("monotony", "control monotony", u_issues),
            ("meta_copy", "widget-advertising or misattributed copy", u_issues),
            ("bounds", "output contradicts a stated bound", c_issues),
        ]
        for name, message, target in checks:
            answer = answers.get(name)
            if answer is not None and answer.noul >= 0.5:
                target.append(f"{message} (p={answer.noul:.2f})")
        usage = self.client.usage[-1] if self.client.usage else {}
        return quality.WidgetVerdict(
            correctness=correctness,
            usefulness=usefulness,
            correctness_issues=c_issues,
            usefulness_issues=u_issues,
            model=self.client.model,
            cached=False,
            usage=usage,
            calls=1,
        )

    def moments_verdict(self, prompt: quality.MomentsPrompt, *,
                        force: bool = False) -> quality.MomentsVerdict:
        return cast(quality.MomentsVerdict,
                    self._moments_judge.moments_verdict(prompt, force=force))
