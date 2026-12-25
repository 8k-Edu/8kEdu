#!/usr/bin/env python3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent import free_models


def run() -> int:
    try:
        catalog = free_models.fetch_catalog(force=True)
        models = free_models.configured_chain()
        problems = free_models.validate_chain(models, vision=True, catalog=catalog)
    except free_models.FreeModelError as error:
        print(f"FAIL: {error}", file=sys.stderr)
        return 1
    if problems:
        for model, reason in problems:
            print(f"FAIL {model}: {reason}", file=sys.stderr)
        return 1
    for model in models:
        print(f"OK {model}: zero-priced and image-capable")
    return 0


if __name__ == "__main__":
    raise SystemExit(run())
