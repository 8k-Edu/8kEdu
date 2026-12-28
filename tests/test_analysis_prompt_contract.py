import analyze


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
    assert "materially change the printed or plotted output" in prompt
    assert "duplicates or restates an existing widget" in prompt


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
