import json
from pathlib import Path

import pytest

from agent import quality

ROOT = Path(__file__).resolve().parent.parent
EVALS = ROOT / "data" / "evals"


def _load(name: str):
    return json.loads((EVALS / name).read_text())


def test_fixture_matches_current_rubric_and_prompts():
    fixture = _load("calibration-v1.json")
    assert fixture["rubric_version"] == quality.RUBRIC_VERSION
    assert fixture["weights"] == quality.WEIGHTS
    assert fixture["judge_prompt_version"] == quality.JUDGE_PROMPT_VERSION
    assert fixture["key_moment_prompt_version"] == quality.KEY_MOMENT_PROMPT_VERSION
    assert quality.judge_models()[0] == fixture["judge_model"]
    assert len(fixture["videos"]) == 10
    assert sum(1 for item in fixture["videos"] if item["verdict"] == "good") == 5
    assert sum(1 for item in fixture["videos"] if item["verdict"] == "bad") == 5


def test_dev_sample_manifest_is_within_range():
    fixture = _load("calibration-v1.json")
    dev_ids = fixture["dev_sample_ids"]
    assert 12 <= len(dev_ids) <= 20
    assert len(dev_ids) == len(set(dev_ids))
    calibration_ids = {item["vid"] for item in fixture["videos"]}
    assert calibration_ids <= set(dev_ids)
    manifest = quality._read_manifest_ids(EVALS / "dev-set.json")
    assert manifest == dev_ids


def test_backlog_calibration_verdicts_match_fixture():
    fixture = _load("calibration-v1.json")
    backlog = _load("backlog-v1.json")
    assert backlog["rubric_version"] == fixture["rubric_version"]
    results = {item["vid"]: item for item in backlog["results"]}
    for expected in fixture["videos"]:
        vid = expected["vid"]
        result = results[vid]
        assert result["status"] == "ok"
        assert result["rubric_version"] == fixture["rubric_version"]
        metrics = expected["expected"]
        score = quality._weighted_total(result["subscores"])
        assert score == metrics["score"] == result["score"]
        hard_fail = bool(result["evidence"].get("hard_fail"))
        assert hard_fail == metrics["hard_fail"]
        assert result["subscores"] == metrics["subscores"]
        meter, tier = quality.meter_for(score, hard_fail)
        assert meter == metrics["edu_meter"] == result["edu_meter"]
        assert tier == metrics["tier"] == result["tier"]
        assert metrics["min_score"] <= score <= metrics["max_score"]
        if expected["verdict"] == "good":
            assert not hard_fail and tier in {"S", "A", "B", "C"}
        else:
            assert tier == "F" or hard_fail


@pytest.mark.parametrize("vid", [
    "HLEEwG3dNcg", "qg4PchTECck", "1HKrqlZmYwM", "_1b-0Vlmfa4", "HXJx8j7JpKY",
])
def test_bad_examples_do_not_grade_as_good(vid: str):
    fixture = _load("calibration-v1.json")
    item = next(entry for entry in fixture["videos"] if entry["vid"] == vid)
    assert item["verdict"] == "bad"
    assert item["expected"]["tier"] == "F"
