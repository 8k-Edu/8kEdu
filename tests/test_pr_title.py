import pytest

from scripts.check_pr_title import is_valid, main


@pytest.mark.parametrize(
    "title",
    [
        "feat: add widget search",
        "fix(app): open account menu from sidebar",
        "chore(deps-dev): bump @types/node",
        "refactor!: drop legacy endpoint",
        "feat(api)!: require auth",
        "docs: clarify setup",
        "test: cover parser",
        "ci: check PR titles",
        "perf(ingest): batch frame reads",
    ],
)
def test_accepts_conventional_titles(title: str) -> None:
    assert is_valid(title)


@pytest.mark.parametrize(
    "title",
    [
        "",
        "Update README",
        "Merge pull request #123 from 8k-Edu/dev",
        "merge: integrate origin/dev",
        "fix:no space",
        "fix: ",
        "fix:  two spaces",
        "fix(): empty scope",
        "fix(App): uppercase scope",
        "unknown: not a type",
        " fix: leading space",
        "fix: line\nbreak",
        "fix",
    ],
)
def test_rejects_non_conventional_titles(title: str) -> None:
    assert not is_valid(title)


def test_main_reads_argv(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PR_TITLE", raising=False)
    assert main(["fix: handle missing input"]) == 0
    assert main(["update readme"]) == 1


def test_main_reads_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PR_TITLE", "feat: add search")
    assert main([]) == 0
    monkeypatch.setenv("PR_TITLE", "add search")
    assert main([]) == 1
