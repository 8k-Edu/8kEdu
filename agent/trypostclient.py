"""Post through our self-hosted TryPost to every channel connected there (Bluesky, Mastodon,
LinkedIn, X, ...), with the same interface as agent/xclient.XClient so agent/xpost.py can use
either one.

TryPost holds the platform credentials; we hold only a workspace API key (TRYPOST_API_KEY,
made in TryPost under Settings -> API keys) and its base URL (TRYPOST_URL). Dry-run unless
told otherwise, exactly like XClient: without `live=True` nothing leaves the machine.

One post per connected account: create a draft, attach the keyframe, then flip it to
"publishing", so a failed image upload still leaves a text post rather than nothing.
"""
import json
import os
import urllib.error
from pathlib import Path
from typing import Any, Callable
from urllib.request import Request, urlopen

from agent.xclient import XError, _multipart

TIMEOUT_S = 60


def configured() -> bool:
    return bool(os.environ.get("TRYPOST_URL", "").strip()
                and os.environ.get("TRYPOST_API_KEY", "").strip())


class TryPostClient:
    def __init__(self, live: bool = False, log: Callable[[str], None] = print, opener=urlopen,
                 base: str | None = None, key: str | None = None):
        self.base = (base or os.environ.get("TRYPOST_URL", "")).strip().rstrip("/")
        self.key = (key or os.environ.get("TRYPOST_API_KEY", "")).strip()
        self.live = live
        self.log = log
        self._open = opener
        self._media: Path | None = None
        if live and not (self.base and self.key):
            raise XError("live posting through TryPost needs TRYPOST_URL and TRYPOST_API_KEY in .env")

    def _call(self, method: str, path: str, body: bytes | None = None,
              content_type: str = "application/json") -> dict[str, Any]:
        url = f"{self.base}/api{path}"
        req = Request(url, data=body, method=method, headers={
            "Authorization": f"Bearer {self.key}", "Accept": "application/json",
            **({"Content-Type": content_type} if body is not None else {})})
        try:
            with self._open(req, timeout=TIMEOUT_S) as r:
                return json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            detail = e.read()[:300].decode("utf-8", "replace")
            raise XError(f"TryPost {method} {path} -> HTTP {e.code}: {detail}") from e
        except (urllib.error.URLError, TimeoutError) as e:
            raise XError(f"TryPost {method} {path} failed: {e}") from e

    def accounts(self) -> list[dict[str, Any]]:
        """Connected channels that can post now (a disconnected one would only fail)."""
        rows = self._call("GET", "/social-accounts").get("data") or []
        return [a for a in rows if str(a.get("status", "")).lower() in ("connected", "active")]

    def upload_media(self, path: Path) -> str | None:
        # TryPost attaches media per post, so remember the file and attach it in post().
        self._media = Path(path)
        return None

    def post(self, text: str, media_ids: list[str] | None = None) -> dict[str, Any]:
        if not self.live:
            self.log("[trypost dry-run] " + json.dumps({
                "url": f"{self.base or '<TRYPOST_URL>'}/api/posts", "to": "every connected channel",
                "content": text, "media": self._media.name if self._media else None},
                ensure_ascii=False))
            return {"id": None, "text": text, "dry_run": True}
        accounts = self.accounts()
        if not accounts:
            raise XError("TryPost has no connected channel - connect one in its dashboard")
        ids, failures = [], []
        for account in accounts:
            where = f"{account.get('platform')}:{account.get('username')}"
            try:
                post = self._call("POST", "/posts", json.dumps({
                    "social_account_id": account["id"], "content": text,
                    "status": "draft"}).encode()).get("data") or {}
                if not post.get("id"):
                    raise XError(f"no post id in the reply: {str(post)[:200]}")
                if self._media:
                    try:
                        body, kind = _multipart("media", self._media)
                        self._call("POST", f"/posts/{post['id']}/media", body, kind)
                    except XError as e:  # a failed image shouldn't cost the post
                        self.log(f"[trypost] {where}: image not attached, posting text-only: {e}")
                self._call("PUT", f"/posts/{post['id']}",
                           json.dumps({"status": "publishing"}).encode())
                ids.append(post["id"])
                self.log(f"[trypost] {where}: queued for publishing ({post['id']})")
            except XError as e:
                failures.append(f"{where}: {e}")
                self.log(f"[trypost] {where} failed: {e}")
        if not ids:
            raise XError("every channel failed: " + " | ".join(failures)[:300])
        return {"id": ",".join(ids), "text": text, "dry_run": False, "failures": failures}


def client(live: bool, log: Callable[[str], None] = print):
    """TryPost when it is configured, else the direct X client."""
    if configured():
        return TryPostClient(live=live, log=log)
    from agent import xclient
    return xclient.XClient(live=live, log=log)
