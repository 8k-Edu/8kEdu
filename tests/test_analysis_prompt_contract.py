import analyze
from agent import widgets
from agent.contracts import WidgetKind


def test_notebook_schema_includes_cell_titles():
    cell_titles = analyze.CONCEPT_SCHEMA["properties"]["params"]["properties"]["cell_titles"]
    assert cell_titles["type"] == "array"
    assert cell_titles["items"] == {"type": "string"}
    assert cell_titles.get("description")


def test_system_prompt_requires_post_teach_placement_and_quality_rules():
    prompt = analyze.SYSTEM
    assert "PLACEMENT" in prompt
    assert "never at 0s" in prompt
    assert "AFTER the teacher has finished" in prompt
    assert "cell_titles" in prompt
    assert "materially change what the learner sees" in prompt
    assert "duplicates or restates an existing widget" in prompt
    assert "display_html" in prompt
    assert "generic interactive-notebook template" in prompt


def test_genre_lens_composition_keeps_base_contract():
    composed = analyze.compose_system("finance")
    assert "GENRE LENS (finance)" in composed
    assert "never at 0s" in composed
    assert "cell_titles" in composed


def test_transcript_window_excludes_future_cues():
    cues = [
        {"start": 25.0, "text": "early context"},
        {"start": 50.0, "text": "at the moment"},
        {"start": 55.0, "text": "future explanation"},
        {"start": 80.0, "text": "much later"},
    ]
    window = analyze.transcript_window(cues, 50.0, radius=30.0)
    assert "early context" in window
    assert "at the moment" in window
    assert "future explanation" not in window
    assert "much later" not in window


def test_prompt_tunes_difficulty_terminology_and_notebook_cells() -> None:
    system = analyze.compose_system("general")
    assert analyze.PROMPT_VERSION == "analysis-prompt-v8"
    assert "second person" in system
    assert "lets students apply" in system
    assert "lets you apply" in system
    assert "AUDIENCE & DIFFICULTY" in system
    assert "VISUAL RECREATION" in system
    assert "generic interactive-notebook template" in system
    assert "given the idea/statement from the video" in system
    assert "never a static recap" in system
    assert "Design the interaction yourself" in system
    assert "display_html" in system
    assert "theme-aware" in system
    assert "do not assert \"the teacher is" in system
    assert "Respect the video's claim bounds" in system
    cues = [{"start": 0.0, "end": 30.0,
             "text": "Imagine a simple ball. Nothing fancy, just everyday motion."}]
    label, guide = analyze.section_difficulty(cues, 25.0, duration=300.0)
    assert label == "intro"
    assert "beginner" in guide
    advanced_cues = [{"start": 0.0, "end": 30.0,
                      "text": "The operator eigenvalue equation and tensor amplitude derivation yield a polynomial."}]
    label2, _ = analyze.section_difficulty(advanced_cues, 25.0, duration=60.0)
    assert label2 == "advanced"


def test_notebook_prompt_is_generic_not_a_control_menu() -> None:
    prompt = widgets.WIDGETS[WidgetKind.NOTEBOOK].prompt
    assert "slider" not in prompt.lower()
    assert "display_html" in prompt
    assert "Design the interaction yourself" in prompt
    assert "given the idea/statement from the video" in prompt
    assert "1-2 cell" in prompt or "1–2 cell" in prompt
