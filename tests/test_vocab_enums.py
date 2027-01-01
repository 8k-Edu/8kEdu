import json

import analyze
from agent import analysis_pipeline as pipeline
from agent import widgets
from agent import contracts
from agent.contracts import DurationSource, EvalStatus, WidgetKind


def test_genre_members_and_lens_are_exact():
    assert {g.value for g in analyze.Genre} == {
        "ai_stem", "finance", "real_estate", "how_to", "cooking", "fitness",
        "spreadsheet", "general", "auto",
    }
    assert set(analyze.GENRE_PROMPTS) == {
        analyze.Genre.AI_STEM, analyze.Genre.FINANCE, analyze.Genre.REAL_ESTATE,
        analyze.Genre.HOW_TO, analyze.Genre.COOKING, analyze.Genre.FITNESS,
        analyze.Genre.SPREADSHEET,
    }
    assert set(analyze.GENRE_KEYWORDS) == set(analyze.GENRE_PROMPTS)


def test_genre_string_behavior_preserves_cache_keys_and_json():
    assert analyze.compose_system(analyze.Genre.FINANCE) == analyze.compose_system("finance")
    assert analyze.compose_system(analyze.Genre.GENERAL) == analyze.SYSTEM
    assert analyze.compose_system(analyze.Genre.AUTO) == analyze.SYSTEM
    assert analyze.compose_system("not_a_genre") == analyze.SYSTEM
    assert f"|g={analyze.Genre.FINANCE}" == "|g=finance"
    assert json.dumps({"genre": analyze.Genre.FINANCE}) == '{"genre": "finance"}'
    assert analyze.detect_genre([]) is analyze.Genre.GENERAL


def test_difficulty_members_and_note_format():
    assert {d.value for d in analyze.Difficulty} == {"intro", "intermediate", "advanced"}
    assert set(analyze.DIFFICULTY_GUIDES) == set(analyze.Difficulty)
    cues = [{"start": 0.0, "end": 30.0,
             "text": "Imagine a simple ball. Nothing fancy, just everyday motion."}]
    label, guide = analyze.section_difficulty(cues, 25.0, duration=300.0)
    assert label is analyze.Difficulty.INTRO
    assert analyze.difficulty_note(cues, 25.0, duration=300.0) == (
        f"SECTION DIFFICULTY: intro — {guide}")


def test_widget_kind_members_match_registry_and_prompt():
    assert {k.value for k in WidgetKind} == {
        "matrix_mul", "attention", "softmax", "function_plot", "notebook", "spreadsheet",
        "flashcard", "conjugation",
    }
    assert contracts.WIDGET_KINDS == tuple(WidgetKind)
    assert list(widgets.WIDGETS) == [k for k in WidgetKind]
    assert set(analyze.ALLOWED) == set(contracts.WIDGET_KINDS)
    assert analyze.WIDGET_KINDS == "|".join(
        [*(k.value for k in WidgetKind), "none"])


def test_analysis_mode_members_and_resolution(monkeypatch):
    assert {m.value for m in pipeline.AnalysisMode} == {"auto", "staged", "one_shot"}
    assert pipeline.ANALYSIS_MODES == tuple(pipeline.AnalysisMode)
    monkeypatch.delenv("KEDU_ANALYSIS_MODE", raising=False)
    assert pipeline.analysis_mode_from_env() is pipeline.AnalysisMode.AUTO
    monkeypatch.setenv("KEDU_ANALYSIS_MODE", "ONE_SHOT")
    assert pipeline.analysis_mode_from_env() is pipeline.AnalysisMode.ONE_SHOT
    monkeypatch.setenv("KEDU_ANALYSIS_MODE", "bogus")
    assert pipeline.analysis_mode_from_env() is pipeline.AnalysisMode.AUTO


def test_duration_source_members_and_empty_sentinel():
    assert {source.value for source in DurationSource} == {
        "metadata", "transcript", "frames", "chapters", "derived", "",
    }
    assert DurationSource.NONE == ""
    assert not DurationSource.NONE
    assert json.dumps({"duration_source": DurationSource.METADATA}) == (
        '{"duration_source": "metadata"}')


def test_eval_status_members_are_exact():
    assert {status.value for status in EvalStatus} == {
        "ok", "below_minimum", "judge_unavailable", "error", "skipped", "inputs_invalid",
    }
    assert EvalStatus.OK == "ok"


def test_prompt_hash_omits_genre_suffix_identically():
    import serve
    base = serve._prompt_hash("v", "f", "ctx", None, "m")
    assert serve._prompt_hash("v", "f", "ctx", "general", "m") == base
    assert serve._prompt_hash("v", "f", "ctx", "", "m") == base
    assert serve._prompt_hash("v", "f", "ctx", analyze.Genre.GENERAL, "m") == base
    assert serve._prompt_hash("v", "f", "ctx", analyze.Genre.FINANCE, "m") != base


def test_region_hash_omits_genre_suffix_identically():
    import serve
    base = serve._region_hash("v", "f", 0, 0, 100, 100, None, "m")
    assert serve._region_hash("v", "f", 0, 0, 100, 100, "general", "m") == base
    assert serve._region_hash("v", "f", 0, 0, 100, 100, "", "m") == base
    assert serve._region_hash("v", "f", 0, 0, 100, 100, analyze.Genre.FINANCE, "m") != base
