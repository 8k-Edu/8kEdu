from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence
from urllib.parse import quote_plus

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT = ROOT / "data" / "evals" / "m3-candidates-v4.json"
DEFAULT_CHANNEL_CREATED_BEFORE = "2023-01-01"
CHANNEL_CREATED_BEFORE = datetime(2023, 1, 1, tzinfo=timezone.utc)
CHANNEL_ABOUT_TIMEOUT_S = 30.0
DEFAULT_EXCLUDE = (
    ROOT / "data" / "evals" / "backlog-v1.json",
    ROOT / "data" / "evals" / "m3-candidates-v1.json",
    ROOT / "data" / "evals" / "m3-candidates-v2.json",
    ROOT / "data" / "evals" / "m3-candidates-v3.json",
)
THIS_WEEK_FILTER = "EgIIAw%3D%3D"
PRINT_FIELDS = "\t".join([
    "%(id)s",
    "%(upload_date)s",
    "%(timestamp)s",
    "%(view_count)s",
    "%(duration)s",
    "%(channel)s",
    "%(channel_id)s",
    "%(channel_url)s",
    "%(title)s",
    "%(categories)j",
])
CATEGORY_QUERIES: dict[str, tuple[str, ...]] = {
    "math": (
        "math", "math explained", "calculus", "linear algebra", "geometry explained",
        "probability", "statistics explained", "number theory",
    ),
    "science": (
        "physics", "chemistry", "science explained", "biology explained",
        "astronomy explained", "quantum mechanics", "neuroscience", "climate science",
    ),
    "engineering": (
        "engineering", "mechanical engineering", "electrical engineering",
        "robotics", "civil engineering", "circuit explained", "aerospace engineering",
    ),
    "computer_science": (
        "computer science", "algorithms", "programming explained", "neural network",
        "cryptography", "operating system", "machine learning explained", "software engineering",
    ),
    "cooking": (
        "cooking explained", "recipe tutorial", "baking explained", "knife skills", "sauce recipe",
    ),
    "real_estate": (
        "real estate explained", "how to buy a house", "mortgage explained", "rental property",
        "property investment",
    ),
    "personal_finance": (
        "investing explained", "compound interest explained", "index funds explained",
        "budgeting explained", "retirement planning",
    ),
    "practical_skills": (
        "home repair", "woodworking beginner", "plumbing explained", "gardening explained",
        "car maintenance",
    ),
}
NEGATIVE_TERMS = (
    "news", "podcast", "interview", "livestream", "reaction", "trailer", "highlights",
    "press conference", "speech", "shorts", "music", "song", "remix", "gameplay",
    "clips", "paper solution", "answer key", "question paper", "cutoff", "admission",
    "counseling",
)
EDUCATIONAL_TERMS = (
    "explained", "introduction", "intro", "tutorial", "basics", "how", "why",
    "proof", "prove", "derive", "derivation", "visual", "visualized", "problem",
    "example", "lesson", "course", "crash course", "math", "physics", "science",
    "engineering", "algorithm", "computer", "programming", "code", "calculus",
    "algebra", "geometry", "probability", "chemistry", "biology", "astronomy",
    "robotics", "neural", "crypto", "circuit", "mechanics", "quantum",
    "recipe", "cooking", "baking", "bread", "sauce", "knife", "mortgage",
    "real estate", "property", "rental", "home buying", "investing", "investment",
    "compound interest", "retirement", "budgeting", "index funds", "repair",
    "woodworking", "plumbing", "gardening", "maintenance", "diy", "car",
    "nutrition", "workout", "fitness", "sleep science",
)
PREFERRED_CATEGORIES = {
    "Education", "Science & Technology", "Howto & Style", "People & Blogs",
}


@dataclass(frozen=True)
class Candidate:
    vid: str
    title: str
    channel: str
    category: str
    query: str
    upload_date: str
    timestamp: float
    views: int
    duration_s: float
    categories: tuple[str, ...]
    age_hours: float
    views_per_hour: float
    channel_id: str = ""
    channel_url: str = ""
    channel_created_at: datetime | None = None

    def to_dict(self, now: datetime, window_days: int) -> dict[str, Any]:
        return {
            "vid": self.vid,
            "title": self.title,
            "channel": self.channel,
            "channel_id": self.channel_id,
            "channel_created_at": (self.channel_created_at.date().isoformat()
                                   if self.channel_created_at is not None else None),
            "category": self.category,
            "query": self.query,
            "url": f"https://www.youtube.com/watch?v={self.vid}",
            "published_at": datetime.fromtimestamp(self.timestamp, timezone.utc).isoformat(),
            "upload_date": self.upload_date,
            "age_hours": round(self.age_hours, 2),
            "view_count": self.views,
            "views_per_hour": round(self.views_per_hour, 1),
            "duration_s": round(self.duration_s, 1),
            "youtube_categories": list(self.categories),
            "selection_window_days": window_days,
            "selected_at": now.isoformat(timespec="seconds"),
        }


def _as_int(value: str) -> int | None:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def _as_float(value: str) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _as_categories(raw: str) -> tuple[str, ...]:
    try:
        parsed = json.loads(raw)
    except ValueError:
        return ()
    if not isinstance(parsed, list):
        return ()
    return tuple(str(item) for item in parsed if isinstance(item, str))


def configured_channel_created_before() -> datetime:
    raw = os.environ.get("KEDU_CHANNEL_CREATED_BEFORE", "").strip() \
        or DEFAULT_CHANNEL_CREATED_BEFORE
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return CHANNEL_CREATED_BEFORE
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def parse_output(text: str, *, query: str, category: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for line in text.splitlines():
        parts = line.split("\t")
        if len(parts) == 8:
            (vid, upload_date, timestamp, views, duration, channel, title,
             categories_raw) = parts
            channel_id = channel_url = ""
        elif len(parts) == 10:
            (vid, upload_date, timestamp, views, duration, channel, channel_id,
             channel_url, title, categories_raw) = parts
        else:
            continue
        if len(vid) != 11:
            continue
        ts = _as_float(timestamp)
        view_count = _as_int(views)
        duration_s = _as_float(duration)
        if ts is None or view_count is None or duration_s is None:
            continue
        rows.append({
            "vid": vid, "title": title, "channel": channel, "category": category,
            "query": query, "upload_date": upload_date, "timestamp": ts,
            "views": view_count, "duration_s": duration_s,
            "channel_id": channel_id, "channel_url": channel_url,
            "categories": _as_categories(categories_raw),
        })
    return rows


def yt_dlp_command(query: str, limit: int, *, yt_dlp: Sequence[str]) -> list[str]:
    url = f"https://www.youtube.com/results?search_query={quote_plus(query)}&sp={THIS_WEEK_FILTER}"
    cmd = list(yt_dlp) + ["--skip-download", "--playlist-end", str(limit),
                          "--print", PRINT_FIELDS]
    if shutil.which("node") is not None:
        cmd += ["--js-runtimes", "node"]
    return cmd + ["--", url]


def _default_runner(cmd: Sequence[str], timeout: float) -> str:
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
    return result.stdout


def search_query(query: str, category: str, *, limit: int = 8,
                 timeout: float = 120.0,
                 runner: Callable[[Sequence[str], float], str] = _default_runner,
                 yt_dlp: Sequence[str] = ("uv", "run", "yt-dlp")) -> list[dict[str, Any]]:
    cmd = yt_dlp_command(query, limit, yt_dlp=yt_dlp)
    try:
        output = runner(cmd, timeout)
    except (OSError, subprocess.TimeoutExpired):
        return []
    return parse_output(output, query=query, category=category)


def has_english_captions(video_id: str, *, yt_dlp: Sequence[str] = ("uv", "run", "yt-dlp"),
                         timeout: float = 60.0) -> bool:
    with tempfile.TemporaryDirectory(prefix="kedu-captions-") as tmp:
        cmd = list(yt_dlp) + [
            "--skip-download", "--write-auto-subs", "--write-subs", "--sub-langs", "en",
            "--sub-format", "vtt", "-o", f"{tmp}/%(id)s.%(ext)s", "--",
            f"https://www.youtube.com/watch?v={video_id}",
        ]
        if shutil.which("node") is not None:
            cmd[3:3] = ["--js-runtimes", "node"]
        try:
            subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
        except (OSError, subprocess.TimeoutExpired):
            return False
        return any(Path(tmp).glob(f"{video_id}*.en*.vtt"))


_JOINED_RE = re.compile(r'"joinedDateText":\{"content":"Joined ([^"]+)"')


def parse_channel_created_at(html_text: str) -> datetime | None:
    match = _JOINED_RE.search(html_text or "")
    if match is None:
        return None
    try:
        parsed = datetime.strptime(match.group(1).strip(), "%b %d, %Y")
    except ValueError:
        return None
    return parsed.replace(tzinfo=timezone.utc)


def _default_channel_about_fetcher(url: str, timeout: float) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            decoded = response.read().decode("utf-8", "ignore")
            assert isinstance(decoded, str)
            return decoded
    except (OSError, urllib.error.URLError, ValueError):
        return ""


def channel_created_at(
    channel_id: str,
    channel_url: str = "",
    *,
    timeout: float = CHANNEL_ABOUT_TIMEOUT_S,
    fetcher: Callable[[str, float], str] = _default_channel_about_fetcher,
) -> datetime | None:
    if channel_id:
        url = f"https://www.youtube.com/channel/{channel_id}/about"
    elif channel_url:
        url = channel_url.rstrip("/") + "/about"
    else:
        return None
    try:
        return parse_channel_created_at(fetcher(url, timeout))
    except Exception:
        return None


def educational_hits(title: str) -> int:
    lower = title.lower()
    return sum(1 for term in EDUCATIONAL_TERMS if term in lower)


def candidate_from_row(row: Mapping[str, Any], now: datetime, *,
                       days: int, min_views: int, min_duration: float,
                       max_duration: float) -> Candidate | None:
    ts = float(row["timestamp"])
    age_hours = max((now.timestamp() - ts) / 3600.0, 1.0)
    if age_hours > days * 24.0:
        return None
    duration = float(row["duration_s"])
    if not (min_duration <= duration <= max_duration):
        return None
    views = int(row["views"])
    if views < min_views:
        return None
    categories = tuple(row.get("categories") or ())
    if categories and not any(item in PREFERRED_CATEGORIES for item in categories):
        return None
    return Candidate(
        vid=str(row["vid"]), title=str(row["title"]), channel=str(row["channel"]),
        category=str(row["category"]), query=str(row["query"]),
        upload_date=str(row["upload_date"]), timestamp=ts, views=views,
        duration_s=duration, categories=categories,
        age_hours=age_hours, views_per_hour=views / age_hours,
        channel_id=str(row.get("channel_id") or ""),
        channel_url=str(row.get("channel_url") or ""))


def excluded_ids(paths: Sequence[Path]) -> set[str]:
    ids: set[str] = set()

    def walk(value: Any) -> None:
        if isinstance(value, Mapping):
            for key in ("vid", "video_id", "id"):
                candidate = value.get(key)
                if isinstance(candidate, str) and len(candidate) == 11:
                    ids.add(candidate)
            for item in value.values():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    for path in paths:
        try:
            walk(json.loads(path.read_text()))
        except (OSError, ValueError):
            continue
    return ids


def select(
    *,
    now: datetime | None = None,
    days: int = 7,
    count: int = 10,
    per_query_limit: int = 8,
    min_views: int = 1000,
    min_duration: float = 180.0,
    max_duration: float = 1800.0,
    min_per_category: int = 1,
    exclude: set[str] | None = None,
    categories: Mapping[str, Sequence[str]] = CATEGORY_QUERIES,
    max_workers: int = 4,
    timeout: float = 120.0,
    runner: Callable[[Sequence[str], float], str] = _default_runner,
    yt_dlp: Sequence[str] = ("uv", "run", "yt-dlp"),
    require_captions: bool = True,
    caption_checker: Callable[[str], bool] | None = None,
    channel_created_before: datetime | None = None,
    channel_age_lookup: Callable[[str, str], datetime | None] | None = None,
) -> dict[str, Any]:
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    blocked = set(exclude or ())
    jobs = [(category, query, per_query_limit)
            for category, queries in categories.items() for query in queries]
    rows: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = [pool.submit(search_query, query, category, limit=per_query_limit,
                               timeout=timeout, runner=runner, yt_dlp=yt_dlp)
                   for category, query, per_query_limit in jobs]
        for future in futures:
            rows.extend(future.result())
    seen: set[str] = set()
    pool_candidates: list[Candidate] = []
    for row in rows:
        if row["vid"] in blocked or row["vid"] in seen:
            continue
        seen.add(row["vid"])
        title_lower = str(row["title"]).lower()
        channel_lower = str(row.get("channel") or "").lower()
        haystack = title_lower + " " + channel_lower
        if educational_hits(title_lower) < 1 or any(term in haystack for term in NEGATIVE_TERMS):
            continue
        candidate = candidate_from_row(row, current, days=days, min_views=min_views,
                                       min_duration=min_duration, max_duration=max_duration)
        if candidate is not None:
            pool_candidates.append(candidate)
    pool_candidates.sort(key=lambda item: (-item.views_per_hour, -item.views, item.vid))
    cutoff = (configured_channel_created_before()
              if channel_created_before is None else channel_created_before)
    if cutoff.tzinfo is None:
        cutoff = cutoff.replace(tzinfo=timezone.utc)
    unique_channels: dict[str, tuple[str, str]] = {}
    for item in pool_candidates:
        key = item.channel_id or item.channel_url
        if key and key not in unique_channels:
            unique_channels[key] = (item.channel_id, item.channel_url)
    lookup = channel_age_lookup or (
        lambda channel_id, channel_url: channel_created_at(
            channel_id, channel_url, timeout=timeout))
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        looked_up = list(pool.map(lambda pair: lookup(*pair), unique_channels.values()))
    created_by_key = dict(zip(unique_channels, looked_up))
    aged: list[Candidate] = []
    for item in pool_candidates:
        key = item.channel_id or item.channel_url
        created = created_by_key.get(key)
        if created is None:
            continue
        if created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        if created < cutoff:
            aged.append(replace(item, channel_created_at=created))
    pool_candidates = aged
    if require_captions:
        check = caption_checker or (lambda vid: has_english_captions(vid, yt_dlp=yt_dlp, timeout=timeout))
        checked_limit = min(len(pool_candidates), max(count * 4, 24))
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            checks = list(pool.map(lambda item: check(item.vid), pool_candidates[:checked_limit]))
        pool_candidates = [item for item, ok in zip(pool_candidates[:checked_limit], checks) if ok]
    selected: list[Candidate] = []
    chosen: set[str] = set()

    def take(candidate: Candidate) -> None:
        if candidate.vid not in chosen and len(selected) < count:
            selected.append(candidate)
            chosen.add(candidate.vid)

    for category in categories:
        for candidate in [item for item in pool_candidates if item.category == category][:min_per_category]:
            take(candidate)
    for candidate in pool_candidates:
        take(candidate)
    selected.sort(key=lambda item: (-item.views_per_hour, -item.views, item.vid))
    return {
        "cohort_version": 4,
        "cohort": "m3-candidates-v4",
        "method": "youtube-search-this-week-view-velocity",
        "generated_at": current.isoformat(timespec="seconds"),
        "selection_window_days": days,
        "filters": {
            "min_views": min_views,
            "duration_seconds": [min_duration, max_duration],
            "preferred_youtube_categories": sorted(PREFERRED_CATEGORIES),
            "ranking": "view_count / age_hours since upload",
            "channel_created_before": cutoff.isoformat(),
            "category_queries": {key: list(value) for key, value in categories.items()},
        },
        "excluded_ids": sorted(blocked),
        "pool_count": len(pool_candidates),
        "candidates": [item.to_dict(current, days) for item in selected],
    }


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m agent.trending")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--count", type=int, default=10)
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--per-query-limit", type=int, default=8)
    ap.add_argument("--min-views", type=int, default=1000)
    ap.add_argument("--min-duration", type=float, default=180.0)
    ap.add_argument("--max-duration", type=float, default=1800.0)
    ap.add_argument("--min-per-category", type=int, default=1)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--timeout", type=float, default=120.0)
    ap.add_argument("--skip-caption-check", action="store_true")
    ap.add_argument("--channel-created-before", default=None)
    ap.add_argument("--exclude", type=Path, action="append", default=None)
    args = ap.parse_args(argv)
    cutoff = configured_channel_created_before()
    if args.channel_created_before:
        cutoff = datetime.fromisoformat(args.channel_created_before)
        if cutoff.tzinfo is None:
            cutoff = cutoff.replace(tzinfo=timezone.utc)
    paths = tuple(args.exclude) if args.exclude else DEFAULT_EXCLUDE
    manifest = select(now=datetime.now(timezone.utc), days=args.days, count=args.count,
                      per_query_limit=args.per_query_limit, min_views=args.min_views,
                      min_duration=args.min_duration, max_duration=args.max_duration,
                      min_per_category=args.min_per_category,
                      exclude=excluded_ids(paths), max_workers=args.workers,
                      timeout=args.timeout, require_captions=not args.skip_caption_check,
                      channel_created_before=cutoff)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(manifest, indent=2) + "\n")
    for item in manifest["candidates"]:
        print(f"{item['views_per_hour']:>10.1f}/h  {item['vid']}  {item['category']:16}  "
              f"{item['channel'][:18]:18}  {item['title'][:60]}")
    print(f"selected {len(manifest['candidates'])} from {manifest['pool_count']} pool → {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
