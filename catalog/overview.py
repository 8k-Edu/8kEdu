"""Write a summary and key points for every collected transcript that has none yet.

    uv run python -m catalog.overview [--limit N] [--workers 4]

It runs on the Claude subscription through the `claude` CLI (no per-token API bill) and costs
no IpRoyal bandwidth, so it is not held to the collection window. Token counts are stored per
row so the real usage can be read back with `--cost`.
"""
import argparse
import json
import os
import subprocess
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any, TypedDict

from catalog import store

MODEL = "haiku"
# ~12k tokens: enough for a whole talk and most lectures, and it bounds the cost of a 6h stream.
TRANSCRIPT_CHARS = 48_000
# Below this the model writes the card from the title and makes the rest up (seen on a
# 13-line transcript of an hour-long talk), so such videos keep only their source's summary.
MIN_CHARS = 1_500
LEVELS = {"intro", "intermediate", "advanced"}


class Card(TypedDict):
    summary: str
    key_points: list[str]
    topic: str | None
    level: str | None


SYSTEM = ("You write the card for a lecture in a catalog of the best educational videos on "
          "YouTube. Be concrete about what the viewer will learn; never hype.")

PROMPT = """Title: {title}
Channel: {channel}

Transcript:
{text}

Reply with JSON only:
{{"summary": "one or two plain sentences on what this video teaches or shows",
  "key_points": ["3 to 5 specific things the viewer learns, each under 20 words"],
  "topic": "the subject in 2-4 words",
  "level": "intro | intermediate | advanced"}}"""


def transcript_text(cues: list[dict[str, Any]], limit: int = TRANSCRIPT_CHARS) -> str:
    """The whole transcript if it fits, else evenly spaced cues across it, so a long lecture is
    summarised from its middle and end too and not just its opening."""
    lines = [str(c.get("text", "")).strip() for c in cues]
    lines = [line for line in lines if line]
    whole = " ".join(lines)
    if len(whole) <= limit:
        return whole
    keep = max(1, int(len(lines) * limit / len(whole)))
    step = len(lines) / keep
    return " ".join(lines[int(i * step)] for i in range(keep))[:limit]


def parse(reply: str) -> Card | None:
    """The model's JSON, cleaned, or None when it is not usable."""
    raw = (reply or "").strip()
    if raw.startswith("```"):
        raw = raw.strip("`").removeprefix("json").strip()
    start, end = raw.find("{"), raw.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(raw[start:end + 1])
    except ValueError:
        return None
    summary = str(data.get("summary") or "").strip()
    points = [str(p).strip() for p in data.get("key_points") or [] if str(p).strip()][:5]
    if not summary or not points:
        return None
    level = str(data.get("level") or "").strip().lower()
    return {"summary": summary[:600], "key_points": [p[:200] for p in points],
            "topic": str(data.get("topic") or "").strip()[:60] or None,
            "level": level if level in LEVELS else None}


def pending(c, limit: int | None) -> list[dict[str, Any]]:
    with c.cursor() as cur:
        cur.execute("""
            select t.video_id as vid, coalesce(nullif(t.title, ''), v.title) as title,
                   coalesce(nullif(t.channel, ''), v.channel_name) as channel, t.cues
            from transcripts t join catalog_video v on v.vid = t.video_id
            left join catalog_overview o on o.vid = t.video_id
            left join transcript_job j on j.vid = t.video_id
            where o.vid is null and t.segment_count > 0
              and (select sum(length(e->>'text')) from jsonb_array_elements(t.cues) e) >= %s
            order by j.priority nulls last limit %s""", (MIN_CHARS, limit))
        return [dict(r) for r in cur.fetchall()]


class Writer:
    """One `claude -p` call per card. Stripped to the prompt alone: the CLI's default context
    (tools, skills, memory) is ~300k tokens a call, against ~600 without it."""

    def __init__(self, model: str):
        self.model = model
        # Outside the repo, or CLAUDE.md from the working directory's parents rides along.
        self.cwd = tempfile.mkdtemp(prefix="kedu-overview-")

    def write(self, row: dict[str, Any]) -> tuple[Card | None, int, int]:
        prompt = PROMPT.format(title=row["title"], channel=row["channel"],
                               text=transcript_text(row["cues"]))
        done = subprocess.run(
            ["claude", "-p", "--model", self.model, "--output-format", "json", "--tools", "",
             "--no-session-persistence", "--strict-mcp-config", "--setting-sources", "",
             "--disable-slash-commands", "--system-prompt", SYSTEM],
            input=prompt, capture_output=True, text=True, timeout=180, cwd=self.cwd)
        try:
            out = json.loads(done.stdout)
        except ValueError:
            raise RuntimeError(f"claude exited {done.returncode}: {(done.stderr or done.stdout)[:200]}")
        if out.get("is_error"):
            raise RuntimeError(str(out.get("result"))[:200])
        usage = out.get("usage") or {}
        tin = sum(int(usage.get(k) or 0) for k in
                  ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
        return parse(out.get("result")), tin, int(usage.get("output_tokens") or 0)


def run(limit: int | None, workers: int, model: str) -> dict[str, int]:
    c = store.connect()
    store.apply_schema(c)
    rows = pending(c, limit)
    writer, lock = Writer(model), threading.Lock()
    tally = {"written": 0, "unusable": 0, "failed": 0, "in_tokens": 0, "out_tokens": 0}

    def one(row):
        try:
            card, tin, tout = writer.write(row)
        except Exception as error:  # noqa: BLE001 - one bad call must not stop the batch
            with lock:
                tally["failed"] += 1
            print(f"! {row['vid']}: {str(error)[:160]}", flush=True)
            return
        with lock:
            tally["in_tokens"] += tin
            tally["out_tokens"] += tout
            if card is None:
                tally["unusable"] += 1
                return
            with c.cursor() as cur:
                cur.execute("""
                    insert into catalog_overview (vid, summary, key_points, topic, level, model,
                                                  in_tokens, out_tokens)
                    values (%s, %s, %s, %s, %s, %s, %s, %s) on conflict (vid) do nothing""",
                            (row["vid"], card["summary"], card["key_points"], card["topic"],
                             card["level"], model, tin, tout))
            c.commit()
            tally["written"] += 1

    with ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(one, rows))
    return tally


def cost() -> dict[str, list[dict[str, Any]]]:
    with store.connect() as c, c.cursor() as cur:
        cur.execute("""select model, count(*) as cards, coalesce(sum(in_tokens), 0) as in_tokens,
                              coalesce(sum(out_tokens), 0) as out_tokens
                       from catalog_overview group by model""")
        return {"by_model": [dict(r) for r in cur.fetchall()]}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--limit", type=int)
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--model", default=os.environ.get("KEDU_OVERVIEW_MODEL", MODEL))
    ap.add_argument("--cost", action="store_true", help="print the usage so far and exit")
    a = ap.parse_args(argv)
    print(json.dumps(cost() if a.cost else run(a.limit, a.workers, a.model), default=str), flush=True)


if __name__ == "__main__":
    main()
