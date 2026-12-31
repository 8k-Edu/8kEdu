import importlib
import pkgutil
from typing import Protocol, cast

import pytest

import analyze
from agent import contracts, subjects, video_meta, widgets
from agent.contracts import Diagnostic, WidgetKind
from agent.subjects import General, resolve
from agent.video_meta import VideoMeta
from agent.widgets.types import BaseWidgetParams

WIDGET_SURFACE = ("KIND", "Params", "SCHEMA", "PROMPT", "validate", "EXAMPLE")


class _WidgetModule(Protocol):
    KIND: str
    Params: type[BaseWidgetParams]
    SCHEMA: dict[str, object]
    PROMPT: str
    EXAMPLE: dict[str, object]

    def validate(self, params: dict[str, object], index: int | None = None) -> list[Diagnostic]: ...


def _widget_modules() -> dict[str, _WidgetModule]:
    found: dict[str, _WidgetModule] = {}
    for info in pkgutil.iter_modules(widgets.__path__):
        if info.name in ("__init__", "types"):
            continue
        module = importlib.import_module(f"agent.widgets.{info.name}")
        found[info.name] = cast(_WidgetModule, module)
    return found


def test_every_widget_module_exposes_the_uniform_surface() -> None:
    modules = _widget_modules()
    assert modules, "no widget modules discovered"
    for name, module in modules.items():
        for attr in WIDGET_SURFACE:
            assert hasattr(module, attr), f"agent.widgets.{name} is missing {attr}"
        assert isinstance(module.KIND, str) and module.KIND == name
        assert isinstance(module.Params, type)
        assert isinstance(module.SCHEMA, dict)
        assert isinstance(module.PROMPT, str) and module.PROMPT.strip()
        assert isinstance(module.EXAMPLE, dict)
        assert callable(module.validate)


def test_subject_surface_modules_expose_declared_names() -> None:
    surfaces = {
        "agent.subjects.types": ("Subject", "SubjectHooks", "Detector"),
        "agent.subjects.general": ("General",),
        "agent.subjects.language": (
            "Card", "CardGenerator", "ClozeBox", "ConjugationRule", "Form", "VocabBudget",
            "ClozeCard", "PatternCard", "SentenceMiningCard", "VocabularyCard",
        ),
    }
    for module_name, names in surfaces.items():
        module = importlib.import_module(module_name)
        for name in names:
            assert hasattr(module, name), f"{module_name} is missing {name}"
    for info in pkgutil.walk_packages(subjects.__path__, prefix="agent.subjects."):
        module = importlib.import_module(info.name)
        declared = getattr(module, "__all__", ())
        missing = [name for name in declared if not hasattr(module, name)]
        assert not missing, f"{info.name} exports missing names: {missing}"


def test_widget_catalog_has_a_single_source_of_truth() -> None:
    modules = _widget_modules()
    live_modules = {
        name: module for name, module in modules.items()
        if isinstance(module.KIND, WidgetKind)
    }
    assert {module.KIND for module in live_modules.values()} == set(WidgetKind)
    assert set(widgets.WIDGETS) == set(WidgetKind) == set(contracts.WIDGET_KINDS)
    assert len(contracts.WIDGET_KINDS) == len(set(contracts.WIDGET_KINDS))
    expected_prompt = "\n".join(
        f"- {kind.value}: {definition.prompt}"
        for kind, definition in widgets.WIDGETS.items()
    )
    assert analyze.WIDGET_PROMPT == expected_prompt
    assert analyze.WIDGET_KINDS == "|".join(
        [*(kind.value for kind in widgets.WIDGETS), "none"])
    assert analyze.WIDGET_KINDS.endswith("|none")


def test_scaffold_widgets_are_inactive_but_ready() -> None:
    modules = _widget_modules()
    scaffolds = sorted(
        name for name, module in modules.items()
        if not isinstance(module.KIND, WidgetKind)
    )
    assert scaffolds == ["conjugation", "flashcard"]
    for name in scaffolds:
        module = modules[name]
        assert module.KIND == name
        for attr in WIDGET_SURFACE:
            assert hasattr(module, attr), f"agent.widgets.{name} is missing {attr}"
        assert name not in {kind.value for kind in WidgetKind}
        assert name not in {kind.value for kind in widgets.WIDGETS}
        assert widgets.get_widget(name) is None
        assert name not in analyze.ALLOWED
        diagnostics = contracts.validate_params(name, module.EXAMPLE, index=0)
        assert any(item.get("code") == "unknown_widget" for item in diagnostics)
        spec = {
            "has_concept": True,
            "widget": name,
            "title": "Scaffold",
            "explanation": "Not active yet",
            "params": module.EXAMPLE,
        }
        assert analyze.valid(spec) is False

    live_kind = WidgetKind.MATRIX_MUL
    live_spec = {
        "has_concept": True,
        "widget": live_kind.value,
        "title": "Live",
        "explanation": "Active widget",
        "params": widgets.WIDGETS[live_kind].example,
    }
    assert analyze.valid(live_spec) is True


def test_subject_registry_defaults_and_register_round_trip(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert resolve(VideoMeta()) is General
    assert resolve(VideoMeta(subject="   ")) is General
    assert resolve(VideoMeta(subject="not_a_subject")) is General
    assert all(isinstance(key, str) for key in subjects.SUBJECTS)
    assert all(key == subject.name for key, subject in subjects.SUBJECTS.items())

    monkeypatch.setattr(subjects, "SUBJECTS", {General.name: General})

    class LanguageSubject:
        name = "language_lesson"

        def system_prompt(self, base: str) -> str:
            return base

    probe = LanguageSubject()
    subjects.register(probe)
    assert resolve(VideoMeta(subject="language_lesson")) is probe


def test_video_meta_round_trips_unknown_keys_and_rejects_wrong_types() -> None:
    raw = {
        "duration": 42.0,
        "title": "Lecture",
        "mystery_blob": {"ids": [1, 2], "flag": True},
        "legacy_source": "upload",
    }
    meta = VideoMeta.from_io(raw)
    assert meta.duration == 42.0
    assert meta.extra == {
        "mystery_blob": {"ids": [1, 2], "flag": True},
        "legacy_source": "upload",
    }
    assert meta.to_io() == raw
    with pytest.raises(video_meta.VideoMetaError):
        VideoMeta.from_io({"duration": "12"})


def test_video_meta_exposes_the_typed_artifact_io_entrypoints() -> None:
    for name in (
        "load_video_meta", "write_video_meta",
        "load_cues", "load_frames", "load_chapters",
    ):
        assert callable(getattr(video_meta, name, None)), f"missing video_meta.{name}"
