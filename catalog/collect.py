"""Collect transcripts for the catalog through the grabber, a little every night.

  uv run python -m catalog.collect run --limit 100     # calibration batch
  uv run python -m catalog.collect run                 # nightly: until 01:50 or the queue empties
  uv run python -m catalog.collect report              # what the last runs cost and returned
  uv run python -m catalog.collect requeue no_captions # give the given-up videos another go

The grabber fetches through one rotating IpRoyal IP that Perspectivity's 03:00 pipeline also
uses, and vpn_routes.sh reshuffles routes at 02:00 — so runs stop by 01:50, keep to two
workers, and back off for the night when the proxy is having a bad time.
"""
import argparse
import fcntl
import json
import sys
import threading
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, TypedDict, TypeVar

from psycopg2.extras import Json

import transcripts
from catalog import store

ROOT = Path(__file__).resolve().parent.parent
LOCK = ROOT / "data" / "catalog-collect.lock"

DONE, ABSENT, TRANSIENT, AUTH = "done", "absent", "transient", "auth"
# A 502 means "no captions" or "YouTube refused the proxy" — indistinguishable per request, so
# only failing on this many different nights counts as having none.
ABSENT_NIGHTS = 3
# Proxy weather is not the video's fault, but a video that never works stops hogging the head
# of the queue after this many tries.
MAX_ATTEMPTS = 8
RETRY_AFTER = timedelta(hours=18)
# This many proxy failures in a row means the proxy is down tonight, not the videos.
BREAKER = 12
# Caption-less videos do come in runs (wordless channels), so "no captions" needs a far longer
# streak before it reads as YouTube refusing the proxy IP.
ABSENT_BREAKER = 40
# vpn_routes.sh at 02:00 and Perspectivity's pipeline at 03:00–05:30 share the proxy; nothing
# runs in this window whatever --until says.
BLACKOUT = ("01:50", "06:00")
# Of each night's fetches, this share goes to due retries so failures get refetched during
# the week rather than after all 53k pending ones.
RETRY_SHARE = 5


def classify(status: int | None) -> str:
    if status in (401, 403):
        return AUTH
    if status in (200, 404, 502):
        return ABSENT
    return TRANSIENT


@dataclass
class Job:
    vid: str
    attempts: int = 0
    nights: tuple[date, ...] = ()


def after(job: Job, outcome: str, night: date, now: datetime) -> dict[str, Any]:
    """The job row's new fields after one attempt."""
    attempts = job.attempts + 1
    if outcome == DONE:
        return {"state": "done", "attempts": attempts, "nights": list(job.nights), "next_try": None}
    nights = sorted(set(job.nights) | ({night} if outcome == ABSENT else set()))
    gave_up = len(nights) >= ABSENT_NIGHTS or attempts >= MAX_ATTEMPTS
    return {"state": "no_captions" if gave_up else "retry", "attempts": attempts,
            "nights": nights, "next_try": None if gave_up else now + RETRY_AFTER}


def _at(hhmm: str, day: datetime) -> datetime:
    hh, mm = map(int, hhmm.split(":"))
    return day.replace(hour=hh, minute=mm, second=0, microsecond=0)


def in_blackout(now: datetime) -> bool:
    return _at(BLACKOUT[0], now) <= now < _at(BLACKOUT[1], now)


def deadline(until: str, start: datetime) -> datetime:
    """The next HH:MM after `start` — a 21:30 start with until=01:50 means tomorrow 01:50 —
    but never past the next blackout."""
    end = _at(until, start)
    end = end if end > start else end + timedelta(days=1)
    dark = _at(BLACKOUT[0], start)
    dark = dark if dark > start else dark + timedelta(days=1)
    return min(end, dark)


T = TypeVar("T")


def interleave(pending: list[T], retries: list[T], every: int = RETRY_SHARE) -> list[T]:
    """One due retry after every `every` pending jobs, the rest of either list after."""
    out: list[T] = []
    r = iter(retries)
    for i, job in enumerate(pending, 1):
        out.append(job)
        if i % every == 0 and (retry := next(r, None)) is not None:
            out.append(retry)
    return out + list(r)


class RunResult(TypedDict):
    tally: dict[str, int]
    left_in_batch: int
    stopped: str


class Run:
    def __init__(self, c, workers: int, delay: float, end: datetime, limit: int | None,
                 timeout: float):
        self.c, self.lock = c, threading.Lock()
        self.workers, self.delay, self.end, self.timeout = workers, delay, end, timeout
        self.night = (datetime.now() - timedelta(hours=12)).date()  # 01:00 belongs to last night
        self.queue = self._due(limit)
        self.streak, self.absent_streak, self.stop_reason = 0, 0, ""
        self.tally: dict[str, int] = {}

    def _due(self, limit: int | None) -> list[Job]:
        limit = limit or 1_000_000
        jobs: dict[str, list[Job]] = {}
        with self.c.cursor() as cur:
            for state in ("pending", "retry"):
                cur.execute(
                    "select vid, attempts, nights from transcript_job where state = %s"
                    " and (next_try is null or next_try <= now()) order by priority limit %s",
                    (state, limit))
                jobs[state] = [Job(r["vid"], r["attempts"], tuple(r["nights"] or ()))
                               for r in cur.fetchall()]
        return interleave(jobs["pending"], jobs["retry"])[:limit]

    def _take(self) -> Job | None:
        with self.lock:
            if self.stop_reason:
                return None
            if datetime.now() >= self.end:
                self.stop_reason = f"reached {self.end:%H:%M}"
                return None
            return self.queue.pop(0) if self.queue else None

    def _record(self, job: Job, outcome: str, status, error, ms, found):
        row = after(job, outcome, self.night, datetime.now())
        with self.lock, self.c.cursor() as cur:
            if found:
                cur.execute(
                    "insert into transcripts (video_id, cues, segment_count, language, title,"
                    " channel, provenance, grabber_source) values (%s,%s,%s,%s,%s,%s,'catalog',%s)"
                    " on conflict (video_id) do nothing",
                    (job.vid, Json(found["cues"]), len(found["cues"]), found["language"],
                     found["title"], found["channel"], found["source"]))
            cur.execute(
                "update transcript_job set state=%s, attempts=%s, nights=%s, next_try=%s,"
                " last_status=%s, last_error=%s, last_attempt=now() where vid=%s",
                (row["state"], row["attempts"], row["nights"], row["next_try"], status, error,
                 job.vid))
            cur.execute(
                "insert into transcript_attempt (vid, status, outcome, error, ms, cues, bytes,"
                " source) values (%s,%s,%s,%s,%s,%s,%s,%s)",
                (job.vid, status, outcome, error, ms, len(found["cues"]) if found else None,
                 found["bytes"] if found else None, found["source"] if found else None))
            self.c.commit()
            self.tally[outcome] = self.tally.get(outcome, 0) + 1
            self.streak = self.streak + 1 if outcome == TRANSIENT else 0
            self.absent_streak = self.absent_streak + 1 if outcome == ABSENT else 0
            if self.streak >= BREAKER:
                self.stop_reason = f"{BREAKER} proxy failures in a row; resuming tomorrow"
            elif self.absent_streak >= ABSENT_BREAKER:
                self.stop_reason = (f"{ABSENT_BREAKER} caption-less in a row; YouTube is likely"
                                    " refusing the proxy, resuming tomorrow")

    def _worker(self):
        while (job := self._take()) is not None:
            t0 = time.monotonic()
            found, status, error = None, 200, None
            try:
                found = transcripts.fetch(job.vid, timeout=self.timeout)
                outcome = DONE
            except transcripts.Unavailable as e:
                status, error, outcome = e.status, str(e)[:300], classify(e.status)
            if outcome == AUTH:
                # Not this video's fault: put it back untouched, log it, and stop.
                with self.lock:
                    self.stop_reason = f"grabber refused the key ({status}); set KEDU_TRANSCRIPT_KEY"
                    self.tally[AUTH] = self.tally.get(AUTH, 0) + 1
                return
            self._record(job, outcome, status, error, int((time.monotonic() - t0) * 1000), found)
            time.sleep(self.delay)

    def go(self) -> RunResult:
        threads = [threading.Thread(target=self._worker, daemon=True) for _ in range(self.workers)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        return {"tally": self.tally, "left_in_batch": len(self.queue),
                "stopped": self.stop_reason or "queue empty"}


def run(args) -> int:
    LOCK.parent.mkdir(parents=True, exist_ok=True)
    with LOCK.open("w") as held:
        try:
            # fcntl is Unix-only; the collector runs on macOS/Linux, never Windows.
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)  # ty: ignore[possibly-missing-attribute]
        except BlockingIOError:
            print("another collection run holds the lock; exiting")
            return 0
        start = datetime.now()
        if in_blackout(start):
            print(f"{start:%F %T} inside the {BLACKOUT[0]}–{BLACKOUT[1]} blackout; exiting")
            return 0
        end = deadline(args.until, start)
        with store.connect() as c:
            r = Run(c, args.workers, args.delay, end, args.limit, args.timeout)
            print(f"{start:%F %T} collecting {len(r.queue)} due videos until {end:%F %H:%M}",
                  flush=True)
            result = r.go()
        print(f"{datetime.now():%F %T} {json.dumps(result)}", flush=True)
        return 2 if AUTH in result["tally"] else 0


REPORT = """
with a as (select * from transcript_attempt where at > now() - %(since)s::interval)
select count(*) as attempts,
  count(*) filter (where outcome='done') as done,
  round(100.0 * count(*) filter (where outcome='done') / nullif(count(*), 0), 1) as pct_done,
  percentile_cont(0.5) within group (order by ms) as p50_ms,
  percentile_cont(0.9) within group (order by ms) as p90_ms,
  round(avg(bytes)) as avg_bytes, sum(bytes) as total_bytes,
  round(avg(cues)) as avg_cues
from a"""


def report(args) -> int:
    since = {"since": args.since}
    with store.connect() as c, c.cursor() as cur:
        cur.execute(REPORT, since)
        print(json.dumps(dict(cur.fetchone()), default=str, indent=1))
        cur.execute("select coalesce(source, outcome) as source, status, count(*) from transcript_attempt"
                    " where at > now() - %(since)s::interval group by 1, 2 order by 3 desc", since)
        print("by source/status:", [tuple(r.values()) for r in cur.fetchall()])
        cur.execute("select state, count(*) from transcript_job group by 1 order by 2 desc")
        print("queue:", {r["state"]: r["count"] for r in cur.fetchall()})
        cur.execute("select pg_size_pretty(pg_total_relation_size('transcripts')) as size,"
                    " count(*) as n from transcripts")
        print("stored:", dict(cur.fetchone()))
    return 0


def requeue(args) -> int:
    with store.connect() as c, c.cursor() as cur:
        cur.execute("update transcript_job set state='retry', next_try=null, nights='{}',"
                    " attempts=0 where state=%s", (args.state,))
        print(f"requeued {cur.rowcount} {args.state} jobs")
        c.commit()
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--workers", type=int, default=2)
    r.add_argument("--delay", type=float, default=1.5, help="seconds each worker rests per video")
    r.add_argument("--until", default="01:50", help="local HH:MM to stop starting new fetches")
    r.add_argument("--limit", type=int, default=None)
    r.add_argument("--timeout", type=float, default=60.0)
    r.set_defaults(fn=run)
    rp = sub.add_parser("report")
    rp.add_argument("--since", default="24 hours")
    rp.set_defaults(fn=report)
    rq = sub.add_parser("requeue")
    rq.add_argument("state", choices=["no_captions", "retry"])
    rq.set_defaults(fn=requeue)
    args = ap.parse_args(argv)
    return int(args.fn(args))


if __name__ == "__main__":
    sys.exit(main())
