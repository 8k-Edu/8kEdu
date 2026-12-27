from datetime import datetime, timezone
from typing import Any, cast

from catalog import api


def test_card_query_carries_latest_edu_meter():
    assert "edu_meter" in api.CARD
    assert "video_evals" in api.CARD
    assert "ev.tier as edu_meter_tier" in api.CARD


def test_quality_eval_returns_public_shape(monkeypatch):
    monkeypatch.setattr(api, "_query", lambda *a, **k: {
        "vid": "fNk_zzaMoSs", "rubric_version": "edu-meter-v1", "score": 84,
        "edu_meter": "7K", "tier": "A",
        "subscores": {"correctness": 85, "interactivity": 80, "usefulness": 83, "coverage": 72},
        "important_moments": [{"start": 0, "end": 60, "label": "Vectors", "weight": 2, "covered": True}],
        "widgets": {"total": 10, "valid": 9, "types": {"function_plot": 4}},
        "strengths": ["grounded widgets"], "issues": ["coverage gap"],
        "judge_model": "glm-5.3-flash",
        "created_at": datetime(2026, 12, 26, 12, 0, tzinfo=timezone.utc),
    })
    out = cast(dict[str, Any], api.quality_eval("fNk_zzaMoSs"))
    assert out["ok"] is True
    assert out["edu_meter"] == "7K" and out["tier"] == "A"
    assert out["subscores"]["correctness"] == 85
    assert out["weights"] == {"correctness": 40, "interactivity": 20, "usefulness": 25, "coverage": 15}
    assert out["scored_at"] == "2026-12-26T12:00:00+00:00"
    assert out["important_moments"][0]["covered"] is True
    assert out["judge_model"] == "glm-5.3-flash"


def test_quality_eval_unscored_and_bad_ids_are_404(monkeypatch):
    monkeypatch.setattr(api, "_query", lambda *a, **k: None)
    missing = api.quality_eval("kCc8FmEb1nY")
    assert getattr(missing, "status_code", None) == 404
    bad = api.quality_eval("../etc")
    assert getattr(bad, "status_code", None) == 404


def test_quality_eval_store_failure_is_503(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("db down")
    monkeypatch.setattr(api, "_query", boom)
    out = api.quality_eval("kCc8FmEb1nY")
    assert getattr(out, "status_code", None) == 503
