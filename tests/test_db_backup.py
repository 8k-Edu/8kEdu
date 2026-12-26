"""Hermetic checks for scripts/backup-db.sh and scripts/restore-db.sh. No Postgres."""

import gzip
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
LIB = ROOT / "scripts" / "db-backup-lib.sh"
BACKUP = ROOT / "scripts" / "backup-db.sh"
RESTORE = ROOT / "scripts" / "restore-db.sh"


def run_bash(command, *args):
    return subprocess.run(
        ["bash", "-c", command, "db-test", *(str(a) for a in args)],
        capture_output=True, text=True, cwd=ROOT,
    )


def run_script(script, *args, env=None):
    return subprocess.run(
        ["bash", str(script), *(str(a) for a in args)],
        capture_output=True, text=True, cwd=ROOT, env=env,
    )


def blank_env(tmp_path):
    env = os.environ.copy()
    env["KEDU_ENV_FILE"] = str(tmp_path / "missing.env")
    env.pop("SUPABASE_DB_URL", None)
    env.pop("BACKUP_DB_URL", None)
    env.pop("RESTORE_DB_URL", None)
    return env


def test_prune_keeps_newest_and_ignores_other_files(tmp_path):
    names = [f"kedu-2026010{i}T030000Z.sql.gz" for i in range(1, 6)]
    for name in names:
        (tmp_path / name).write_bytes(b"dump")
    (tmp_path / "README").write_text("keep")
    (tmp_path / "kedu-notes.txt").write_text("keep")

    result = run_bash('source "$1"; prune_backups "$2" 2', LIB, tmp_path)

    assert result.returncode == 0, result.stderr
    left = sorted(p.name for p in tmp_path.glob("kedu-*.sql.gz"))
    assert left == sorted(names[-2:])
    assert (tmp_path / "README").exists()
    assert (tmp_path / "kedu-notes.txt").exists()


def test_prune_rejects_non_positive_retention(tmp_path):
    (tmp_path / "kedu-20260101T030000Z.sql.gz").write_bytes(b"dump")

    result = run_bash('source "$1"; prune_backups "$2" 0', LIB, tmp_path)

    assert result.returncode != 0
    assert "positive integer" in result.stderr
    assert (tmp_path / "kedu-20260101T030000Z.sql.gz").exists()


def test_redact_url_hides_credentials():
    result = run_bash(
        'source "$1"; db_redact_url "$2"', LIB,
        "postgresql://user:s3cret@db.example:5432/postgres",
    )

    assert result.returncode == 0, result.stderr
    assert "s3cret" not in result.stdout
    assert "***" in result.stdout
    assert "db.example" in result.stdout


@pytest.mark.parametrize("script", [LIB, BACKUP, RESTORE])
def test_scripts_parse(script):
    result = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_backup_reads_knobs_from_env_file(tmp_path):
    dump_dir = tmp_path / "from-env"
    env_file = tmp_path / "env"
    env_file.write_text(
        f'BACKUP_DB_URL="postgresql://user:s3cret@db.example:5432/postgres"\n'
        f"KEDU_BACKUP_DIR={dump_dir}\n"
        "KEDU_BACKUP_KEEP=5\n"
        f"KEDU_PG_DUMP={shutil.which('true')}\n"
    )
    env = blank_env(tmp_path)
    env["KEDU_ENV_FILE"] = str(env_file)

    result = run_script(BACKUP, "--dry-run", env=env)

    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    assert "s3cret" not in output
    assert str(dump_dir) in output
    assert "retention: 5" in output


@pytest.mark.skipif(shutil.which("pg_dump") is None, reason="postgresql-client not installed")
def test_backup_dry_run_validates_without_writing_or_leaking_the_url(tmp_path):
    env = blank_env(tmp_path)
    env.update({
        "BACKUP_DB_URL": "postgresql://user:s3cret@db.example:5432/postgres",
        "KEDU_BACKUP_DIR": str(tmp_path / "dumps"),
        "KEDU_BACKUP_KEEP": "3",
    })

    result = run_script(BACKUP, "--dry-run", env=env)

    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    assert "s3cret" not in output
    assert str(tmp_path / "dumps") in output
    assert "retention: 3" in output
    assert not (tmp_path / "dumps").exists()


def test_restore_refuses_without_restore_db_url(tmp_path):
    dump = tmp_path / "dump.sql.gz"
    with gzip.open(dump, "wt") as fh:
        fh.write("select 1;\n")

    result = run_script(RESTORE, dump, env=blank_env(tmp_path))

    assert result.returncode != 0
    assert "RESTORE_DB_URL is required" in result.stderr


def test_restore_refuses_the_source_database(tmp_path):
    dump = tmp_path / "dump.sql.gz"
    with gzip.open(dump, "wt") as fh:
        fh.write("select 1;\n")
    url = "postgresql://user:s3cret@db.example:5432/postgres"
    env = blank_env(tmp_path)
    env.update({"SUPABASE_DB_URL": url, "RESTORE_DB_URL": url})

    result = run_script(RESTORE, dump, env=env)

    assert result.returncode != 0
    assert "refusing to restore over the source database" in result.stderr
    assert "s3cret" not in result.stdout + result.stderr


@pytest.mark.skipif(shutil.which("psql") is None, reason="postgresql-client not installed")
def test_restore_dry_run_redacts_target_and_does_not_connect(tmp_path):
    dump = tmp_path / "dump.sql.gz"
    with gzip.open(dump, "wt") as fh:
        fh.write("select 1;\n")
    env = blank_env(tmp_path)
    env["RESTORE_DB_URL"] = "postgresql://user:s3cret@scratch.example:5432/kedu_restore"

    result = run_script(RESTORE, "--dry-run", dump, env=env)

    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    assert "s3cret" not in output
    assert "scratch.example" in output
    assert "nothing restored" in output
