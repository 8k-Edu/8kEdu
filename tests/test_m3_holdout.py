import json
from pathlib import Path

import pytest

from agent import quality

ROOT = Path(__file__).resolve().parent.parent
EVALS = ROOT / "data" / "evals"
CANDIDATE_FIELDS = (
    "vid", "title", "channel", "category", "url", "duration_s",
    "transcript_cues", "frame_count", "frame_bytes_available",
)


def _load(name: str):
    return json.loads((EVALS / name).read_text())


@pytest.fixture(scope="module")
def calibration():
    return _load("calibration-v1.json")


@pytest.fixture(scope="module")
def cohort():
    return _load("m3-candidates-v1.json")


@pytest.fixture(scope="module")
def backlog():
    return _load("backlog-v1.json")


def test_frozen_training_fixtures_keep_their_shape(calibration, backlog):
    assert len(calibration["videos"]) == 10
    assert sum(item["verdict"] == "good" for item in calibration["videos"]) == 5
    assert sum(item["verdict"] == "bad" for item in calibration["videos"]) == 5
    assert 12 <= len(calibration["dev_sample_ids"]) <= 20
    assert _load("dev-set.json")["video_ids"] == calibration["dev_sample_ids"]
    assert len(backlog["results"]) == 23
    assert {result["status"] for result in backlog["results"]} == {"ok"}


def test_candidate_cohort_is_ten_fresh_videos(cohort):
    candidates = cohort["candidates"]
    assert len(candidates) == 10
    assert len({candidate["vid"] for candidate in candidates}) == 10


def test_candidates_are_disjoint_from_training_and_calibration(cohort, calibration):
    training = set(cohort["training_set_ids"])
    candidate_ids = {candidate["vid"] for candidate in cohort["candidates"]}
    calibration_ids = {item["vid"] for item in calibration["videos"]}
    assert len(training) == 23
    assert not candidate_ids & training
    assert not candidate_ids & calibration_ids
    assert calibration_ids <= training


@pytest.mark.parametrize("field", CANDIDATE_FIELDS)
def test_candidate_entries_carry_required_fields(cohort, field):
    for candidate in cohort["candidates"]:
        assert field in candidate
        assert candidate[field] not in (None, "")


def test_candidate_readiness_values_are_positive(cohort):
    for candidate in cohort["candidates"]:
        assert candidate["duration_s"] > 0
        assert candidate["transcript_cues"] > 0
        assert candidate["frame_count"] > 0
        assert 0 < candidate["frame_bytes_available"] <= candidate["frame_count"]
        assert candidate["url"] == f"https://www.youtube.com/watch?v={candidate['vid']}"
        assert candidate["category"] in {"math", "compsci"}


def test_known_calibration_extremes_still_match_backlog(calibration, backlog):
    results = {result["vid"]: result for result in backlog["results"]}
    top = next(item for item in calibration["videos"] if item["vid"] == "kCc8FmEb1nY")
    assert top["verdict"] == "good"
    assert (top["expected"]["score"], top["expected"]["edu_meter"],
            top["expected"]["tier"]) == (83, "7K", "A")
    assert results["kCc8FmEb1nY"]["score"] == 83
    assert results["kCc8FmEb1nY"]["edu_meter"] == "7K"
    assert results["kCc8FmEb1nY"]["tier"] == "A"

    for vid in ("HLEEwG3dNcg", "qg4PchTECck", "1HKrqlZmYwM", "_1b-0Vlmfa4"):
        item = next(entry for entry in calibration["videos"] if entry["vid"] == vid)
        result = results[vid]
        assert item["verdict"] == "bad"
        assert item["expected"]["tier"] == "F"
        assert result["subscores"] == item["expected"]["subscores"]
        assert quality._weighted_total(result["subscores"]) == result["score"]
        assert quality.meter_for(result["score"], bool(result["evidence"]["hard_fail"])) \
            == (result["edu_meter"], result["tier"])
        assert result["edu_meter"] == item["expected"]["edu_meter"]
        assert result["tier"] == item["expected"]["tier"]
