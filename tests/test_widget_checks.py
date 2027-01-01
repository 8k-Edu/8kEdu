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
        "flashcard": {
            "front": "The lecture explains the rate.",
            "back": "Changing the rate scales the output.",
        },
        "conjugation": {
            "lemma": "hablar",
            "language": "Spanish",
            "headword": "hablar (presente)",
            "forms": [
                {"label": "yo", "form": "hablo"},
                {"label": "tú", "form": "hablas"},
            ],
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
    return [
        {"start": 0.0, "end": 4.0, "text": "The lecture explains the rate."},
        {"start": 4.2, "end": 7.0,
         "text": "Changing the rate scales the result and output by two."},
        {"start": 20.0, "end": 24.0, "text": "Later we cover another idea."},
    ]


def test_healthy_notebook_and_bound_slider_pass() -> None:
    spec = _spec("notebook")
    diagnostics = widget_checks.verify_spec(
        spec, index=0, transcript=_transcript(), duration=120.0,
        frames=[{"time": 10.0, "file": "f_000010.jpg"}],
        frame_bytes={"f_000010.jpg": b"bytes"})
    assert _codes(diagnostics) == set()


def test_notebook_cells_using_dark_mode_validate_and_execute() -> None:
    cell = (
        "bg = '#161b22' if dark_mode else '#ffffff'\n"
        "fg = '#e6edf3' if dark_mode else '#1f2328'\n"
        "print(bg, fg)\n"
        "display_html('<button style=\"color:' + fg + '\" onclick=\"this.textContent=\\'ok\\'\">click</button>')\n"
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


def test_flashcard_and_conjugation_checks_semantics() -> None:
    good_flashcard = _spec("flashcard", cloze="rate")
    assert _codes(widget_checks.verify_spec(
        good_flashcard, index=0, transcript=_transcript())) == set()
    bad_flashcard = _spec("flashcard", cloze="missing")
    assert "cloze_not_in_front" in _codes(widget_checks.verify_spec(
        bad_flashcard, index=0, transcript=_transcript()))

    good_conjugation = _spec("conjugation")
    assert _codes(widget_checks.verify_spec(
        good_conjugation, index=0, transcript=_transcript())) == set()
    duplicate_form = _spec("conjugation", forms=[
        {"label": "yo", "form": "hablo"}, {"label": "yo", "form": "hablo"}])
    assert "duplicate_form_label" in _codes(widget_checks.verify_spec(
        duplicate_form, index=0, transcript=_transcript()))
    empty_label = _spec("conjugation", forms=[{"label": "  ", "form": "hablo"}])
    assert "empty_form_label" in _codes(widget_checks.verify_spec(
        empty_label, index=0, transcript=_transcript()))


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
    assert _codes(diagnostics) == set(), diagnostics


def test_slider_binding_helper_reports_controls_only() -> None:
    spec = _spec(
        "notebook", cells=["eggs = 3\nprint(eggs)"],
        sliders=[{"name": "eggs_per_serving", "min": 1, "max": 6, "value": 3}])
    diagnostics = widget_checks.check_slider_bindings(spec, index=0)
    assert "unbound_control" in _codes(diagnostics)


def test_teach_timing_rejects_zero_mid_cue_and_premature_widgets() -> None:
    at_zero = _spec("softmax", time=0.0)
    diagnostics = widget_checks.verify_spec(
        at_zero, index=0, transcript=_transcript())
    assert "widget_before_taught" in _codes(diagnostics)

    mid_cue_transcript = [
        {"start": 0.0, "end": 6.0, "text": "The lecture explains changing the rate."},
        {"start": 12.0, "end": 30.0, "text": "The rate scales the result and output."},
    ]
    mid_cue = _spec("softmax", time=20.0)
    diagnostics = widget_checks.check_teach_timing(
        mid_cue, 0, transcript=mid_cue_transcript)
    assert _codes(diagnostics) == {"widget_before_taught"}
    assert diagnostics[0]["evidence"]["reason"] == "inside_supporting_cue"

    explained_later = [
        {"start": 16.0, "end": 35.0,
         "text": "The lecture shows changing the rate scales the result and output."}]
    premature = _spec("softmax", time=10.0)
    diagnostics = widget_checks.verify_spec(
        premature, index=0, transcript=explained_later)
    assert "widget_before_taught" in _codes(diagnostics)
    timing = widget_checks.check_teach_timing(
        premature, 0, transcript=explained_later)
    assert timing[0]["evidence"]["completion_time"] == 35.0
    assert timing[0]["evidence"]["settle_s"] == widget_checks.TEACH_SETTLE_S
    assert widget_checks.teach_completion_time(premature, explained_later) == 35.0
    assert widget_checks.teach_completion_time(premature, None) is None
    assert widget_checks.teach_completion_time(premature, []) is None


def test_teach_timing_accepts_widget_after_settle_and_silent_without_transcript() -> None:
    explained = [
        {"start": 16.0, "end": 35.0,
         "text": "The lecture shows changing the rate scales the result and output."}]
    after_taught = _spec("softmax", time=40.0)
    assert widget_checks.check_teach_timing(
        after_taught, 0, transcript=explained) == []
    settled = _spec("softmax", time=36.0)
    diagnostics = widget_checks.check_teach_timing(
        settled, 0, transcript=explained)
    assert "widget_before_taught" in _codes(diagnostics)
    at_zero = _spec("softmax", time=0.0)
    assert "widget_before_taught" in _codes(widget_checks.check_teach_timing(
        at_zero, 0, transcript=None))
    assert "widget_before_taught" in _codes(widget_checks.check_teach_timing(
        at_zero, 0, transcript=[]))
    no_transcript_later = _spec("softmax", time=40.0)
    assert widget_checks.check_teach_timing(no_transcript_later, 0, transcript=None) == []
    assert widget_checks.check_teach_timing(no_transcript_later, 0, transcript=[]) == []
    invalid_time = _spec("softmax", time="soon")
    assert widget_checks.check_teach_timing(
        invalid_time, 0, transcript=explained) == []


def test_notebook_slider_must_change_printed_or_plotted_output() -> None:
    spec = _spec(
        "notebook",
        cells=["live_out = live * 2\nunused = dead * 2\nprint(live_out)"],
        sliders=[
            {"name": "live", "min": 1.0, "max": 4.0, "value": 2.0},
            {"name": "dead", "min": 1.0, "max": 5.0, "value": 3.0},
        ])
    diagnostics = widget_checks.verify_spec(
        spec, index=0, transcript=_transcript())
    unbound = [item for item in diagnostics if item.get("code") == "unbound_control"]
    assert [item.get("control") for item in unbound] == ["dead"]
    assert "printed or plotted output" in str(unbound[0].get("message"))


def test_multicell_notebook_requires_matching_cell_titles() -> None:
    cells = ["value = 2\nprint(value)", "print(value * 3)"]
    missing = _spec("notebook", cells=cells, sliders=[])
    assert "missing_cell_titles" in _codes(widget_checks.verify_spec(
        missing, index=0, transcript=_transcript()))
    mismatched = _spec("notebook", cells=cells, cell_titles=["Only one"], sliders=[])
    assert "missing_cell_titles" in _codes(widget_checks.verify_spec(
        mismatched, index=0, transcript=_transcript()))
    blank = _spec("notebook", cells=cells, cell_titles=["Set value", "  "], sliders=[])
    assert "missing_cell_titles" in _codes(widget_checks.verify_spec(
        blank, index=0, transcript=_transcript()))
    titled = _spec(
        "notebook", cells=cells, cell_titles=["Set value", "Scale value"], sliders=[])
    assert "missing_cell_titles" not in _codes(widget_checks.verify_spec(
        titled, index=0, transcript=_transcript()))
    single = _spec("notebook", cells=["print(1)"], sliders=[])
    assert "missing_cell_titles" not in _codes(widget_checks.verify_spec(
        single, index=0, transcript=_transcript()))


def _dimension_drop_spec(time_value: float, *, title: str) -> dict[str, Any]:
    return _spec(
        "notebook",
        title=title,
        explanation=("Slice the trailing embedding dimension with dims_to_keep."),
        time=time_value,
        cells=[
            "import numpy as np\n"
            "def reduce(x):\n"
            "    return x[..., :dims_to_keep]\n"
            "print(reduce(np.arange(24).reshape(2, 4, 3)))",
        ],
        cell_titles=["Drop dimension"],
        sliders=[{"name": "dims_to_keep", "min": 1, "max": 3, "value": 2}],
    )


def test_semantic_duplicate_detection_flags_restated_widgets() -> None:
    first = _dimension_drop_spec(0.0, title="Dropping the Last Dimension")
    second = _dimension_drop_spec(10.0, title="Dropping the Last Dimension")
    assert widget_checks.spec_similarity(first, second) >= 0.9
    assert widget_checks.specs_are_duplicates(first, second)
    near = _dimension_drop_spec(
        10.0, title="Dropping Trailing Dimension by Slicing")
    near["params"]["cells"] = [
        "import numpy as np\n"
        "def reduce(x):\n"
        "    return x[..., :dims_to_keep]  # keep dims\n"
        "print(reduce(np.arange(24).reshape(2, 4, 3)))",
    ]
    assert widget_checks.specs_are_duplicates(first, near)
    distinct_sine = _spec(
        "function_plot", expr="a * Math.sin(x)",
        title="Sine wave amplitude",
        explanation="Amplitude stretches the sine oscillation.",
        sliders=[{"name": "a", "min": 0.0, "max": 2.0, "value": 1.0}])
    distinct_quad = _spec(
        "function_plot", expr="a * x * x + b",
        title="Quadratic curve shape",
        explanation="Bias shifts the parabola upward.",
        sliders=[
            {"name": "a", "min": 0.0, "max": 2.0, "value": 1.0},
            {"name": "b", "min": -1.0, "max": 1.0, "value": 0.0},
        ])
    assert not widget_checks.specs_are_duplicates(distinct_sine, distinct_quad)
    assert 0.0 <= widget_checks.spec_similarity(distinct_sine, distinct_quad) < 0.65
    softmax = _spec("softmax", title="Softmax Temperature",
                    explanation="Cooling logits sharpens the probability distribution.")
    attention = _spec("attention", title="Attention Scores",
                      explanation="Query key dot products weight the values.")
    assert not widget_checks.specs_are_duplicates(softmax, attention)


def test_find_duplicate_specs_reports_one_diagnostic_per_later_duplicate() -> None:
    first = _dimension_drop_spec(0.0, title="Dropping the Last Dimension")
    second = _dimension_drop_spec(10.0, title="Dropping the Last Dimension")
    distinct = _spec(
        "function_plot", expr="a * x + b", title="Linear transform",
        explanation="Slope and intercept define a straight line.")
    third = _dimension_drop_spec(20.0, title="Dropping the Last Dimension")
    diagnostics = widget_checks.find_duplicate_specs([first, second, distinct, third])
    assert [item.get("widget_index") for item in diagnostics] == [1, 3]
    assert [item["evidence"]["duplicate_of"] for item in diagnostics] == [0, 0]
    assert all(item.get("code") == "duplicate_widget" for item in diagnostics)
    assert all(item.get("severity") == "error" for item in diagnostics)
    assert all(0.0 <= item["evidence"]["similarity"] <= 1.0 for item in diagnostics)


def test_unintroduced_jargon_and_controls_are_rejected() -> None:
    transcript = [
        {"start": 0.0, "end": 40.0,
         "text": "The teacher explains spreading measurements and the lower limit."},
    ]
    bad = _spec(
        "notebook",
        title="Gaussian packet spread",
        explanation="A Gaussian wavepacket obeys a quantum floor.",
        cells=["print(sigma_x * 2)"],
        sliders=[{"name": "sigma_x", "min": 1.0, "max": 3.0, "value": 2.0}],
        time=50.0,
        frame="f_000050.jpg")
    codes = _codes(widget_checks.verify_spec(
        bad, index=0, transcript=transcript, run_code=False))
    assert "unintroduced_term" in codes
    assert "unexplained_control" in codes
    grounded = _spec(
        "notebook",
        title="Measurement spread",
        explanation="The teacher explains spreading measurements and the lower limit.",
        cells=["print(measurement_spread * 2)"],
        sliders=[{"name": "measurement_spread", "min": 1.0, "max": 3.0, "value": 2.0}],
        time=50.0,
        frame="f_000050.jpg")
    grounded_codes = _codes(widget_checks.verify_spec(
        grounded, index=0, transcript=transcript, run_code=False))
    assert "unintroduced_term" not in grounded_codes
    assert "unexplained_control" not in grounded_codes


def test_static_second_notebook_cell_is_rejected() -> None:
    spec = _spec(
        "notebook",
        title="Rate plot",
        explanation="Show how changing the rate scales the result.",
        cells=["print(rate * 2)", "print('that is the summary')"],
        cell_titles=["Interactive output", "Static summary"],
        sliders=[{"name": "rate", "min": 1.0, "max": 5.0, "value": 2.0}])
    codes = _codes(widget_checks.verify_spec(
        spec, index=0, transcript=_transcript()))
    assert "noninteractive_cell" in codes

    no_output = _spec(
        "notebook",
        title="Rate plot",
        explanation="Show how changing the rate scales the result.",
        cells=["setup = rate * 2", "print(setup)"],
        cell_titles=["Setup variables", "Print the result"],
        sliders=[{"name": "rate", "min": 1.0, "max": 5.0, "value": 2.0}])
    assert "cell_without_output" in _codes(widget_checks.verify_spec(
        no_output, index=0, transcript=_transcript()))


def test_notebook_interactive_html_output_passes_and_static_fails() -> None:
    interactive_cell = (
        "fg = '#e6edf3' if dark_mode else '#1f2328'\n"
        "display_html('<canvas id=\"c\"></canvas><input type=\"range\" style=\"color:' + fg + '\" oninput=\"draw(this.value)\"><script>function draw(v){}</script>')"
    )
    interactive = _spec(
        "notebook",
        title="Rate canvas",
        explanation="Show how the rate changes the result.",
        cells=[interactive_cell],
        sliders=[])
    diagnostics = widget_checks.verify_spec(
        interactive, index=0, transcript=_transcript(), run_code=True)
    assert _codes(diagnostics) == set()
    assert widget_checks.notebook_interaction_style(interactive) == "html-sliders"

    static_html = _spec(
        "notebook",
        title="Rate summary",
        explanation="Show how the rate changes the result.",
        cells=["display_html('<div>just a static summary</div>')"],
        sliders=[])
    assert "noninteractive_html" in _codes(widget_checks.verify_spec(
        static_html, index=0, transcript=_transcript(), run_code=True))

    static_python = _spec(
        "notebook",
        title="Rate print",
        explanation="Show how the rate changes the result.",
        cells=["print('the result is two')"],
        sliders=[])
    assert "not_interactive" in _codes(widget_checks.verify_spec(
        static_python, index=0, transcript=_transcript(), run_code=True))


def test_explanation_copy_and_dark_mode_checks() -> None:
    meta = _spec("softmax", title="Softmax",
                 explanation="This self-contained interactive lets the learner drag values, which no static slide can show.")
    codes = _codes(widget_checks.verify_spec(meta, index=0, transcript=_transcript(), run_code=False))
    assert "meta_explanation" in codes

    misattributed = _spec("softmax", title="Softmax",
                          explanation="The teacher is arguing that the uncertainty principle is a limit.")
    assert "misattributed_explanation" in _codes(widget_checks.verify_spec(
        misattributed, index=0, transcript=_transcript(), run_code=False))

    third_person = _spec(
        "softmax", title="Softmax",
        explanation="A runnable notebook lets students apply the row operations.")
    assert "third_person_copy" in _codes(widget_checks.verify_spec(
        third_person, index=0, transcript=_transcript(), run_code=False))
    second_person = _spec(
        "softmax", title="Softmax",
        explanation="A runnable notebook lets you apply the row operations.")
    assert "third_person_copy" not in _codes(widget_checks.verify_spec(
        second_person, index=0, transcript=_transcript(), run_code=False))

    dark_cell = "display_html('<input type=\"range\"><button onclick=\"this.textContent=1\">go</button>')"
    dark_only = _spec(
        "notebook",
        title="Rate demo",
        explanation="Show how the rate changes the result.",
        cells=[dark_cell],
        sliders=[])
    assert "missing_dark_mode" in _codes(widget_checks.verify_spec(
        dark_only, index=0, transcript=_transcript(), run_code=True))

    adaptive_cell = (
        "fg = '#e6edf3' if dark_mode else '#1f2328'\n"
        "display_html('<input style=\"color:' + fg + '\" type=\"range\"><button onclick=\"this.textContent=1\">go</button>')"
    )
    adaptive = _spec(
        "notebook",
        title="Rate demo",
        explanation="Show how the rate changes the result.",
        cells=[adaptive_cell],
        sliders=[])
    assert "missing_dark_mode" not in _codes(widget_checks.verify_spec(
        adaptive, index=0, transcript=_transcript(), run_code=True))
