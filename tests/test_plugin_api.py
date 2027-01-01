"""docs/plugin-api/ is the shared contract for concept specs and widget plugins. These keep it
honest: the committed sample lecture must satisfy it, its built-in kinds must be the ones
analyze.py accepts, and specs analyze.valid() rejects must fail the schema too."""
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

import analyze
from agent import widgets

ROOT = Path(__file__).resolve().parent.parent
API = ROOT / "docs" / "plugin-api"
CONCEPT = Draft202012Validator(json.loads((API / "concept.schema.json").read_text()))
MANIFEST = Draft202012Validator(json.loads((API / "manifest.schema.json").read_text()))


def test_schemas_are_valid_json_schema():
    Draft202012Validator.check_schema(CONCEPT.schema)
    Draft202012Validator.check_schema(MANIFEST.schema)


def test_every_sample_concept_matches_the_schema():
    concepts = json.loads((ROOT / "data" / "kCc8FmEb1nY" / "concepts.json").read_text())
    assert len(concepts) > 50
    for c in concepts:
        errors = [e.message for e in CONCEPT.iter_errors(c)]
        assert not errors, (c.get("time"), errors)


def test_builtin_kinds_match_what_analyze_accepts():
    schema = CONCEPT.schema
    assert isinstance(schema, dict)
    enum = schema["$defs"]["builtinKind"]["enum"]
    assert [kind.value for kind in widgets.WIDGETS] == enum
    assert set(enum) == analyze.ALLOWED


def test_every_builtin_widget_has_a_matching_schema_rule():
    schema = CONCEPT.schema
    assert isinstance(schema, dict)
    rules = {
        rule["if"]["properties"]["widget"]["const"]: rule["then"]["properties"]["params"]
        for rule in schema["allOf"]
    }
    assert set(rules) == {kind.value for kind in widgets.WIDGETS}
    for kind, widget in widgets.WIDGETS.items():
        assert widget.kind == kind
        assert rules[kind.value] == widget.schema


def test_registry_drives_the_prompt_and_response_schema():
    kinds = [*(kind.value for kind in widgets.WIDGETS), "none"]
    assert analyze.CONCEPT_SCHEMA["properties"]["widget"]["enum"] == kinds
    assert f'"widget": "{"|".join(kinds)}",' in analyze.SYSTEM
    for kind, widget in widgets.WIDGETS.items():
        assert f"- {kind}: {widget.prompt}" in analyze.SYSTEM


BAD = [
    {"has_concept": True, "widget": "softmax", "params": {"logits": [1]}},
    {"has_concept": True, "widget": "softmax", "params": {}},
    {"has_concept": True, "widget": "matrix_mul", "params": {"a": [[1, 2]]}},
    {"has_concept": True, "widget": "attention", "params": {"q": [[1]], "k": "nope"}},
    {"has_concept": True, "widget": "function_plot", "params": {"expr": "   "}},
    {"has_concept": True, "widget": "notebook", "params": {"cells": []}},
    {"has_concept": True, "widget": "spreadsheet", "params": {"cells": [[]]}},
    {"has_concept": True, "widget": "flashcard", "params": {"front": "Only a front"}},
    {"has_concept": True, "widget": "conjugation", "params": {
        "lemma": "hablar", "language": "Spanish", "headword": "hablar", "forms": []}},
    {"has_concept": False, "widget": "softmax", "params": {"logits": [1, 2]}},
]


@pytest.mark.parametrize("spec", BAD)
def test_specs_analyze_rejects_fail_the_schema_too(spec):
    assert not analyze.valid(spec)
    assert not CONCEPT.is_valid(spec)


def test_plugin_kinds_pass_the_schema_but_not_the_pipeline():
    example = json.loads((API / "example" / "concept.json").read_text())
    assert CONCEPT.is_valid(example)
    assert example["widget"] not in analyze.ALLOWED
    assert not CONCEPT.is_valid({**example, "widget": "Not A Kind"})


def test_example_manifest_matches_and_cannot_shadow_a_builtin():
    manifest = json.loads((API / "example" / "manifest.json").read_text())
    assert MANIFEST.is_valid(manifest)
    for entry in manifest["widgets"]:
        assert (API / "example" / entry["entry"]).is_file()
    shadow = {**manifest, "widgets": [{"kind": "softmax", "entry": "bars.html"}]}
    assert not MANIFEST.is_valid(shadow)
