#!/usr/bin/env python3
"""Validate a pull request title against Conventional Commits."""
import os
import re
import sys

TYPES = ("feat", "fix", "docs", "refactor", "test", "chore", "ci", "perf")
TITLE_RE = re.compile(
    rf"({'|'.join(TYPES)})(\([a-z0-9][a-z0-9._/-]*\))?!?: \S.*"
)


def is_valid(title: str) -> bool:
    return TITLE_RE.fullmatch(title) is not None


def main(argv: list[str]) -> int:
    title = argv[0] if argv else os.environ.get("PR_TITLE", "")
    if is_valid(title):
        return 0
    print(f"Invalid PR title: {title!r}", file=sys.stderr)
    print(
        "Expected '<type>[(scope)][!]: <subject>' with type one of: "
        + ", ".join(TYPES),
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
