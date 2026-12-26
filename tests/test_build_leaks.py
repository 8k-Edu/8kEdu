"""The build leak check refuses dotfiles, logs and locks anywhere in a built site."""
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "check-build.sh"
pytestmark = pytest.mark.skipif(shutil.which("bash") is None, reason="requires bash")


def check(directory):
    return subprocess.run(["bash", str(SCRIPT), str(directory)],
                          capture_output=True, text=True)


def test_a_clean_build_passes(tmp_path):
    (tmp_path / "index.html").write_text("<!doctype html>")

    result = check(tmp_path)

    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("name", [".env", "serve.log", "catalog.lock"])
def test_top_level_leaks_are_refused(tmp_path, name):
    (tmp_path / name).write_text("x")

    result = check(tmp_path)

    assert result.returncode == 1
    assert name in result.stderr


def test_a_nested_leak_is_refused(tmp_path):
    nested = tmp_path / "kCc8FmEb1nY"
    nested.mkdir()
    (nested / ".cloud_endpoint.json").write_text("{}")

    result = check(tmp_path)

    assert result.returncode == 1
    assert ".cloud_endpoint.json" in result.stderr
