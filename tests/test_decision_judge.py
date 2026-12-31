from collections.abc import Mapping
from typing import Any, cast

from agent import decision_judge, decisions, quality


class FakeClient:
    model = "gemini-decision-2"
    usage = [{"input_tokens": 10}]
    available = True

    def __init__(self, answers: Mapping[str, Mapping[str, Any]]) -> None:
        self._answers = answers
        self.questions: dict[str, Any] = {}

    def ask(self, state: Any, questions: Mapping[str, Mapping[str, Any]], **kwargs: Any):
        self.questions = dict(questions)
        return {name: decisions.DecisionAnswer(
            kind=str(raw.get("type") or ""), raw=raw)
            for name, raw in self._answers.items()}


class FakeMoments:
    def moments_verdict(self, prompt: quality.MomentsPrompt, *, force: bool = False):
        return quality.MomentsVerdict(
            moments=[quality.Moment(start=1.0, end=2.0, label="m")],
            model="moments-model", calls=0)


def _prompt() -> quality.WidgetPrompt:
    return quality.WidgetPrompt(
        spec={"widget": "notebook", "title": "t", "explanation": "e", "params": {}},
        transcript="teacher explains the claim",
        frame=b"",
        notes=("SECTION DIFFICULTY: intro",),
    )


def test_decision_judge_maps_probabilities_to_verdict_and_issues():
    client = FakeClient({
        "correctness": {"type": "score", "probabilities": {"5": 0.5, "7": 0.5}},
        "usefulness": {"type": "score", "probabilities": {"4": 0.5, "6": 0.5}},
        "ungrounded": {"type": "noul", "noul": 0.2},
        "premature": {"type": "noul", "noul": 0.7},
        "bounds": {"type": "noul", "noul": 0.2},
        "monotony": {"type": "noul", "noul": 0.9},
    })
    judge = decision_judge.DecisionJudge(
        client=cast(Any, client), fallback_judge=FakeMoments())
    verdict = judge.widget_verdict(_prompt(), force=True)
    assert verdict.correctness == 60
    assert verdict.usefulness == 50
    assert verdict.model == "gemini-decision-2"
    assert any("premature" in issue for issue in verdict.correctness_issues)
    assert not any("bound" in issue for issue in verdict.correctness_issues)
    assert any("monotony" in issue for issue in verdict.usefulness_issues)
    assert verdict.calls == 1
    assert "correctness" in client.questions
    assert "ungrounded" in client.questions


def test_decision_judge_delegates_key_moments():
    judge = decision_judge.DecisionJudge(
        client=cast(Any, FakeClient({})), fallback_judge=FakeMoments())
    result = judge.moments_verdict(
        quality.MomentsPrompt(transcript="t", duration=10.0), force=True)
    assert result.moments[0].label == "m"
    assert result.model == "moments-model"
