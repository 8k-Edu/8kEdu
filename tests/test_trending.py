import json
from datetime import datetime, timezone
from pathlib import Path

from agent import trending


def _line(vid="aaaaaaaaaaa", title="Calculus Explained", channel="Math Channel",
          date="20261226", ts="1798243200", views="12000", duration="600",
          categories='["Education"]'):
    return "\t".join([vid, date, ts, views, duration, channel, title, categories])


def test_parse_output_reads_all_fields_and_skips_bad_lines():
    text = "\n".join([_line(), "warning line", _line(vid="short", title="Bad")])
    rows = trending.parse_output(text, query="math", category="math")
    assert len(rows) == 1
    row = rows[0]
    assert row["vid"] == "aaaaaaaaaaa"
    assert row["title"] == "Calculus Explained"
    assert row["channel"] == "Math Channel"
    assert row["views"] == 12000
    assert row["duration_s"] == 600.0
    assert row["categories"] == ("Education",)


def test_candidate_filters_recency_views_duration_and_category():
    now = datetime(2026, 12, 27, tzinfo=timezone.utc)
    base = {"vid": "aaaaaaaaaaa", "title": "Calculus Explained", "channel": "C",
            "category": "math", "query": "math", "upload_date": "20261226",
            "timestamp": now.timestamp() - 24 * 3600, "views": 12000,
            "duration_s": 600.0, "categories": ("Education",)}
    assert trending.candidate_from_row(base, now, days=7, min_views=1000,
                                       min_duration=180, max_duration=1800) is not None
    old = {**base, "timestamp": now.timestamp() - 8 * 24 * 3600}
    assert trending.candidate_from_row(old, now, days=7, min_views=1000,
                                       min_duration=180, max_duration=1800) is None
    low = {**base, "views": 10}
    assert trending.candidate_from_row(low, now, days=7, min_views=1000,
                                       min_duration=180, max_duration=1800) is None
    short = {**base, "duration_s": 90.0}
    assert trending.candidate_from_row(short, now, days=7, min_views=1000,
                                       min_duration=180, max_duration=1800) is None
    news = {**base, "categories": ("News & Politics",)}
    assert trending.candidate_from_row(news, now, days=7, min_views=1000,
                                       min_duration=180, max_duration=1800) is None


def test_select_ranks_by_view_velocity_and_requires_captions():
    now = datetime(2026, 12, 27, tzinfo=timezone.utc)
    recent = int(now.timestamp() - 10 * 3600)
    older = int(now.timestamp() - 50 * 3600)
    rows = {
        "math": "\n".join([
            _line(vid="mathhigh001", title="Geometry Explained", ts=str(recent), views="100000"),
            _line(vid="mathold0001", title="Algebra Explained", ts=str(older), views="50000"),
        ]),
        "computer_science": "\n".join([
            _line(vid="cshigh00001", title="Algorithms Explained", ts=str(recent), views="50000"),
            _line(vid="nocaption01", title="Neural Network Explained", ts=str(recent), views="90000"),
            _line(vid="newstitle01", title="Algorithms News Explained", ts=str(recent), views="90000"),
        ]),
    }

    def runner(cmd, timeout):
        url = cmd[-1]
        return rows["computer_science"] if "computer+science" in url or "algorithms" in url else rows["math"]

    categories = {
        "math": ("geometry",),
        "computer_science": ("algorithms", "neural network"),
    }
    manifest = trending.select(now=now, days=7, count=3, per_query_limit=5,
                               min_views=1000, exclude={"mathold0001"},
                               categories=categories, max_workers=1,
                               runner=runner, caption_checker=lambda vid: vid != "nocaption01")
    vids = [item["vid"] for item in manifest["candidates"]]
    assert vids == ["mathhigh001", "cshigh00001"]
    assert manifest["candidates"][0]["views_per_hour"] > manifest["candidates"][1]["views_per_hour"]
    assert manifest["method"] == "youtube-search-this-week-view-velocity"
    assert manifest["filters"]["ranking"] == "view_count / age_hours since upload"


def test_excluded_ids_walks_training_and_candidate_manifests(tmp_path: Path):
    path = tmp_path / "m.json"
    path.write_text(json.dumps({"results": [{"vid": "abcdefghijk"}],
                                "candidates": [{"vid": "klmnopqrstu", "title": "t"}]}))
    assert trending.excluded_ids([path]) == {"abcdefghijk", "klmnopqrstu"}


def test_caption_check_uses_vtt_presence(tmp_path: Path, monkeypatch):
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        target = Path(cmd[cmd.index("-o") + 1].split("%(id)s")[0])
        (target / "vid12345678.en.vtt").write_text("WEBVTT")
        return None

    monkeypatch.setattr(trending.subprocess, "run", fake_run)
    assert trending.has_english_captions("vid12345678", yt_dlp=("yt-dlp",))
    assert any("--write-auto-subs" in cmd for cmd in calls)
