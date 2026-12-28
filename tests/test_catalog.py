import json
from datetime import date, datetime
from email.message import Message

import pytest

import transcripts
from catalog import collect, importer, sources


@pytest.fixture
def hackertube(tmp_path):
    root = tmp_path / "hackertube"
    folder = root / "hackertube-data"
    folder.mkdir(parents=True)
    (folder / "taxonomy.json").write_text(json.dumps({"version": 3, "areas": [
        {"id": "math-theory", "name": "Mathematics", "categories": [
            {"id": "pure-mathematics", "name": "Pure mathematics", "description": "algebra"}]}]}))
    videos = [
        {"vid": "fNk_zzaMoSs", "title": "Vectors", "channel": "3Blue1Brown", "score": 25.0,
         "summary": "s", "why_hn": "w", "content_type": "course", "level": "intro",
         "shelf_life": "evergreen", "primary_topic": "linear algebra", "tags": ["vectors"],
         "categories": [{"id": "pure-mathematics"}, {"id": "not-in-taxonomy"}],
         "quote": {"text": "q"}, "hn": {"recommenders": 17}},
        {"vid": "NEWSNEWSNEW", "title": "Launch", "channel": "Co", "score": 3.0,
         "shelf_life": "news", "content_type": "news", "categories": []},
    ]
    (folder / "videos.jsonl").write_text("\n".join(map(json.dumps, videos)))
    (folder / "related.jsonl").write_text(json.dumps(
        {"vid": "fNk_zzaMoSs", "related": [{"vid": "NEWSNEWSNEW", "shared_recommenders": 2}]}))
    (folder / "mentions.jsonl").write_text(json.dumps(
        {"hn_comment_id": 1, "vid": "fNk_zzaMoSs", "author": "a", "month": "2018-12",
         "stance": "strong_rec", "text": "watch [VIDEO]"}))
    (root / "list_meta.json").write_text(json.dumps(
        {"fNk_zzaMoSs": {"duration_s": 592, "views": 12988516, "published": "2016-08-06T00:05:49Z"}}))
    return root


@pytest.fixture
def tristantube(tmp_path):
    folder = tmp_path / "tristantube"
    folder.mkdir()
    (folder / "videos.json").write_text(json.dumps({
        "channels": [
            {"name": "Applied Science", "url": "https://www.youtube.com/channel/UCivA7_KLKWo43tFcCkFvydw",
             "tier": "S", "tag": "S in 2020 too", "blurb": "b"},
            {"name": "Some Maker", "url": "https://www.youtube.com/@somemaker", "tier": "D"}],
        "videos": [["doZ5e4YVdEs", "Fridge", 1385, 375000, 0],
                   ["fNk_zzaMoSs", "Vectors", 592, 13000000, 1],
                   ["ZZZZZZZZZZZ", "Tiny", 0, 0, 1]]}))
    return folder


def test_hackertube_reads_taxonomy_videos_and_enrichment(hackertube):
    cat = sources.read_hackertube(hackertube)
    assert [c["id"] for c in cat.categories] == ["pure-mathematics"]
    vec = next(v for v in cat.videos if v["vid"] == "fNk_zzaMoSs")
    assert (vec["duration_s"], vec["views"]) == (592, 12988516)
    # A category the taxonomy does not define would violate the foreign key.
    assert cat.video_categories == [{"vid": "fNk_zzaMoSs", "category_id": "pure-mathematics", "rank": 0}]
    assert cat.listings[0]["rank"] == 0
    assert "why" not in cat.listings[0] and "summary" not in cat.listings[0]
    assert cat.related[0]["shared"] == 2
    assert cat.mentions[0]["body"] == "watch [VIDEO]"


def test_tristantube_maps_tuple_fields_and_channels(tristantube):
    cat = sources.read_tristantube(tristantube)
    assert [c["id"] for c in cat.channels] == ["tristantube:UCivA7_KLKWo43tFcCkFvydw",
                                               "tristantube:@somemaker"]
    fridge = cat.videos[0]
    assert (fridge["duration_s"], fridge["views"], fridge["channel_name"]) == (1385, 375000, "Applied Science")
    assert cat.videos[2]["duration_s"] is None
    assert cat.listings[1]["channel_id"] == "tristantube:@somemaker"


def test_priorities_put_evergreen_hn_first_and_news_last(hackertube, tristantube):
    ht, tt = sources.read_hackertube(hackertube), sources.read_tristantube(tristantube)
    tiers = {c["id"]: c["tier"] for c in tt.channels}
    views = {v["vid"]: v["views"] for v in tt.videos}
    rows = ht.listings + [{**l, "tier": tiers[l["channel_id"]], "views": views[l["vid"]]}
                          for l in tt.listings]
    p = importer.priorities(rows)
    assert set(p) == {"fNk_zzaMoSs", "NEWSNEWSNEW", "doZ5e4YVdEs", "ZZZZZZZZZZZ"}
    # Listed by both: keeps HackerTube's slot rather than Tristan's D tier.
    assert p["fNk_zzaMoSs"] == 0
    assert p["fNk_zzaMoSs"] < p["doZ5e4YVdEs"] < p["ZZZZZZZZZZZ"] < p["NEWSNEWSNEW"]


@pytest.mark.parametrize("status, outcome", [
    (401, collect.AUTH), (403, collect.AUTH), (502, collect.ABSENT), (404, collect.ABSENT),
    (200, collect.ABSENT), (None, collect.TRANSIENT), (429, collect.TRANSIENT),
    (503, collect.TRANSIENT)])
def test_classify(status, outcome):
    assert collect.classify(status) == outcome


def test_absent_needs_three_different_nights_before_giving_up():
    now, job = datetime(2026, 12, 1, 23), collect.Job("x")
    first = collect.after(job, collect.ABSENT, date(2026, 12, 1), now)
    assert first["state"] == "retry" and first["next_try"] > now
    # A second failure the same night is still one night.
    same = collect.after(collect.Job("x", 1, tuple(first["nights"])), collect.ABSENT, date(2026, 12, 1), now)
    assert same["state"] == "retry" and len(same["nights"]) == 1
    third = collect.after(collect.Job("x", 2, (date(2026, 11, 29), date(2026, 11, 30))),
                          collect.ABSENT, date(2026, 12, 1), now)
    assert third["state"] == "no_captions" and third["next_try"] is None


def test_transient_failures_do_not_count_as_missing_captions():
    out = collect.after(collect.Job("x", 2, (date(2026, 11, 29), date(2026, 11, 30))),
                        collect.TRANSIENT, date(2026, 12, 1), datetime(2026, 12, 1, 23))
    assert out["state"] == "retry" and len(out["nights"]) == 2
    capped = collect.after(collect.Job("x", collect.MAX_ATTEMPTS - 1), collect.TRANSIENT,
                           date(2026, 12, 1), datetime(2026, 12, 1, 23))
    assert capped["state"] == "no_captions"


def test_deadline_rolls_past_midnight():
    assert collect.deadline("01:50", datetime(2026, 12, 1, 21, 30)) == datetime(2026, 12, 2, 1, 50)
    assert collect.deadline("01:50", datetime(2026, 12, 2, 0, 10)) == datetime(2026, 12, 2, 1, 50)


def test_grabber_errors_carry_their_status(monkeypatch):
    import urllib.error

    def refuse(*a, **k):
        raise urllib.error.HTTPError("u", 401, "no", Message(), None)
    monkeypatch.setattr(transcripts.urllib.request, "urlopen", refuse)
    with pytest.raises(transcripts.Unavailable) as e:
        transcripts.fetch("fNk_zzaMoSs")
    assert e.value.status == 401


def test_deadline_never_runs_into_the_blackout():
    # A late start must not roll --until to tomorrow and cross the 03:00 pipeline.
    assert collect.deadline("01:50", datetime(2026, 12, 2, 0, 30)) == datetime(2026, 12, 2, 1, 50)
    assert collect.deadline("04:00", datetime(2026, 12, 1, 22, 0)) == datetime(2026, 12, 2, 1, 50)
    assert collect.in_blackout(datetime(2026, 12, 2, 2, 30))
    assert not collect.in_blackout(datetime(2026, 12, 2, 6, 0))
    assert not collect.in_blackout(datetime(2026, 12, 1, 21, 30))


def test_due_retries_get_a_share_of_every_night():
    out = collect.interleave(list("abcdefghij"), ["R1", "R2", "R3"], every=5)
    assert out == list("abcde") + ["R1"] + list("fghij") + ["R2", "R3"]


def test_tristan_channels_take_turns_within_a_tier():
    rows = [{"source": "tristantube", "vid": f"w{i}", "rank": i, "channel_id": "wordless",
             "tier": "A", "views": 10**8 - i} for i in range(5)]
    rows += [{"source": "tristantube", "vid": f"t{i}", "rank": 10 + i, "channel_id": "talky",
              "tier": "A", "views": 1000 - i} for i in range(5)]
    order = [vid for vid, _ in sorted(importer.priorities(rows).items(), key=lambda kv: kv[1])]
    assert order[:4] == ["w0", "t0", "w1", "t1"]


class _Cursor:
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def execute(self, *a): pass


class _Conn:
    def cursor(self): return _Cursor()
    def commit(self): pass


def _run():
    r = object.__new__(collect.Run)
    r.c, r.lock, r.night = _Conn(), __import__("threading").Lock(), date(2026, 12, 1)
    r.streak, r.absent_streak, r.stop_reason, r.tally = 0, 0, "", {}
    return r


def test_a_run_of_caption_less_videos_does_not_end_the_night():
    r = _run()
    for i in range(20):
        r._record(collect.Job(f"v{i}"), collect.ABSENT, 502, "502", 10, None)
    assert r.stop_reason == ""
    for i in range(collect.ABSENT_BREAKER):
        r._record(collect.Job(f"x{i}"), collect.ABSENT, 502, "502", 10, None)
    assert "refusing the proxy" in r.stop_reason


def test_proxy_failures_in_a_row_end_the_night():
    r = _run()
    for i in range(collect.BREAKER - 1):
        r._record(collect.Job(f"v{i}"), collect.TRANSIENT, None, "timed out", 10, None)
    assert r.stop_reason == ""
    r._record(collect.Job("last"), collect.TRANSIENT, 503, "503", 10, None)
    assert "proxy failures" in r.stop_reason


def test_a_long_transcript_is_sampled_across_its_whole_length():
    from catalog import overview
    cues = [{"text": f"line{i:05d}"} for i in range(20000)]
    text = overview.transcript_text(cues, limit=10_000)
    assert len(text) <= 10_000
    assert "line00000" in text and "line19" in text  # the end is represented, not just the start


def test_an_overview_reply_is_cleaned_or_refused():
    from catalog import overview
    good = overview.parse('```json\n{"summary": "S", "key_points": ["a", "", "b"], '
                          '"topic": "T", "level": "Expert"}\n```')
    assert good == {"summary": "S", "key_points": ["a", "b"], "topic": "T", "level": None}
    assert overview.parse('{"summary": "S", "key_points": []}') is None
    assert overview.parse("I cannot tell from this transcript.") is None


def test_feed_ids_become_filters_and_unknown_ones_do_not():
    from catalog import api
    p = {}
    clause = api._feed_clause("cat:pure-mathematics", p, 0)
    assert clause is not None
    assert "vc.category_id = %(f0)s" in clause
    # Channel ids carry their own colon; only the first one separates the kind.
    assert api._feed_clause("ch:tristantube:UCabc", p, 1) == "ch.id = %(f1)s"
    assert p == {"f0": "pure-mathematics", "f1": "tristantube:UCabc"}
    assert api._feed_clause("nonsense", {}, 0) is None
    assert api._feed_clause("tier:S", {}, 0) is None
    assert api._feed_clause("custom:x", {}, 0) is None


def test_card_reads_overview_metadata_without_hackertube_fallbacks():
    from catalog import api
    for col in ("ov.summary", "ov.key_points", "nullif(ov.topic, '') as topic", "ov.level"):
        assert col in api.CARD
    for col in ("ht.summary", "ht.why", "ht.level", "ht.primary_topic"):
        assert col not in api.CARD
    assert "ht.summary" not in api.MATCHES


def test_explore_has_no_generated_tier_feed_or_ranking():
    from catalog import api
    assert "tier:" not in api.FEEDS
    assert "tier" not in api.KIND_ORDER


def test_channel_avatar_prefers_square_and_normalizes_url():
    from catalog import channels
    thumbs = [
        {"id": "banner_uncropped",
         "url": "https://yt3.googleusercontent.com/banner=w2120-h640-k-c0x00ffffff-no-rj"},
        {"id": "7", "url": "https://yt3.googleusercontent.com/ytc/abc=s900-c-k-c0x00ffffff-no-rj"},
    ]
    assert channels.avatar_url({"thumbnails": thumbs}) == (
        "https://yt3.googleusercontent.com/ytc/abc=s176-c-k-c0x00ffffff-no-rj")
    assert channels.avatar_url({"thumbnails": [
        {"id": "avatar_uncropped", "url": "https://yt3.ggpht.com/ytc/def"}]}) == (
        "https://yt3.ggpht.com/ytc/def=s176-c-k-c0x00ffffff-no-rj")
    assert channels.avatar_url({"thumbnails": [
        {"id": "banner_uncropped", "url": "https://yt3.googleusercontent.com/ytc/banner"}]}) == ""
    assert channels.avatar_url({"thumbnails": [
        {"id": "avatar_uncropped", "url": "http://yt3.googleusercontent.com/ytc/abc"}]}) == ""
    assert channels.avatar_url({"thumbnails": [
        {"id": "avatar_uncropped", "url": "https://evil.example/ytc/abc"}]}) == ""
    assert channels.avatar_url({}) == ""
    assert channels.avatar_url(None) == ""


def test_channel_fetch_captures_avatar_and_omits_it_when_missing(monkeypatch):
    from catalog import channels

    def with_avatar(url):
        if url.endswith("/videos"):
            return {"channel_id": "UC" + "x" * 22, "channel": "Chan",
                    "thumbnails": [{"id": "7", "url": "https://yt3.googleusercontent.com/ytc/a=s88"}],
                    "entries": [{"id": "abcdefghijk", "title": "T"}]}
        return None

    monkeypatch.setattr(channels, "_flat", with_avatar)
    row, videos = channels.fetch("https://www.youtube.com/@chan")
    assert row["avatar_url"] == "https://yt3.googleusercontent.com/ytc/a=s176-c-k-c0x00ffffff-no-rj"
    assert [v["vid"] for v in videos] == ["abcdefghijk"]

    def without_avatar(url):
        return ({"channel_id": "UC" + "y" * 22, "channel": "Bare", "thumbnails": [],
                 "entries": []} if url.endswith("/videos") else None)

    monkeypatch.setattr(channels, "_flat", without_avatar)
    row, _ = channels.fetch("https://www.youtube.com/@bare")
    assert "avatar_url" not in row


def test_avatar_backfill_updates_only_successful_channels(monkeypatch):
    from catalog import avatars, channels, store

    class Cursor:
        def __init__(self, conn):
            self.conn, self.result = conn, []

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def execute(self, sql, params=None):
            if sql.startswith("select"):
                self.result = [{"id": "ch1", "url": "https://www.youtube.com/channel/UC1"},
                               {"id": "ch2", "url": "https://www.youtube.com/channel/UC2"},
                               {"id": "ch3", "url": "https://www.youtube.com/channel/UC3"}]
            elif sql.startswith("update"):
                self.conn.updates.append(params)

        def fetchall(self):
            return self.result

    class Conn:
        def __init__(self):
            self.updates, self.commits = [], 0

        def cursor(self):
            return Cursor(self)

        def commit(self):
            self.commits += 1

    def fake_flat(url):
        if "UC1" in url:
            return {"thumbnails": [{"id": "avatar_uncropped",
                                    "url": "https://yt3.googleusercontent.com/ytc/one"}]}
        if "UC2" in url:
            raise RuntimeError("boom")
        return {"thumbnails": []}

    monkeypatch.setattr(store, "apply_schema", lambda c: None)
    monkeypatch.setattr(channels, "_flat", fake_flat)
    conn = Conn()
    updated, failed = avatars.backfill(conn)
    assert (updated, failed) == (1, 1)
    assert conn.updates == [("https://yt3.googleusercontent.com/ytc/one=s176-c-k-c0x00ffffff-no-rj",
                             "ch1")]
    assert conn.commits == 1


def test_followed_channels_queue_before_tristan_tiers_with_shorts_last():
    from catalog import channels
    def row(source, vid, views, kind=None, tier=None, ch="c"):
        return {"source": source, "vid": vid, "rank": 0, "channel_id": ch, "shelf_life": None,
                "content_type": kind, "tier": tier, "views": views}
    rows = [row("tristantube", "tristanS000", 10**9, tier="S", ch="t"),
            row("youtube", "short000000", 10**8, kind="short"),
            row("youtube", "video000000", 10, kind="video")]
    order = [vid for vid, _ in sorted(importer.priorities(rows).items(), key=lambda kv: kv[1])]
    assert order == ["video000000", "short000000", "tristanS000"]
    assert channels.channel_url("Vox") == "https://www.youtube.com/@Vox"
    assert channels.channel_url("https://www.youtube.com/@Fireship/shorts") == "https://www.youtube.com/@Fireship"


def test_catalog_can_point_at_supabase_only_when_explicitly_enabled(monkeypatch):
    from catalog import store
    monkeypatch.setattr(store, "load_env", lambda: None)
    url = "postgresql://postgres:secret@db.example/prod"
    monkeypatch.setenv("SUPABASE_DB_URL", url)
    monkeypatch.setenv("KEDU_CATALOG_DB_URL", url)
    monkeypatch.delenv("KEDU_CATALOG_IN_SUPABASE", raising=False)
    with pytest.raises(store.NotConfigured):
        store.url()
    monkeypatch.setenv("KEDU_APP_DB_URL", url)
    assert store.url() == url
    monkeypatch.delenv("KEDU_APP_DB_URL")
    monkeypatch.setenv("KEDU_CATALOG_IN_SUPABASE", "1")
    assert store.url() == url
