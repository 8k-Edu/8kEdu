import json
from typing import Any, cast

from agent import widget_checks, widget_verification
from agent.widget_verification import (
    IssueCode,
    Severity,
    VerificationResult,
    WidgetVerifier,
    _script_blocks,
)

CHAPTER = "Teacher: the output is exactly twice the rate you choose."
PROPOSAL = "Let the learner drag the rate and watch the output double."


class FakeBackend:
    def __init__(self, payload: Any = None, *, error: Exception | None = None) -> None:
        self.payload: Any = {"issues": []} if payload is None else payload
        self.error = error
        self.prompts: list[str] = []
        self.schemas: list[Any] = []

    def complete_json(self, prompt: str, system: str | None = None, **kwargs: Any) -> str:
        self.prompts.append(prompt)
        self.schemas.append(kwargs.get("schema"))
        if self.error is not None:
            raise self.error
        if isinstance(self.payload, str):
            return self.payload
        return json.dumps(self.payload)


def _notebook(
    cells: list[str], sliders: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    params: dict[str, Any] = {
        "cells": cells,
        "cell_titles": [f"Cell {index}" for index in range(len(cells))],
    }
    if sliders is not None:
        params["sliders"] = sliders
    return {
        "has_concept": True,
        "widget": "notebook",
        "title": "Double the rate",
        "explanation": "The output is twice the rate.",
        "params": params,
    }


def _rate_slider(low: float = 1.0, high: float = 5.0, value: float = 2.0) -> list[dict[str, Any]]:
    return [{"name": "rate", "min": low, "max": high, "value": value}]


def _issues(result: VerificationResult) -> list[tuple[str, Severity]]:
    return [(issue.code, issue.severity) for issue in result.issues]


def test_clean_notebook_passes_and_runs_min_mid_max_scenarios() -> None:
    backend = FakeBackend()
    spec = _notebook(["out = rate * 2\nprint(out)"], _rate_slider())

    result = WidgetVerifier().verify(spec, CHAPTER, PROPOSAL, backend)

    assert result.passed
    assert result.model_checked
    assert result.issues == []
    by_name = {run.name: run for run in result.scenarios}
    assert {"baseline", "rate=min", "rate=mid", "rate=max"} <= set(by_name)
    assert by_name["baseline"].overrides == {}
    assert by_name["rate=min"].overrides == {"rate": 1.0}
    assert by_name["rate=mid"].overrides == {"rate": 3.0}
    assert by_name["rate=max"].overrides == {"rate": 5.0}
    assert by_name["baseline"].stdout.strip() == "4.0"
    assert by_name["rate=max"].stdout.strip() == "10.0"
    prompt = backend.prompts[0]
    assert CHAPTER in prompt
    assert PROPOSAL in prompt
    assert "print(out)" in prompt
    assert "scenario rate=max" in prompt
    assert "variables: out=4.0" in prompt
    assert "rate in [1, 5] default 2" in prompt
    assert backend.schemas[0]["additionalProperties"] is False
    assert backend.schemas[0]["required"] == ["issues"]


def test_runtime_error_in_one_scenario_is_captured_without_model_help() -> None:
    backend = FakeBackend({"issues": []})
    spec = _notebook(["print(1 / (rate - 1))"], _rate_slider())

    result = WidgetVerifier().verify(spec, CHAPTER, PROPOSAL, backend)

    assert not result.passed
    runtime = [issue for issue in result.issues if issue.code == IssueCode.RUNTIME_ERROR]
    assert len(runtime) == 1
    assert runtime[0].scenario == "rate=min"
    assert "ZeroDivisionError" in runtime[0].message
    by_name = {run.name: run for run in result.scenarios}
    assert by_name["baseline"].error is None
    assert by_name["rate=min"].error is not None


def test_model_issues_for_wrong_claim_bounds_and_negative_zero_are_errors() -> None:
    backend = FakeBackend({"issues": [
        {"code": "claim_not_implemented", "severity": "error",
         "message": "Copy claims the output doubles but the cell prints rate + 2.",
         "scenario": "baseline"},
        {"code": "wrong_bounds", "severity": "error",
         "message": "Slider min is 1.0 while the claim allows 0; the widget cannot show 0."},
        {"code": "formatting", "severity": "error",
         "message": "Claimed 0.0 prints as -0.0 at rate=min."},
    ]})
    spec = _notebook(["print(rate + 2)"], _rate_slider())

    result = WidgetVerifier().verify(spec, CHAPTER, PROPOSAL, backend)

    assert not result.passed
    assert {issue.code for issue in result.issues} == {
        "claim_not_implemented", "wrong_bounds", "formatting"}
    assert result.repair_issues()[0].startswith("claim_not_implemented: ")
    assert "(scenario: baseline)" in result.repair_issues()[0]


def test_non_finite_and_negative_zero_output_is_not_rejected_by_default() -> None:
    backend = FakeBackend({"issues": []})
    spec = _notebook(["print(float('nan'), float('inf'), -0.0)"], _rate_slider())

    result = WidgetVerifier().verify(spec, CHAPTER, PROPOSAL, backend)

    assert result.passed
    stdout = result.scenarios[0].stdout
    assert "nan" in stdout
    assert "inf" in stdout
    assert "-0.0" in stdout


def test_model_authored_assertions_run_against_the_notebook_namespace() -> None:
    spec = _notebook(["out = rate * 2\nprint(out)"], _rate_slider())

    failing = FakeBackend({"issues": [], "assertions": ["out == rate * 3"]})
    failed = WidgetVerifier().verify(spec, CHAPTER, PROPOSAL, failing)

    assert not failed.passed
    assertion_issues = [
        issue for issue in failed.issues if issue.code == IssueCode.ASSERTION_FAILED]
    assert assertion_issues
    assert assertion_issues[0].scenario is not None
    assert "out == rate * 3" in assertion_issues[0].message
    assert "assertions" in failing.prompts[0]

    passing = FakeBackend({"issues": [], "assertions": ["abs(out - rate * 2) < 1e-9"]})
    clean = WidgetVerifier().verify(spec, CHAPTER, PROPOSAL, passing)

    assert clean.passed
    assert any(run.assertions for run in clean.scenarios)
    assert all(outcome.ok for run in clean.scenarios for outcome in run.assertions)


def test_plotted_figures_are_captured_per_scenario() -> None:
    cell = (
        "import matplotlib.pyplot as plt\n"
        "fig, ax = plt.subplots()\n"
        "ax.plot([0.0, rate], [0.0, rate * 2])\n"
        "plt.show()"
    )
    backend = FakeBackend({"issues": []})

    result = WidgetVerifier().verify(_notebook([cell], _rate_slider()), CHAPTER, PROPOSAL, backend)

    assert result.passed
    assert all(run.figure_count == 1 for run in result.scenarios)
    assert len({tuple(run.figures) for run in result.scenarios}) > 1
    assert "figures=1" in backend.prompts[0]


def test_scenario_matrix_covers_control_extremes_and_combinations() -> None:
    sliders = widget_checks.normalize_sliders({"sliders": [
        {"name": "a", "min": 1.0, "max": 3.0, "value": 2.0},
        {"name": "b", "min": 0.0, "max": 4.0, "value": 1.0},
    ]})

    matrix = WidgetVerifier().scenario_matrix(sliders)

    assert matrix["baseline"] == {}
    assert matrix["a=min"] == {"a": 1.0}
    assert matrix["a=mid"] == {"a": 2.0}
    assert matrix["a=max"] == {"a": 3.0}
    assert matrix["b=mid"] == {"b": 2.0}
    assert matrix["all-min"] == {"a": 1.0, "b": 0.0}
    assert matrix["all-max"] == {"a": 3.0, "b": 4.0}
    assert set(matrix["alternating"].values()) == {1.0, 4.0}
    degenerate = widget_checks.normalize_sliders({"sliders": [
        {"name": "c", "min": 2.0, "max": 2.0, "value": 2.0}]})
    assert WidgetVerifier().scenario_matrix(degenerate) == {"baseline": {}}


def test_script_blocks_handles_whitespace_in_closing_tag() -> None:
    assert _script_blocks('<script>alert(1)</script>') == ["alert(1)"]
    assert _script_blocks('<script>alert(1)</script >') == ["alert(1)"]
    assert _script_blocks('<script>alert(1)</script\t data-x>') == ["alert(1)"]
    assert _script_blocks('<script type="module">const a = 1</script>') == ["const a = 1"]


def test_html_notebook_audit_prompt_includes_code_output_and_context(monkeypatch) -> None:
    monkeypatch.setattr(widget_verification.shutil, "which", lambda name: None)
    cell = (
        "display_html('<div id=\"out\">0</div>"
        "<script>document.getElementById(\"out\").textContent = String(rate)</script>')"
    )
    backend = FakeBackend({"issues": []})

    result = WidgetVerifier().verify(_notebook([cell], _rate_slider()), CHAPTER, PROPOSAL, backend)

    prompt = backend.prompts[0]
    assert "display_html" in prompt
    assert "getElementById" in prompt
    assert CHAPTER in prompt
    assert PROPOSAL in prompt
    assert "event handlers" in prompt
    assert "state resets" in prompt
    assert result.passed
    assert result.scenarios[0].html_count == 1
    assert any("node is unavailable" in note for note in result.notes)


def test_non_notebook_widget_gets_a_model_audit_of_its_code() -> None:
    spec: dict[str, Any] = {
        "has_concept": True,
        "widget": "function_plot",
        "title": "Rate scales the wave",
        "explanation": "The rate scales the wave amplitude.",
        "params": {
            "expr": "rate * Math.sin(x)",
            "sliders": [{"name": "rate", "min": 0.0, "max": 2.0, "value": 1.0}],
        },
    }
    backend = FakeBackend({"issues": [{
        "code": "wrong_math", "severity": "error",
        "message": "The claim is a cosine but the expression plots sine.",
    }]})

    result = WidgetVerifier().verify(spec, CHAPTER, PROPOSAL, backend)

    assert not result.passed
    assert result.scenarios == []
    assert result.issues[0].code == "wrong_math"
    prompt = backend.prompts[0]
    assert "rate * Math.sin(x)" in prompt
    assert "initialization" in prompt
    assert "assertions" in prompt


def test_warning_severity_model_issue_does_not_fail_verification() -> None:
    backend = FakeBackend({"issues": [{
        "code": "formatting", "severity": "warning",
        "message": "The printed value rounds to one decimal while the claim shows two.",
    }]})

    result = WidgetVerifier().verify(
        _notebook(["print(rate * 2)"], _rate_slider()), CHAPTER, PROPOSAL, backend)

    assert result.passed
    assert [issue.severity for issue in result.issues] == [Severity.WARNING]
    assert result.repair_issues() == []


class NarrowBackend:
    def __init__(self) -> None:
        self.prompts: list[str] = []

    def complete_json(self, prompt: str, system: str | None = None) -> str:
        self.prompts.append(prompt)
        return json.dumps({"issues": []})


def test_backend_without_schema_keyword_still_gets_audited() -> None:
    backend = NarrowBackend()

    result = WidgetVerifier().verify(
        _notebook(["print(rate * 2)"], _rate_slider()), CHAPTER, PROPOSAL,
        cast(widget_verification.JsonBackend, backend))

    assert result.passed
    assert result.model_checked
    assert backend.prompts


def test_malformed_verifier_output_is_reported_explicitly() -> None:
    spec = _notebook(["print(rate * 2)"], _rate_slider())
    backends = [
        FakeBackend("this is not json"),
        FakeBackend({"issues": "nope"}),
        FakeBackend({"issues": [{"code": "wrong_math", "severity": "error"}]}),
        FakeBackend(error=RuntimeError("model endpoint down")),
    ]

    for backend in backends:
        result = WidgetVerifier().verify(spec, CHAPTER, PROPOSAL, backend)
        assert result.passed
        assert not result.model_checked
        assert _issues(result) == [(IssueCode.VERIFICATION_INCOMPLETE, Severity.WARNING)]
        assert result.notes


def test_run_code_false_skips_execution_and_still_audits_the_source() -> None:
    backend = FakeBackend({"issues": []})
    spec = _notebook(["raise SystemExit('must not run')"], _rate_slider())

    result = WidgetVerifier().verify(spec, CHAPTER, PROPOSAL, backend, run_code=False)

    assert result.passed
    assert result.scenarios == []
    assert any("skipped" in note for note in result.notes)
    assert "raise SystemExit" in backend.prompts[0]


def test_notebook_without_cells_is_an_error_without_a_model_call() -> None:
    backend = FakeBackend()

    result = WidgetVerifier().verify(_notebook([]), CHAPTER, PROPOSAL, backend)

    assert not result.passed
    assert _issues(result) == [(IssueCode.INVALID_SPEC, Severity.ERROR)]
    assert backend.prompts == []
