#!/usr/bin/env python3
"""Block PRs that add Markdown or code-comment context until a human accepts it."""
from __future__ import annotations

import html
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any

MARKER = "<!-- written-context-check -->"
CHECK_NAME = "Written context"
BOT_LOGIN = "github-actions[bot]"
ACK_TEXT = (
    "I accept that this added written context is necessary, cannot be expressed in code, "
    "and I am responsible for maintaining it."
)
CHECKBOX_RE = re.compile(
    rf"^\s*[-*]\s*\[(?P<mark>[ xX])\]\s*{re.escape(ACK_TEXT)}\s*$", re.MULTILINE
)
SHA_RE = re.compile(r"<!-- written-context-sha: ([0-9a-f]{40}) -->")
FILE_LIMIT = 50
COMMENT_THRESHOLD = 40
MARKDOWN_LINE_THRESHOLD = 3

MARKDOWN_SUFFIXES = (".md", ".mdx")
HASH_SUFFIXES = {".py": "python", ".sh": "shell", ".yml": "yaml", ".yaml": "yaml", ".toml": "toml"}
SLASH_SUFFIXES = {".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs"}
SQL_SUFFIXES = {".sql"}
CSS_SUFFIXES = {".css"}
HTML_SUFFIXES = {".html"}


@dataclass(frozen=True)
class Findings:
    new_markdown: tuple[str, ...]
    markdown_lines: tuple[tuple[str, int], ...]
    comment_chars: tuple[tuple[str, int], ...]

    @property
    def comment_total(self) -> int:
        return sum(chars for _, chars in self.comment_chars)

    @property
    def triggered(self) -> bool:
        return bool(
            self.new_markdown
            or self.markdown_lines
            or self.comment_total > COMMENT_THRESHOLD
        )


class GitHubAPI:
    def __init__(self, repo: str, token: str, api_url: str = "https://api.github.com"):
        self.repo = repo
        self.token = token
        self.api_url = api_url.rstrip("/")

    def request(
        self, method: str, path: str, body: dict[str, Any] | None = None
    ) -> Any:
        headers = {
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode()
        req = urllib.request.Request(
            f"{self.api_url}{path}", data=data, method=method, headers=headers
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as res:
                raw = res.read()
        except urllib.error.HTTPError as err:
            detail = err.read().decode(errors="replace")
            raise RuntimeError(
                f"GitHub API {method} {path} failed: {err.code} {detail[:500]}"
            ) from err
        return json.loads(raw) if raw else None

    def paginate(self, path: str) -> list[Any]:
        sep = "&" if "?" in path else "?"
        items: list[Any] = []
        page = 1
        while True:
            data = self.request("GET", f"{path}{sep}per_page=100&page={page}")
            if not isinstance(data, list):
                raise RuntimeError(f"GitHub API {path} did not return a list")
            items.extend(data)
            if len(data) < 100:
                return items
            page += 1

    def get_pr(self, number: int) -> dict[str, Any]:
        pr = self.request("GET", f"/repos/{self.repo}/pulls/{number}")
        if not isinstance(pr, dict):
            raise RuntimeError("GitHub API pulls.get did not return an object")
        return pr

    def list_files(self, number: int) -> list[dict[str, Any]]:
        files = self.paginate(f"/repos/{self.repo}/pulls/{number}/files")
        if not all(isinstance(item, dict) for item in files):
            raise RuntimeError("GitHub API pulls.listFiles returned a non-object")
        return files

    def list_comments(self, number: int) -> list[dict[str, Any]]:
        comments = self.paginate(f"/repos/{self.repo}/issues/{number}/comments")
        if not all(isinstance(item, dict) for item in comments):
            raise RuntimeError("GitHub API issues.listComments returned a non-object")
        return comments

    def find_sticky(self, number: int) -> dict[str, Any] | None:
        for comment in self.list_comments(number):
            user = comment.get("user") or {}
            body = comment.get("body") or ""
            if user.get("login") == BOT_LOGIN and body.startswith(MARKER):
                return comment
        return None

    def upsert_comment(self, number: int, existing: dict[str, Any] | None, body: str) -> None:
        if existing is not None:
            if existing.get("body") != body:
                self.request(
                    "PATCH",
                    f"/repos/{self.repo}/issues/comments/{existing['id']}",
                    {"body": body},
                )
            return
        self.request(
            "POST",
            f"/repos/{self.repo}/issues/{number}/comments",
            {"body": body},
        )

    def delete_comment(self, existing: dict[str, Any] | None) -> None:
        if existing is not None:
            self.request("DELETE", f"/repos/{self.repo}/issues/comments/{existing['id']}")

    def upsert_check_run(
        self, sha: str, conclusion: str, title: str, summary: str
    ) -> None:
        query = urllib.parse.urlencode({"check_name": CHECK_NAME, "per_page": 100})
        data = self.request(
            "GET", f"/repos/{self.repo}/commits/{sha}/check-runs?{query}"
        )
        runs = data.get("check_runs", []) if isinstance(data, dict) else []
        existing = next(
            (run for run in runs if isinstance(run, dict) and run.get("name") == CHECK_NAME),
            None,
        )
        payload = {
            "status": "completed",
            "conclusion": conclusion,
            "output": {"title": title, "summary": summary},
        }
        if existing is not None:
            self.request(
                "PATCH",
                f"/repos/{self.repo}/check-runs/{existing['id']}",
                payload,
            )
        else:
            self.request(
                "POST",
                f"/repos/{self.repo}/check-runs",
                {"name": CHECK_NAME, "head_sha": sha, **payload},
            )

    def can_acknowledge(self, actor: str, pr_author: str) -> bool:
        if actor == pr_author:
            return True
        try:
            permission = self.request(
                "GET",
                f"/repos/{self.repo}/collaborators/{urllib.parse.quote(actor, safe='')}/permission",
            )
        except RuntimeError:
            return False
        return isinstance(permission, dict) and permission.get("permission") in {
            "admin",
            "maintain",
            "write",
        }


@dataclass
class _CommentScanner:
    line_tokens: tuple[str, ...] = ()
    block_pairs: tuple[tuple[str, str], ...] = ()
    quotes: tuple[str, ...] = ()
    triple_quotes: bool = False
    hash_needs_space: bool = False
    skip_shebang: bool = False
    block_end: str | None = None
    triple: str | None = None

    def feed(self, text: str, count: bool) -> int:
        total = 0
        i = 0
        n = len(text)
        quote: str | None = None
        while i < n:
            if self.block_end is not None:
                end = self.block_end
                j = text.find(end, i)
                if j == -1:
                    if count:
                        total += n - i
                    i = n
                    continue
                if count:
                    total += j + len(end) - i
                i = j + len(end)
                self.block_end = None
                continue
            if self.triple is not None:
                j = text.find(self.triple, i)
                if j == -1:
                    i = n
                    continue
                i = j + 3
                self.triple = None
                continue
            ch = text[i]
            if quote is not None:
                if ch == "\\" and quote != "'":
                    i += 2
                    continue
                if ch == quote:
                    quote = None
                i += 1
                continue
            if self.triple_quotes and (text.startswith('"""', i) or text.startswith("'''", i)):
                self.triple = text[i : i + 3]
                i += 3
                continue
            if ch in self.quotes:
                quote = ch
                i += 1
                continue
            block_hit = False
            for start, end in self.block_pairs:
                if text.startswith(start, i):
                    j = text.find(end, i + len(start))
                    if j == -1:
                        self.block_end = end
                        if count:
                            total += n - i
                        i = n
                    else:
                        if count:
                            total += j + len(end) - i
                        i = j + len(end)
                    block_hit = True
                    break
            if block_hit:
                continue
            line_hit = False
            for token in self.line_tokens:
                if not text.startswith(token, i):
                    continue
                if self.hash_needs_space and i > 0 and not text[i - 1].isspace():
                    continue
                line_hit = True
                break
            if not line_hit:
                i += 1
                continue
            if self.skip_shebang and i == 0 and text.startswith("#!"):
                i = n
            else:
                if count:
                    total += n - i
                i = n
        return total


def _scanner_for(path: str) -> _CommentScanner | None:
    lower = path.lower()
    suffix = "." + lower.rsplit(".", 1)[-1] if "." in lower else ""
    if suffix in HASH_SUFFIXES:
        kind = HASH_SUFFIXES[suffix]
        return _CommentScanner(
            line_tokens=("#",),
            quotes=("'", '"'),
            triple_quotes=kind == "python",
            hash_needs_space=kind in {"yaml", "shell"},
            skip_shebang=kind == "shell",
        )
    if suffix in SLASH_SUFFIXES:
        return _CommentScanner(
            line_tokens=("//",),
            block_pairs=(("/*", "*/"),),
            quotes=("'", '"', "`"),
        )
    if suffix in SQL_SUFFIXES:
        return _CommentScanner(
            line_tokens=("--",), block_pairs=(("/*", "*/"),), quotes=("'", '"')
        )
    if suffix in CSS_SUFFIXES:
        return _CommentScanner(block_pairs=(("/*", "*/"),), quotes=("'", '"'))
    if suffix in HTML_SUFFIXES:
        return _CommentScanner(block_pairs=(("<!--", "-->"),))
    return None


def is_markdown(path: str) -> bool:
    return path.lower().endswith(MARKDOWN_SUFFIXES)


def _patch_lines(patch: str):
    in_hunk = False
    for line in patch.splitlines():
        if line.startswith("@@"):
            in_hunk = True
            continue
        if not in_hunk or not line:
            continue
        if line[0] == "+":
            yield "add", line[1:]
        elif line[0] == " ":
            yield "ctx", line[1:]
        elif line[0] == "-":
            yield "del", line[1:]


def markdown_added_lines(patch: str | None) -> int:
    if patch is None or patch == "":
        return 0
    total = 0
    for kind, text in _patch_lines(patch):
        if kind != "add":
            continue
        stripped = text.strip()
        if not stripped:
            continue
        if stripped.startswith("```") or stripped.startswith("~~~"):
            continue
        total += 1
    return total


def comment_chars_in_patch(path: str, patch: str | None) -> int:
    if patch is None or patch == "":
        return 0
    scanner = _scanner_for(path)
    if scanner is None:
        return 0
    total = 0
    for kind, text in _patch_lines(patch):
        if kind == "del":
            continue
        total += scanner.feed(text, count=kind == "add")
    return total


def is_new_markdown(file: dict[str, Any]) -> bool:
    filename = str(file.get("filename") or "")
    if not is_markdown(filename):
        return False
    status = file.get("status")
    if status in {"added", "copied"}:
        return True
    return bool(status == "renamed" and not is_markdown(str(file.get("previous_filename") or "")))


def evaluate_files(files: list[dict[str, Any]]) -> Findings:
    new_markdown: list[str] = []
    markdown_lines: list[tuple[str, int]] = []
    comment_chars: list[tuple[str, int]] = []
    for file in files:
        filename = str(file.get("filename") or "")
        if not filename or file.get("status") == "removed":
            continue
        patch = file.get("patch") if isinstance(file.get("patch"), str) else None
        if is_new_markdown(file):
            new_markdown.append(filename)
            continue
        if is_markdown(filename):
            added = markdown_added_lines(patch)
            if added >= MARKDOWN_LINE_THRESHOLD:
                markdown_lines.append((filename, added))
            continue
        chars = comment_chars_in_patch(filename, patch)
        if chars > 0:
            comment_chars.append((filename, chars))
    comment_chars.sort(key=lambda item: (-item[1], item[0]))
    return Findings(tuple(new_markdown), tuple(markdown_lines), tuple(comment_chars))


def _escape_path(path: str) -> str:
    return f"<code>{html.escape(path)}</code>"


def _list_lines(items: list[str]) -> list[str]:
    lines = items[:FILE_LIMIT]
    if len(items) > FILE_LIMIT:
        lines.append(f"- _and {len(items) - FILE_LIMIT} more_")
    return lines


def build_body(
    findings: Findings, sha: str, acknowledged: bool, acknowledged_actor: str | None = None
) -> str:
    lines = [
        MARKER,
        f"<!-- written-context-sha: {sha} -->",
        "## Written context added — acknowledgment required",
        "",
    ]
    if findings.new_markdown:
        lines.append("**New Markdown files**")
        lines.extend(_list_lines([f"- {_escape_path(p)}" for p in findings.new_markdown]))
        lines.append("")
    if findings.markdown_lines:
        lines.append("**Existing Markdown additions (3+ non-blank, non-fence lines)**")
        lines.extend(
            _list_lines([f"- {_escape_path(p)} (+{n} lines)" for p, n in findings.markdown_lines])
        )
        lines.append("")
    if findings.comment_total > COMMENT_THRESHOLD:
        lines.append(f"**Code comment additions (total {findings.comment_total} characters)**")
        lines.extend(
            _list_lines([f"- {_escape_path(p)} (+{n} chars)" for p, n in findings.comment_chars])
        )
        lines.append("")
    lines.extend(
        [
            "This written context can drift or poison future work. Encode it in code, file "
            "structure, types, APIs, tests, or verifiable checks when possible.",
            "",
            "The PR author or anyone with write access can accept it by checking the box "
            "(edit this comment, or acknowledge with `gh`). A new push resets the check.",
            "",
            f"- [{'x' if acknowledged else ' '}] {ACK_TEXT}",
        ]
    )
    if acknowledged and acknowledged_actor is not None:
        lines.extend(["", f"_Acknowledged for `{sha}` by @{acknowledged_actor}._"])
    return "\n".join(lines)


def comment_sha(body: str) -> str | None:
    match = SHA_RE.search(body)
    return str(match.group(1)) if match else None


def is_acknowledged(body: str, sha: str) -> bool:
    if not body.startswith(MARKER) or comment_sha(body) != sha:
        return False
    return any(match.group("mark") in {"x", "X"} for match in CHECKBOX_RE.finditer(body))


def handle_pr(api: GitHubAPI, number: int) -> None:
    pr = api.get_pr(number)
    head_sha = str((pr.get("head") or {}).get("sha") or "")
    if not head_sha:
        raise RuntimeError("Pull request has no head SHA")
    files = api.list_files(number)
    expected = pr.get("changed_files")
    if not isinstance(expected, int) or len(files) != expected:
        raise RuntimeError(
            f"Changed-file list is incomplete ({len(files)} of {expected})"
        )
    findings = evaluate_files(files)
    existing = api.find_sticky(number)
    if not findings.triggered:
        api.delete_comment(existing)
        api.upsert_check_run(
            head_sha,
            "success",
            "No added written context",
            "No new Markdown, Markdown additions, or code comments over threshold.",
        )
        return
    acknowledged = bool(existing and is_acknowledged(str(existing.get("body") or ""), head_sha))
    if not acknowledged:
        api.upsert_comment(number, existing, build_body(findings, head_sha, False))
    api.upsert_check_run(
        head_sha,
        "success" if acknowledged else "failure",
        "Written context acknowledged" if acknowledged else "Written context needs acknowledgment",
        build_body(findings, head_sha, acknowledged),
    )


def handle_comment(api: GitHubAPI, event: dict[str, Any]) -> None:
    comment = event.get("comment") or {}
    body = str(comment.get("body") or "")
    user = comment.get("user") or {}
    if user.get("login") != BOT_LOGIN or not body.startswith(MARKER):
        return
    issue = event.get("issue") or {}
    if "pull_request" not in issue:
        return
    number = issue.get("number")
    if not isinstance(number, int):
        raise RuntimeError("Issue payload has no number")
    pr = api.get_pr(number)
    head_sha = str((pr.get("head") or {}).get("sha") or "")
    files = api.list_files(number)
    findings = evaluate_files(files)
    if not findings.triggered:
        api.delete_comment(api.find_sticky(number))
        api.upsert_check_run(
            head_sha, "success", "No added written context", "No written context above threshold."
        )
        return
    actor = str((event.get("sender") or {}).get("login") or "")
    author = str((pr.get("user") or {}).get("login") or "")
    sha_ok = comment_sha(body) == head_sha
    checked = is_acknowledged(body, head_sha)
    allowed = checked and sha_ok and bool(actor) and api.can_acknowledge(actor, author)
    if allowed:
        api.upsert_check_run(
            head_sha,
            "success",
            "Written context acknowledged",
            build_body(findings, head_sha, True, actor),
        )
    else:
        api.upsert_check_run(
            head_sha,
            "failure",
            "Written context needs acknowledgment",
            build_body(findings, head_sha, False),
        )


def main() -> int:
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    token = os.environ.get("GITHUB_TOKEN", "")
    event_name = os.environ.get("EVENT_NAME", "")
    event_path = os.environ.get("GITHUB_EVENT_PATH", "")
    api_url = os.environ.get("GITHUB_API_URL", "https://api.github.com")
    if not repo or not token or not event_path:
        print("Missing GITHUB_REPOSITORY, GITHUB_TOKEN, or GITHUB_EVENT_PATH", file=sys.stderr)
        return 1
    with open(event_path, encoding="utf-8") as handle:
        event = json.load(handle)
    api = GitHubAPI(repo, token, api_url)
    try:
        if event_name == "pull_request_target":
            number = (event.get("pull_request") or {}).get("number")
            if not isinstance(number, int):
                raise RuntimeError("Pull request payload has no number")
            handle_pr(api, number)
        elif event_name == "issue_comment":
            handle_comment(api, event)
        else:
            print(f"Unsupported event: {event_name}", file=sys.stderr)
            return 1
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
