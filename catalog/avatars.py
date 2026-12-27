"""Backfill channel avatars for existing catalog_channel rows from YouTube.

  uv run python -m catalog.avatars            # only channels missing an avatar
  uv run python -m catalog.avatars --refresh  # re-fetch every channel's avatar
"""
import argparse
import subprocess
import sys
from typing import Any

from catalog import channels, store


def _fetch_avatar(url: str) -> str:
    base = channels.channel_url(url)
    for tab, _ in channels.TABS:
        data = channels._flat(f"{base}/{tab}")
        if data is not None:
            avatar = channels.avatar_url(data)
            if avatar:
                return avatar
    return ""


def backfill(c: Any, *, refresh: bool = False, limit: int | None = None) -> tuple[int, int]:
    """Update channel rows with fetched avatars; returns (updated, failed)."""
    store.apply_schema(c)
    sql = "select id, url from catalog_channel where url <> ''"
    if not refresh:
        sql += " and avatar_url = ''"
    sql += " order by seq"
    with c.cursor() as cur:
        cur.execute(sql)
        rows = list(cur.fetchall())
    if limit is not None:
        rows = rows[:limit]
    updated = failed = 0
    for row in rows:
        try:
            avatar = _fetch_avatar(row["url"])
        except (RuntimeError, subprocess.TimeoutExpired) as e:
            print(f"! {row['id']}: {e}", file=sys.stderr)
            failed += 1
            continue
        if not avatar:
            continue
        with c.cursor() as cur:
            cur.execute("update catalog_channel set avatar_url = %s where id = %s",
                        (avatar, row["id"]))
        c.commit()
        updated += 1
    return updated, failed


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="catalog.avatars")
    ap.add_argument("--refresh", action="store_true", help="re-fetch every channel's avatar")
    ap.add_argument("--limit", type=int, help="stop after this many channels")
    args = ap.parse_args(argv)
    c = store.connect()
    updated, failed = backfill(c, refresh=args.refresh, limit=args.limit)
    print(f"avatars: {updated} updated, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
