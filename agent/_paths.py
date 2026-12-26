"""Containment checks for filesystem paths built from ids and filenames."""
import os
from pathlib import Path


def contained(base: Path, target: Path) -> Path:
    root_real = os.path.realpath(base)
    target_real = os.path.realpath(target)
    if not target_real.startswith(root_real + os.sep):
        raise ValueError(f"path escapes {base}: {target}")
    root = os.path.abspath(base)
    path = os.path.abspath(target)
    if path.startswith(root + os.sep):
        return Path(path)
    raise ValueError(f"path escapes {base}: {target}")


def file_within(path: Path) -> Path:
    candidate = Path(path)
    if ".." in candidate.parts or candidate.name in ("", ".", ".."):
        raise ValueError(f"unsafe path: {path}")
    return contained(candidate.parent, candidate)
