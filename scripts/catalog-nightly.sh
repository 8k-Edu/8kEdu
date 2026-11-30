#!/usr/bin/env bash
# Nightly slice of catalog transcript collection (see catalog/collect.py for the limits).
# crontab: 30 21 * * * /home/projects/8kEdu/scripts/catalog-nightly.sh
set -euo pipefail
cd "$(dirname "$0")/.."
export PATH="$HOME/.local/bin:$PATH"
uv run python -m catalog.collect run >> data/catalog-collect.log 2>&1
