"""Follow whole YouTube channels: list every upload (videos, Shorts, live streams) with yt-dlp,
store them as the "youtube" source, and queue each one for a transcript.

  uv run python -m catalog.channels add https://www.youtube.com/@Fireship @johnnyharris @Vox
  uv run python -m catalog.channels refresh          # pick up new uploads of every followed channel
  uv run python -m catalog.channels list

Each channel becomes a catalog_channel row (id "youtube:<UC id>"), so Explore shows it as its own
feed ("ch:youtube:<UC id>"). The nightly collector does the fetching; channel videos are queued in
bucket 0 (see importer.bucket), ahead of the TristanTube backlog. Idempotent: re-adding a channel
only adds what is new and never resets a job's history.
"""
import argparse
import json
import re
import subprocess
import sys
from typing import Any
from urllib.parse import urlsplit

from catalog import importer, store

SOURCE = {
    "id": "youtube",
    "name": "YouTube channels",
    "url": "https://www.youtube.com",
    "license": "YouTube terms; links and metadata only",
    "attribution": "Channels followed whole by 8kEdu",
}
TABS = (("videos", "video"), ("shorts", "short"), ("streams", "stream"))
AVATAR_HOSTS = {"yt3.googleusercontent.com", "yt3.ggpht.com"}
AVATAR_SIZE = "=s176-c-k-c0x00ffffff-no-rj"
AVATAR_IDS = ("avatar_uncropped", "7")
_AVATAR_SUFFIX = re.compile(r"=[^/=]+$")


def _normalize_avatar(value: object) -> str:
    if not isinstance(value, str) or not value:
        return ""
    parts = urlsplit(value)
    if parts.scheme != "https" or parts.hostname not in AVATAR_HOSTS:
        return ""
    path = _AVATAR_SUFFIX.sub("", parts.path)
    if not path or path == "/":
        return ""
    return f"https://{parts.hostname}{path}{AVATAR_SIZE}"


def avatar_url(data: dict[str, Any] | None) -> str:
    """Square channel avatar from yt-dlp's channel thumbnails, or ''."""
    thumbs = (data or {}).get("thumbnails") or []
    for wanted in AVATAR_IDS:
        for thumb in thumbs:
            if isinstance(thumb, dict) and str(thumb.get("id") or "") == wanted:
                url = _normalize_avatar(thumb.get("url"))
                if url:
                    return url
    return ""


def channel_url(ref: str) -> str:
    ref = ref.strip().rstrip("/")
    if ref.startswith("http"):
        for tab, _ in TABS:  # a tab URL names the channel too
            if ref.endswith("/" + tab):
                return ref[: -len(tab) - 1]
        return ref
    if ref.startswith("UC") and len(ref) == 24:
        return f"https://www.youtube.com/channel/{ref}"
    return "https://www.youtube.com/" + (ref if ref.startswith("@") else "@" + ref)


def _flat(url: str) -> dict[str, Any] | None:
    proc = subprocess.run([sys.executable, "-m", "yt_dlp", "--flat-playlist", "-J", "--no-warnings",
                           url], capture_output=True, text=True, timeout=900)
    if proc.returncode != 0:
        # A channel without Shorts or streams has no such tab; that is not an error.
        if "does not have a" in proc.stderr:
            return None
        raise RuntimeError(f"yt-dlp {url}: {proc.stderr.strip()[-300:]}")
    return json.loads(proc.stdout)


def fetch(ref: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """(channel row, [video dicts with content_type]) for every public upload."""
    base = channel_url(ref)
    channel, videos, seen = None, [], set()
    for tab, kind in TABS:
        data = _flat(f"{base}/{tab}")
        if data is None:
            continue
        if channel is None and data.get("channel_id"):
            channel = {"id": f"youtube:{data['channel_id']}", "source": SOURCE["id"],
                       "name": data.get("channel") or data.get("uploader") or ref,
                       "url": f"https://www.youtube.com/channel/{data['channel_id']}",
                       "tier": None, "tag": kind, "blurb": None, "featured": False}
            avatar = avatar_url(data)
            if avatar:
                channel["avatar_url"] = avatar
        for e in data.get("entries") or []:
            vid = e.get("id")
            if not vid or len(vid) != 11 or vid in seen:
                continue
            seen.add(vid)
            videos.append({"vid": vid, "title": e.get("title") or "", "duration_s": e.get("duration"),
                           "views": e.get("view_count"), "kind": kind})
    if channel is None:
        raise RuntimeError(f"no channel found at {base}")
    channel["blurb"] = f"Every upload from {channel['name']} on YouTube"
    return channel, videos


def save(c, channel: dict[str, Any], videos: list[dict[str, Any]]) -> int:
    """Store one channel and its uploads; returns how many videos were new to the catalog."""
    with c.cursor() as cur:
        cur.execute(
            "insert into catalog_source (id, name, url, license, attribution, imported_at)"
            " values (%(id)s, %(name)s, %(url)s, %(license)s, %(attribution)s, now())"
            " on conflict (id) do update set imported_at = now()", SOURCE)
        cur.execute("select coalesce(seq, -1) as seq from catalog_channel where id = %s",
                    (channel["id"],))
        row = cur.fetchone()
        if row:
            seq = row["seq"]
        else:
            cur.execute("select coalesce(max(seq), -1) + 1 as seq from catalog_channel")
            seq = cur.fetchone()["seq"]
        importer._replace(cur, "catalog_channel", [{**channel, "seq": seq}], ("id",))
        cur.execute("select vid from catalog_video where vid = any(%s)", ([v["vid"] for v in videos],))
        known = {r["vid"] for r in cur.fetchall()}
        importer._upsert(cur, "catalog_video", [
            {"vid": v["vid"], "title": v["title"], "channel_name": channel["name"],
             "duration_s": v["duration_s"], "views": v["views"], "published": None}
            for v in videos], ("vid",), (
            ("title", "coalesce(nullif(excluded.title, ''), catalog_video.title)"),
            ("channel_name", "excluded.channel_name"),
            ("duration_s", "coalesce(excluded.duration_s, catalog_video.duration_s)"),
            ("views", "coalesce(excluded.views, catalog_video.views)")))
        # The upload list is newest first, so its position is the rank.
        importer._upsert(cur, "catalog_listing", [
            {"source": SOURCE["id"], "vid": v["vid"], "rank": i, "channel_id": channel["id"],
             "content_type": v["kind"]} for i, v in enumerate(videos)], ("source", "vid"), (
            ("rank", "excluded.rank"), ("channel_id", "excluded.channel_id"),
            ("content_type", "excluded.content_type")))
    c.commit()
    return len({v["vid"] for v in videos} - known)


def _add(c, refs: list[str]) -> int:
    failed = 0
    for ref in refs:
        try:
            channel, videos = fetch(ref)
        except (RuntimeError, subprocess.TimeoutExpired) as e:
            print(f"! {ref}: {e}", file=sys.stderr)
            failed += 1
            continue
        new = save(c, channel, videos)
        kinds = {k: sum(1 for v in videos if v["kind"] == k) for _, k in TABS}
        print(f"{channel['name']} ({channel['id']}): {len(videos)} uploads "
              f"({', '.join(f'{n} {k}s' for k, n in kinds.items() if n)}), {new} new to the catalog")
    queued = importer.queue(c)
    print(f"queue re-prioritised ({queued} jobs)")
    return 1 if failed else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="catalog.channels")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("add", help="follow channels: URL, @handle or UC id")
    a.add_argument("refs", nargs="+")
    sub.add_parser("refresh", help="re-list every followed channel for new uploads")
    sub.add_parser("list")
    args = ap.parse_args(argv)
    c = store.connect()
    store.apply_schema(c)
    if args.cmd == "add":
        return _add(c, args.refs)
    with c.cursor() as cur:
        cur.execute(
            "select ch.id, ch.name, ch.url, count(l.vid) as videos,"
            " count(*) filter (where j.state = 'done') as done,"
            " count(*) filter (where j.state = 'no_captions') as no_captions"
            " from catalog_channel ch left join catalog_listing l on l.channel_id = ch.id"
            " left join transcript_job j on j.vid = l.vid"
            " where ch.source = %s group by ch.id order by ch.seq", (SOURCE["id"],))
        rows = cur.fetchall()
    if args.cmd == "refresh":
        return _add(c, [r["url"] for r in rows]) if rows else 0
    for r in rows:
        print(f"{r['name']:<24} {r['videos']:>5} videos  {r['done']:>5} transcripts  "
              f"{r['no_captions']:>4} without captions  {r['url']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
