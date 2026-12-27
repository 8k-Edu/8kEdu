import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load(name: str):
    return json.loads((ROOT / "data" / "evals" / name).read_text())


def test_release_queue_only_names_scored_videos_with_reasons():
    queue = _load("release-queue-v1.json")
    backlog = _load("backlog-v1.json")
    results = {item["vid"]: item for item in backlog["results"]}
    assert queue["rubric_version"] == backlog["rubric_version"]
    assert queue["queue"]
    for item in queue["queue"]:
        if item["status"] == "ready":
            result = results[item["video_id"]]
            assert result["edu_meter"] == item["edu_meter"]
            assert result["tier"] == item["tier"]
            assert result["score"] == item["score"] >= 60
            assert item["dry_run"]["status"] == "dry_run"
            assert item["dry_run"]["link_resolved"] is True
            assert item["dry_run"]["edu_meter"] == item["edu_meter"]
    grouped = {
        "fallbacks": queue["fallbacks"],
        "blocked_backlog": queue["blocked_backlog"],
        "do_not_post": queue["do_not_post"],
    }
    seen = [item["video_id"] for item in queue["queue"]]
    for section, items in grouped.items():
        for item in items:
            assert item["video_id"] in results
            assert item["reasons"]
            seen.append(item["video_id"])
    assert len(seen) == len(set(seen))
    assert set(seen) <= set(results)
