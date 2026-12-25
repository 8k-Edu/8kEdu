import importlib.util
import sys
from pathlib import Path
from typing import Any

MODULE_PATH = Path(__file__).resolve().parent.parent / ".github" / "scripts" / "written_context_check.py"
_spec = importlib.util.spec_from_file_location("written_context_check", MODULE_PATH)
assert _spec is not None and _spec.loader is not None
written_context: Any = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = written_context
_spec.loader.exec_module(written_context)


def patch(*lines: str) -> str:
    body = "\n".join(lines)
    return f"@@ -1,3 +1,3 @@\n{body}"


def md_file(name: str, *added: str, status: str = "added") -> dict[str, Any]:
    return {
        "filename": name,
        "status": status,
        "patch": patch(*(f"+{line}" for line in added)),
    }


def test_new_markdown_triggers_even_when_empty():
    findings = written_context.evaluate_files([md_file("docs/new.md")])
    assert findings.new_markdown == ("docs/new.md",)
    assert findings.triggered


def test_mdx_and_copied_and_renamed_from_non_markdown_are_new():
    files = [
        md_file("guide.mdx"),
        {"filename": "b.md", "status": "copied", "patch": ""},
        {"filename": "c.md", "status": "renamed", "previous_filename": "c.txt", "patch": ""},
    ]
    findings = written_context.evaluate_files(files)
    assert findings.new_markdown == ("guide.mdx", "b.md", "c.md")


def test_renamed_markdown_is_existing_not_new():
    files = [
        {
            "filename": "docs/new.md",
            "previous_filename": "docs/old.md",
            "status": "renamed",
            "patch": patch("+one", "+two"),
        }
    ]
    findings = written_context.evaluate_files(files)
    assert findings.new_markdown == ()
    assert findings.markdown_lines == ()
    assert not findings.triggered


def test_markdown_added_lines_skip_blank_and_fences():
    patch_text = patch(
        "+",
        "+   ",
        "+```python",
        "+x = 1",
        "+```",
        "+~~~",
        "+actual prose",
    )
    assert written_context.markdown_added_lines(patch_text) == 2


def test_existing_markdown_needs_three_nonblank_nonfence_lines():
    below = md_file("docs/a.md", "one", "", "two", "```", status="modified")
    at = md_file("docs/a.md", "one", "two", "three", status="modified")
    assert not written_context.evaluate_files([below]).triggered
    findings = written_context.evaluate_files([at])
    assert findings.markdown_lines == (("docs/a.md", 3),)
    assert findings.triggered


def test_markdown_mdx_existing_additions_count():
    findings = written_context.evaluate_files(
        [md_file("guide.mdx", "one", "two", "three", status="modified")]
    )
    assert findings.markdown_lines == (("guide.mdx", 3),)


def test_python_comments_count_text_and_delimiters_but_not_strings_or_docstrings():
    text = patch(
        '+"""not a comment"""',
        "+value = '# not a comment'  # real note",
        "+x = 1  #",
        "+# another",
    )
    assert written_context.comment_chars_in_patch("a.py", text) == len("# real note") + len("#") + len("# another")


def test_comment_delimiters_are_counted():
    assert written_context.comment_chars_in_patch("a.py", patch("+# abc")) == 5
    assert written_context.comment_chars_in_patch("a.js", patch("+// abc")) == 6
    assert written_context.comment_chars_in_patch("a.sql", patch("+-- abc")) == 6


def test_js_block_comments_track_state_across_lines_and_context():
    text = patch(
        "+const a = 1;",
        "+/* start",
        "+middle",
        "-const old = 1;",
        "+end */ const b = 2;",
        '+const s = "/* not a comment */";',
    )
    chars = written_context.comment_chars_in_patch("a.tsx", text)
    assert chars == len("/* start") + len("middle") + len("end */")


def test_block_state_from_context_counts_only_added_lines():
    text = patch(
        " /* existing block",
        "+added inside",
        "*/",
        "+// outside",
    )
    chars = written_context.comment_chars_in_patch("a.js", text)
    assert chars == len("added inside") + len("// outside")


def test_comment_languages_and_strings():
    assert written_context.comment_chars_in_patch("a.sh", patch("+#!/bin/sh", "+# note")) == len("# note")
    assert written_context.comment_chars_in_patch("a.yml", patch("+url: http://x#frag", "+# note")) == len("# note")
    assert written_context.comment_chars_in_patch("a.toml", patch("+key = '# string'", "+# note")) == len("# note")
    assert written_context.comment_chars_in_patch("a.css", patch("+/* note */")) == len("/* note */")
    assert written_context.comment_chars_in_patch("a.html", patch("+<!-- note -->")) == len("<!-- note -->")
    assert written_context.comment_chars_in_patch("a.json", patch("+// fake")) == 0


def test_comment_threshold_is_strictly_more_than_40_characters():
    forty = "#" + "x" * 39
    forty_one = "#" + "x" * 40
    below = {"filename": "a.py", "status": "modified", "patch": patch(f"+{forty}")}
    above = {"filename": "a.py", "status": "modified", "patch": patch(f"+{forty_one}")}
    assert not written_context.evaluate_files([below]).triggered
    findings = written_context.evaluate_files([above])
    assert findings.comment_total == 41
    assert findings.triggered


def test_comments_sum_across_files():
    files = [
        {"filename": "a.py", "status": "modified", "patch": patch("+#" + "x" * 20)},
        {"filename": "b.js", "status": "modified", "patch": patch("+//" + "x" * 20)},
    ]
    findings = written_context.evaluate_files(files)
    assert findings.comment_total == 43
    assert findings.triggered


def test_deleted_comments_do_not_count():
    files = [{"filename": "a.py", "status": "modified", "patch": patch("-#" + "x" * 80)}]
    assert not written_context.evaluate_files(files).triggered


def test_ack_requires_matching_sha_and_checked_box():
    findings = written_context.Findings(("docs/a.md",), (), ())
    sha = "a" * 40
    body = written_context.build_body(findings, sha, False)
    assert body.startswith(written_context.MARKER)
    assert written_context.comment_sha(body) == sha
    assert not written_context.is_acknowledged(body, sha)
    checked = body.replace("- [ ] ", "- [x] ")
    assert written_context.is_acknowledged(checked, sha)
    assert not written_context.is_acknowledged(checked, "b" * 40)
    assert written_context.is_acknowledged(body.replace("- [ ] ", "- [X] "), sha)
    unchecked = checked.replace("- [x] ", "- [ ] ")
    assert not written_context.is_acknowledged(unchecked, sha)
    assert not written_context.is_acknowledged(checked.replace(written_context.MARKER, ""), sha)


class FakeAPI(written_context.GitHubAPI):
    def __init__(
        self,
        sha: str = "a" * 40,
        author: str = "alice",
        files: list[dict[str, Any]] | None = None,
        permission: str = "read",
        comment: dict[str, Any] | None = None,
    ) -> None:
        self.sha = sha
        self.author = author
        self.files = files or []
        self.permission = permission
        self.comment: dict[str, Any] | None = comment
        self.runs: list[dict[str, Any]] = []
        self.deleted = False

    def get_pr(self, number: int) -> dict[str, Any]:
        return {
            "head": {"sha": self.sha},
            "changed_files": len(self.files),
            "user": {"login": self.author},
        }

    def list_files(self, number: int) -> list[dict[str, Any]]:
        return self.files

    def find_sticky(self, number: int) -> dict[str, Any] | None:
        return self.comment

    def upsert_comment(self, number: int, existing: dict[str, Any] | None, body: str) -> None:
        if existing is None:
            self.comment = {"body": body, "id": 1}
        else:
            existing["body"] = body

    def delete_comment(self, existing: dict[str, Any] | None) -> None:
        if existing is not None:
            self.deleted = True
            self.comment = None

    def upsert_check_run(self, sha: str, conclusion: str, title: str, summary: str) -> None:
        self.runs.append({"sha": sha, "conclusion": conclusion, "title": title})

    def can_acknowledge(self, actor: str, pr_author: str) -> bool:
        return actor == pr_author or self.permission in {"admin", "maintain", "write"}


def comment_event(api: FakeAPI, actor: str) -> dict[str, Any]:
    assert api.comment is not None
    return {
        "comment": {"body": api.comment["body"], "user": {"login": written_context.BOT_LOGIN}},
        "issue": {"number": 1, "pull_request": {}},
        "sender": {"login": actor},
    }


def test_pr_blocks_then_ack_passes_and_new_sha_resets():
    api = FakeAPI(files=[md_file("docs/new.md")])
    written_context.handle_pr(api, 1)
    assert api.comment is not None
    assert not written_context.is_acknowledged(api.comment["body"], api.sha)
    assert api.runs[-1]["conclusion"] == "failure"

    api.comment["body"] = api.comment["body"].replace("- [ ] ", "- [x] ")
    written_context.handle_comment(api, comment_event(api, "alice"))
    assert api.runs[-1]["conclusion"] == "success"

    api.sha = "b" * 40
    written_context.handle_pr(api, 1)
    assert api.comment is not None
    assert written_context.comment_sha(api.comment["body"]) == api.sha
    assert not written_context.is_acknowledged(api.comment["body"], api.sha)
    assert api.runs[-1]["conclusion"] == "failure"


def test_comment_ack_rejects_non_author_without_write_access():
    api = FakeAPI(files=[md_file("docs/new.md")])
    written_context.handle_pr(api, 1)
    assert api.comment is not None
    api.comment["body"] = api.comment["body"].replace("- [ ] ", "- [x] ")
    written_context.handle_comment(api, comment_event(api, "mallory"))
    assert api.runs[-1]["conclusion"] == "failure"


def test_clean_pr_clears_sticky_comment():
    api = FakeAPI(files=[], comment={"body": written_context.MARKER, "id": 1})
    written_context.handle_pr(api, 1)
    assert api.deleted
    assert api.comment is None
    assert api.runs[-1]["conclusion"] == "success"
