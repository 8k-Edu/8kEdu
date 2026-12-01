#!/usr/bin/env bash
# Nightly slice of catalog transcript collection (see catalog/collect.py for the limits).
# crontab: 30 21 * * * /home/projects/8kEdu/scripts/catalog-nightly.sh
set -euo pipefail
cd "$(dirname "$0")/.."
export PATH="$HOME/.local/bin:$PATH"
uv run python -m catalog.collect run >> data/catalog-collect.log 2>&1
# Cards for whatever was collected: the Claude subscription, not the proxy, so no window applies.
uv run python -m catalog.overview >> data/catalog-overview.log 2>&1 || true
