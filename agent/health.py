"""Liveness payload shared by serve.py and agent/api.py."""
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_STARTED = time.monotonic()


def payload() -> dict[str, object]:
    body: dict[str, object] = {"ok": True}
    try:
        sha = (ROOT / "data" / ".deployed-sha").read_text().strip()
    except OSError:
        sha = ""
    if sha:
        body["sha"] = sha
    body["uptime"] = round(time.monotonic() - _STARTED, 3)
    return body
