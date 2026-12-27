import json
from pathlib import Path
from typing import Any

from agent import widget_checks
from agent.contracts import Diagnostic


def _spec(widget: str, **params: Any) -> dict[str, Any]:
    defaults: dict[str, dict[str, Any]] = {
        "matrix_mul": {"a": [[1.0, 2.0]], "b": [[3.0], [4.0]]},
        "attention": {"q": [[1.0, 0.0]], "k": [[0.0, 1.0]]},
        "softmax": {"logits": [1.0, 2.0], "temperature": 1.0},
        "function_plot": {
            "expr": "a * Math.sin(x) + b",
            "sliders": [
                {"name": "a", "min": 0.0, "max": 2.0, "value": 1.0},
                {"name": "b", "min": -1.0, "max": 1.0, "value": 0.0},
            ],
        },
        "notebook": {
            "cells": ["print(rate * 2)"],
            "sliders": [{"name": "rate", "min": 1.0, "max": 5.0, "value": 2.0}],
        },
        "spreadsheet": {
            "cells": [["Month", "Sales"], ["Jan", 100], ["Total", "=B2*2"]],
            "features": ["bold", "currency"],
            "highlight": {"row": 1, "col": 1},
        },
    }
    placement = {
        "title": params.pop("title", "Rate scales the result"),
        "explanation": params.pop("explanation",
                                  "The lecture shows how changing the rate scales the output."),
        "time": params.pop("time", 10.0),
        "frame": params.pop("frame", "f_000010.jpg"),
    }
    widget_params = dict(defaults[widget])
    widget_params.update(params)
    return {
        "has_concept": True,
        "widget": widget,
        "title": placement["title"],
        "explanation": placement["explanation"],
        "params": widget_params,
        "time": placement["time"],
        "frame": placement["frame"],
    }


def _codes(diagnostics: list[Diagnostic], severity: str = "error") -> set[str]:
    return {
        str(item.get("code")) for item in diagnostics
        if item.get("severity", "error") == severity
    }


def _transcript() -> list[dict[str, Any]]:
    return [{"start": 0.0, "end": 60.0, "text": "The rate scales the result by two."}]


def test_healthy_notebook_and_bound_slider_pass() -> None:
    spec = _spec("notebook")
    diagnostics = widget_checks.verify_spec(
        spec, index=0, transcript=_transcript(), duration=120.0,
        frames=[{"time": 10.0, "file": "f_000010.jpg"}],
        frame_bytes={"f_000010.jpg": b"bytes"})
    assert _codes(diagnostics) == set()


def test_notebook_cells_using_dark_mode_validate_and_execute() -> None:
    cell = (
        "assert dark_mode is True\n"
        "bg = '#161b22' if dark_mode else '#ffffff'\n"
        "fg = '#e6edf3' if dark_mode else '#1f2328'\n"
        "print(bg, fg)\n"
    )
    spec = _spec("notebook", cells=[cell], sliders=[])
    diagnostics = widget_checks.verify_spec(
        spec, index=0, transcript=_transcript(), run_code=True)
    assert _codes(diagnostics) == set()


def test_notebook_stub_placeholder_and_non_functional_detection() -> None:
    cases = [
        ("def forward_pass(x):\n    pass\nprint(forward_pass(1))", "stub_or_placeholder"),
        ("def score(x):\n    return 0\nprint(score(1))", "stub_or_placeholder"),
        ("def scale(x):\n    print('hi')\nscale(1)", "stub_or_placeholder"),
        ("# TODO: implement the calculation\nprint(1)", "stub_or_placeholder"),
        ("x = 1\nx = 2", "non_functional"),
        ("raise ValueError('boom')\nprint('after')", "non_functional"),
        ("if True:\n  print(1)\n print(2)", "invalid_cell_syntax"),
    ]
    for cells, expected in cases:
        spec = _spec("notebook", cells=[cells], sliders=[])
        diagnostics = widget_checks.verify_spec(
            spec, index=0, transcript=_transcript(), run_code=True)
        assert expected in _codes(diagnostics), (cells, diagnostics)


def test_notebook_unbound_and_overwritten_slider_detection() -> None:
    ignored = _spec(
        "notebook",
        cells=["eggs = 3\nprint(eggs * 2)"],
        sliders=[{"name": "eggs_per_serving", "min": 1, "max": 6, "value": 3}])
    diagnostics = widget_checks.verify_spec(
        ignored, index=0, transcript=_transcript())
    assert "unbound_control" in _codes(diagnostics)
    overwritten = _spec(
        "notebook",
        cells=["rate = 2\nprint(rate * 2)"],
        sliders=[{"name": "rate", "min": 1, "max": 5, "value": 3}])
    diagnostics = widget_checks.verify_spec(
        overwritten, index=0, transcript=_transcript())
    assert "unbound_control" in _codes(diagnostics)
    cancels = _spec(
        "notebook",
        cells=["scaled = rate * 0\nprint(scaled)"],
        sliders=[{"name": "rate", "min": 1, "max": 5, "value": 2}])
    diagnostics = widget_checks.verify_spec(
        cancels, index=0, transcript=_transcript())
    assert "unbound_control" in _codes(diagnostics)


def test_function_plot_valid_constant_nan_missing_x_and_unbound() -> None:
    valid = _spec("function_plot")
    assert _codes(widget_checks.verify_spec(
        valid, index=0, transcript=_transcript())) == set()
    cases = [
        ("5", {"missing_x", "constant_expression", "unbound_control"}),
        ("x - x", {"constant_expression"}),
        ("Math.sqrt(-1) + x", {"non_finite_expression"}),
        ("0 / 0", {"non_finite_expression"}),
        ("a * x", set()),
        ("x + 1", {"unbound_control"}),
        ("x + a - a", {"unbound_control"}),
        ("bogus * x", {"invalid_expr"}),
    ]
    for expr, expected in cases:
        spec = _spec(
            "function_plot", expr=expr,
            sliders=[{"name": "a", "min": 0.0, "max": 2.0, "value": 1.0}])
        diagnostics = widget_checks.verify_spec(
            spec, index=0, transcript=_transcript())
        assert expected <= _codes(diagnostics), (expr, diagnostics)


def test_numeric_widgets_validate_invariants_and_shapes() -> None:
    for widget in ("softmax", "attention", "matrix_mul"):
        spec = _spec(widget)
        diagnostics = widget_checks.verify_spec(
            spec, index=0, transcript=_transcript())
        assert _codes(diagnostics) == set(), (widget, diagnostics)
    softmax_degenerate = _spec("softmax", logits=[1.0, 1.0])
    diagnostics = widget_checks.verify_spec(
        softmax_degenerate, index=0, transcript=_transcript())
    assert "degenerate_values" in _codes(diagnostics, "warning")
    wrong_matrix = _spec("matrix_mul", a=[[1.0, 2.0]], b=[[3.0, 4.0]])
    assert "invalid_matrix" in _codes(widget_checks.verify_spec(
        wrong_matrix, index=0, transcript=_transcript()))


def test_spreadsheet_checks_cells_features_and_formulas() -> None:
    assert _codes(widget_checks.verify_spec(
        _spec("spreadsheet"), index=0, transcript=_transcript())) == set()
    blank = _spec("spreadsheet", cells=[[None, "   "], ["", None]], features=[])
    assert "empty_spreadsheet" in _codes(widget_checks.verify_spec(
        blank, index=0, transcript=_transcript()))
    bad_formula = _spec("spreadsheet", cells=[["A", "=B1+"], ["1", 2]])
    assert "invalid_formula" in _codes(widget_checks.verify_spec(
        bad_formula, index=0, transcript=_transcript()))
    bad_feature = _spec("spreadsheet", features=["teleport"])
    assert "invalid_feature" in _codes(widget_checks.verify_spec(
        bad_feature, index=0, transcript=_transcript()))


def test_placement_timing_frames_and_duration_diagnostics() -> None:
    spec = _spec("softmax", time=500.0)
    diagnostics = widget_checks.verify_spec(
        spec, index=0, duration=100.0, transcript=_transcript(),
        frames=[{"time": 10.0, "file": "f_000010.jpg"}],
        frame_bytes={"f_000010.jpg": b"bytes"})
    assert "timestamp_out_of_range" in _codes(diagnostics)
    mismatch = widget_checks.verify_spec(
        _spec("softmax", time=90.0), index=0, transcript=_transcript(),
        frames=[{"time": 10.0, "file": "f_000010.jpg"}],
        frame_bytes={"f_000010.jpg": b"bytes"})
    assert "timestamp_frame_mismatch" in _codes(mismatch)
    unknown = widget_checks.verify_spec(
        _spec("softmax", frame="nope.jpg"), index=0, transcript=_transcript(),
        frames=[{"time": 10.0, "file": "f_000010.jpg"}],
        frame_bytes={"f_000010.jpg": b"bytes"})
    assert "unknown_frame" in _codes(unknown)
    no_bytes = widget_checks.verify_spec(
        _spec("softmax"), index=0, transcript=_transcript(),
        frames=[{"time": 10.0, "file": "f_000010.jpg"}], frame_bytes={})
    assert "missing_frame_bytes" in _codes(no_bytes)


def test_claim_grounding_and_missing_evidence_helpers() -> None:
    spec = _spec("softmax")
    assert _codes(widget_checks.check_claim_grounding(spec, transcript=[], index=0)) == {
        "claims_need_evidence"}
    grounded = _spec("softmax", title="The rate is 2", explanation="Rate 2 scales it.")
    diagnostics = widget_checks.check_claim_grounding(
        grounded, transcript=[{"start": 0, "end": 60, "text": "rate 2 scales it"}], index=0)
    assert "claim_ungrounded" not in _codes(diagnostics)
    ungrounded = _spec("softmax", title="Result is $1234",
                       explanation="The lecture says $1234.")
    diagnostics = widget_checks.check_claim_grounding(
        ungrounded, transcript=_transcript(), index=0)
    assert "claim_ungrounded" in _codes(diagnostics, "warning")
    assert "claim_ungrounded" in _codes(widget_checks.verify_spec(
        ungrounded, index=0, transcript=_transcript()), "warning")


def test_coverage_checks_report_uncovered_and_zero_coverage() -> None:
    specs = [_spec("softmax", time=10.0), _spec("function_plot", time=120.0)]
    moments = [{"start": 10.0, "end": 20.0, "label": "core", "weight": 3},
               {"start": 300.0, "end": 330.0, "label": "closing", "weight": 2}]
    diagnostics = widget_checks.check_coverage(
        specs, important_moments=moments, duration=400.0)
    codes = _codes(diagnostics, "warning") | _codes(diagnostics)
    assert "uncovered_important_moment" in codes
    zero = widget_checks.check_coverage(
        [_spec("softmax", time=10.0)],
        important_moments=[{"start": 300.0, "end": 330.0, "label": "late", "weight": 3}],
        duration=400.0)
    assert "zero_coverage" in _codes(zero)
    out_of_range = widget_checks.check_coverage(
        [_spec("softmax", time=900.0)], duration=400.0)
    assert "timestamp_out_of_range" in _codes(out_of_range)


def test_committed_sample_concepts_have_no_error_diagnostics() -> None:
    root = Path(__file__).resolve().parent.parent
    sample = root / "data" / "kCc8FmEb1nY"
    specs = json.loads((sample / "concepts.json").read_text())
    frames = json.loads((sample / "frames.json").read_text())
    transcript = json.loads((sample / "transcript.json").read_text())
    duration = float(frames[-1]["time"]) * 120 / 119
    available = [row["file"] for row in frames]
    diagnostics = widget_checks.verify_specs(
        specs, duration=duration, frames=frames, frame_bytes=available,
        transcript=transcript)
    assert _codes(diagnostics) == set()


def test_slider_binding_helper_reports_controls_only() -> None:
    spec = _spec(
        "notebook", cells=["eggs = 3\nprint(eggs)"],
        sliders=[{"name": "eggs_per_serving", "min": 1, "max": 6, "value": 3}])
    diagnostics = widget_checks.check_slider_bindings(spec, index=0)
    assert "unbound_control" in _codes(diagnostics)
