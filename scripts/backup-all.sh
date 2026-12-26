#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
status=0
"$SCRIPT_DIR/backup-db.sh" || status=1
"$SCRIPT_DIR/backup-data.sh" || status=1
exit "$status"
