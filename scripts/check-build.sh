#!/usr/bin/env bash
# Usage: scripts/check-build.sh <build-dir>...
# Fails when a built site holds anything that must never be served: dotfiles (a build once
# shipped data/.cloud_endpoint.json with an API key), logs, or lock files. Recursive on
# purpose: vite.config.js strips these only two levels deep. Used by deploy.sh and CI.
set -euo pipefail
[ $# -gt 0 ] || { echo "usage: $0 <build-dir>..." >&2; exit 2; }
status=0
for dir in "$@"; do
  [ -d "$dir" ] || { echo "check-build: no such build dir: $dir" >&2; exit 2; }
  leaks=$(find "$dir" -mindepth 1 \( -name '.*' -o -name '*.log' -o -name '*.lock' \) -print)
  if [ -n "$leaks" ]; then
    echo "check-build: refusing $dir, it contains:" >&2
    printf '%s\n' "$leaks" | sed 's/^/  /' >&2
    status=1
  else
    echo "check-build: $dir is clean"
  fi
done
exit $status
