"""Hermetic checks for scripts/backup-data.sh."""

import os
import shutil
import subprocess
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
BACKUP = ROOT / "scripts" / "backup-data.sh"


def run_script(*args, env=None):
    return subprocess.run(
        ["bash", str(BACKUP), *(str(a) for a in args)],
        capture_output=True, text=True, cwd=ROOT, env=env,
    )


def blank_env(tmp_path):
    env = os.environ.copy()
    env["KEDU_ENV_FILE"] = str(tmp_path / "missing.env")
    env["COPYFILE_DISABLE"] = "1"
    for key in (
        "KEDU_DATA_BACKUP_DIR",
        "KEDU_DATA_BACKUP_KEEP",
        "KEDU_DATA_DIR",
    ):
        env.pop(key, None)
    return env


def seed_data(root):
    (root / "abc").mkdir()
    (root / "abc" / "user_concepts.json").write_text("[]")
    (root / "abc" / "user_concepts.corrupt.json").write_text("{}")
    (root / "abc" / "frames").mkdir()
    (root / "abc" / "frames" / "f.jpg").write_bytes(b"frame")
    (root / "abc" / "video.mp4").write_bytes(b"video")
    (root / "flags.json").write_text("{}")
    (root / "flags.json.tmp").write_text("{}")
    (root / "xposts.jsonl").write_text("{}\n")
    (root / "catalog-raw").mkdir()
    (root / "catalog-raw" / "items.jsonl").write_text("x\n")
    (root / ".uploads").mkdir()
    (root / ".uploads" / "partial").write_bytes(b"upload")


def test_archives_runtime_state_only(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    seed_data(data)
    out = tmp_path / "archives"
    env = blank_env(tmp_path)
    env["KEDU_DATA_DIR"] = str(data)

    result = run_script("--dir", out, env=env)

    assert result.returncode == 0, result.stdout + result.stderr
    archives = list(out.glob("data-*.tar.gz"))
    assert len(archives) == 1
    assert archives[0].stat().st_mode & 0o777 == 0o600
    assert not list(out.glob(".*.partial.*"))
    with tarfile.open(archives[0], "r:gz") as archive:
        names = sorted(archive.getnames())
    assert names == [
        "abc/user_concepts.corrupt.json",
        "abc/user_concepts.json",
        "catalog-raw",
        "catalog-raw/items.jsonl",
        "flags.json",
        "flags.json.tmp",
        "xposts.jsonl",
    ]

def test_prunes_old_archives_and_keeps_unrelated_files(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    seed_data(data)
    out = tmp_path / "archives"
    out.mkdir()
    old = [f"data-2026010{i}T030000Z.tar.gz" for i in range(1, 5)]
    for name in old:
        (out / name).write_bytes(b"old")
    (out / "notes.txt").write_text("keep")
    env = blank_env(tmp_path)
    env["KEDU_DATA_DIR"] = str(data)

    result = run_script("--dir", out, "--keep", "2", env=env)

    assert result.returncode == 0, result.stdout + result.stderr
    left = sorted(p.name for p in out.glob("data-*.tar.gz"))
    assert len(left) == 2
    assert old[-1] in left
    assert not set(old[:-1]) & set(left)
    assert (out / "notes.txt").exists()


def test_dry_run_lists_files_without_writing(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    seed_data(data)
    out = tmp_path / "archives"
    env = blank_env(tmp_path)
    env["KEDU_DATA_DIR"] = str(data)

    result = run_script("--dry-run", "--dir", out, env=env)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "paths: 6" in result.stdout
    assert "abc/user_concepts.json" in result.stdout
    assert "frames" not in result.stdout
    assert not out.exists()


def test_script_parses():
    for script in [BACKUP, ROOT / "scripts" / "backup-all.sh"]:
        result = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True)
        assert result.returncode == 0, result.stderr
