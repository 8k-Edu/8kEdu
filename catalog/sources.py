"""The two curated lists 8kEdu mirrors, read into one shape.

Each reader takes the already-downloaded files and returns a `Catalog`; downloading is separate
so the parsing can be tested on fixtures and re-run without touching the network.
"""
import io
import json
import time
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TypedDict, cast
from urllib.parse import urlparse

USER_AGENT = "8kEdu-catalog/1.0"


class Source(TypedDict):
    id: str
    name: str
    url: str
    license: str
    attribution: str


# Catalog records are assembled field-by-field from JSON and handed to SQL/JSON as-is.
Record = dict[str, Any]

HACKERTUBE: Source = {
    "id": "hackertube",
    "name": "HackerTube",
    "url": "https://hackertube.org",
    "license": "ODC-BY-1.0",
    "attribution": "HackerTube data by @karpathy, from the open-index/hacker-news archive",
}
TRISTANTUBE: Source = {
    "id": "tristantube",
    "name": "TristanTube",
    "url": "https://karpathy.ai/tristan-tube/",
    "license": "unspecified, attributed",
    "attribution": "Channels and blurbs from Tristan Hume's YouTube tier list (thume.ca)",
}
HACKERTUBE_ZIP = "https://hackertube.org/download/hackertube-data.zip"
HACKERTUBE_LIST = "https://hackertube.org/api/list"
TRISTANTUBE_JSON = "https://karpathy.ai/tristan-tube/videos.json"
TIERS = "SABCD"


@dataclass
class Catalog:
    source: Source
    version: str = ""
    areas: list[Record] = field(default_factory=list)
    categories: list[Record] = field(default_factory=list)
    channels: list[Record] = field(default_factory=list)
    videos: list[Record] = field(default_factory=list)
    listings: list[Record] = field(default_factory=list)
    video_categories: list[Record] = field(default_factory=list)
    related: list[Record] = field(default_factory=list)
    mentions: list[Record] = field(default_factory=list)


def _get(url: str, timeout: float = 60) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return cast(bytes, response.read())


def _jsonl(path: Path):
    with path.open(encoding="utf-8") as lines:
        for line in lines:
            if line.strip():
                yield json.loads(line)


def download_hackertube(dest: Path, page_delay: float = 0.5) -> Path:
    """The export zip, plus duration/views/published from the site's list API — the export
    leaves those out and HackerTube's "Longs" shelf needs duration."""
    dest.mkdir(parents=True, exist_ok=True)
    zipfile.ZipFile(io.BytesIO(_get(HACKERTUBE_ZIP))).extractall(dest)
    meta, offset = {}, 0
    while True:
        page = json.loads(_get(f"{HACKERTUBE_LIST}?offset={offset}&n=100"))
        for row in page:
            meta[row["vid"]] = {k: row.get(k) for k in ("duration_s", "views", "published")}
        if len(page) < 100:
            break
        offset += 100
        time.sleep(page_delay)
    (dest / "list_meta.json").write_text(json.dumps(meta))
    return dest


def download_tristantube(dest: Path) -> Path:
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "videos.json").write_bytes(_get(TRISTANTUBE_JSON))
    return dest


def read_hackertube(root: Path) -> Catalog:
    folder = next((p.parent for p in root.rglob("videos.jsonl")), root)
    out = Catalog(HACKERTUBE)
    taxonomy = json.loads((folder / "taxonomy.json").read_text())
    out.version = str(taxonomy.get("version", ""))
    for a_seq, area in enumerate(taxonomy["areas"]):
        out.areas.append({"id": area["id"], "source": "hackertube", "name": area["name"],
                          "seq": a_seq})
        for c_seq, cat in enumerate(area["categories"]):
            out.categories.append({"id": cat["id"], "area_id": area["id"], "name": cat["name"],
                                   "description": cat.get("description", ""), "seq": c_seq})
    try:
        meta = json.loads((root / "list_meta.json").read_text())
    except OSError:
        meta = {}
    known = {c["id"] for c in out.categories}
    for rank, v in enumerate(_jsonl(folder / "videos.jsonl")):
        m = meta.get(v["vid"], {})
        out.videos.append({"vid": v["vid"], "title": v["title"], "channel_name": v.get("channel") or "",
                           "duration_s": m.get("duration_s"), "views": m.get("views"),
                           "published": m.get("published")})
        out.listings.append({
            "source": "hackertube", "vid": v["vid"], "rank": rank, "channel_id": None,
            "score": v.get("score"), "summary": v.get("summary"), "why": v.get("why_hn"),
            "content_type": v.get("content_type"), "level": v.get("level"),
            "shelf_life": v.get("shelf_life"), "primary_topic": v.get("primary_topic"),
            "tags": v.get("tags") or [], "quote": v.get("quote"), "stats": v.get("hn")})
        for c_rank, cat in enumerate(v.get("categories") or []):
            if cat["id"] in known:
                out.video_categories.append({"vid": v["vid"], "category_id": cat["id"],
                                             "rank": c_rank})
    for row in _jsonl(folder / "related.jsonl"):
        for r in row.get("related") or []:
            out.related.append({"vid": row["vid"], "related_vid": r["vid"],
                                "shared": r.get("shared_recommenders", 0)})
    for m in _jsonl(folder / "mentions.jsonl"):
        out.mentions.append({
            "hn_comment_id": m["hn_comment_id"], "vid": m["vid"], "author": m.get("author") or "",
            "month": m.get("month") or "", "story_title": m.get("story_title") or "",
            "stance": m.get("stance") or "reference", "why": m.get("why") or "",
            "quote": m.get("quote") or "", "body": m.get("text") or ""})
    return out


def channel_key(url: str, name: str) -> str:
    """A stable id from the channel link: the UC… id when present, else its handle or slug."""
    parts = [p for p in urlparse(url or "").path.split("/") if p]
    if len(parts) >= 2 and parts[0] in ("channel", "user", "c"):
        return f"tristantube:{parts[1]}"
    if parts and parts[0].startswith("@"):
        return f"tristantube:{parts[0]}"
    return "tristantube:" + "-".join(name.lower().split())


def read_tristantube(folder: Path) -> Catalog:
    data = json.loads((folder / "videos.json").read_text())
    out = Catalog(TRISTANTUBE)
    ids = []
    for seq, ch in enumerate(data["channels"]):
        cid = channel_key(ch.get("url", ""), ch["name"])
        ids.append(cid)
        out.channels.append({"id": cid, "source": "tristantube", "name": ch["name"],
                             "url": ch.get("url", ""), "tier": ch.get("tier"),
                             "tag": ch.get("tag"), "blurb": ch.get("blurb"),
                             "featured": bool(ch.get("featured")), "seq": seq})
    # Rows are [vid, title, duration_s, views (rounded), channel index] — checked against
    # HackerTube's API for videos both list; the file itself has no header.
    for rank, (vid, title, duration, views, ch_index) in enumerate(data["videos"]):
        channel = data["channels"][ch_index]
        out.videos.append({"vid": vid, "title": title, "channel_name": channel["name"],
                           "duration_s": duration or None, "views": views or None,
                           "published": None})
        out.listings.append({
            "source": "tristantube", "vid": vid, "rank": rank, "channel_id": ids[ch_index],
            "score": None, "summary": None, "why": None, "content_type": None, "level": None,
            "shelf_life": None, "primary_topic": None, "tags": [], "quote": None,
            "stats": {"tier": channel.get("tier")}})
    return out
