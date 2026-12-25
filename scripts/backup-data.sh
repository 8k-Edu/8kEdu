#!/usr/bin/env bash
# Nightly archive of runtime state under data/. Safe for cron/systemd.
# See docs/DEPLOY_ON_SERVER.md "Data backups".
set -euo pipefail
umask 077

SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
ROOT=$(cd -- "$SCRIPT_DIR/.." && pwd)
# shellcheck source=scripts/db-backup-lib.sh
. "$SCRIPT_DIR/db-backup-lib.sh"

DIR=''
KEEP=''
DRY_RUN=0

usage() {
  cat <<'EOF'
usage: backup-data.sh [--dry-run] [--dir DIR] [--keep N]

  --dry-run   validate paths and list runtime files without writing
  --dir DIR   archive directory (default: KEDU_DATA_BACKUP_DIR or /home/ubuntu/src/8kEdu/backups/data)
  --keep N    newest archives to keep (default: KEDU_DATA_BACKUP_KEEP or 14)

Archives user_concepts*.json*, flags.json*, xposts.jsonl and catalog-raw/ from
KEDU_DATA_DIR (default: data/). `.env` is loaded from the repo root.
EOF
}

while (($#)); do
  case $1 in
    --dry-run) DRY_RUN=1; shift ;;
    --dir)
      (($# >= 2)) || db_die "--dir needs a value"
      DIR=$2
      shift 2
      ;;
    --keep)
      (($# >= 2)) || db_die "--keep needs a value"
      KEEP=$2
      shift 2
      ;;
    -h|--help) usage; exit 0 ;;
    *) usage >&2; db_die "unknown argument: $1" ;;
  esac
done

db_load_env "${KEDU_ENV_FILE:-$ROOT/.env}"

DIR=${DIR:-${KEDU_DATA_BACKUP_DIR:-/home/ubuntu/src/8kEdu/backups/data}}
KEEP=${KEEP:-${KEDU_DATA_BACKUP_KEEP:-14}}
DATA=${KEDU_DATA_DIR:-$ROOT/data}

[[ -d $DATA ]] || db_die "data directory not found: $DATA"
[[ $KEEP =~ ^[1-9][0-9]*$ ]] || db_die "retention must be a positive integer, got $KEEP"
db_require_cmd tar "tar not found"
db_require_cmd gzip "gzip not found"
db_check_dir "$DIR" || exit 1

TMP=''
LIST=$(mktemp "${TMPDIR:-/tmp}/kedu-data-list.XXXXXX")
cleanup() {
  rm -f -- "$LIST"
  if [[ -n ${TMP:-} ]]; then rm -f -- "$TMP"; fi
}
trap cleanup EXIT

(
  cd "$DATA"
  find . -mindepth 2 -maxdepth 2 -type f -name 'user_concepts*.json*' -print
  find . -mindepth 1 -maxdepth 1 -type f -name 'flags.json*' -print
  if [[ -f xposts.jsonl ]]; then printf '%s\n' ./xposts.jsonl; fi
  if [[ -e catalog-raw ]]; then printf '%s\n' ./catalog-raw; fi
) | sed 's#^\./##' | LC_ALL=C sort -u > "$LIST"

COUNT=$(wc -l < "$LIST" | tr -d ' ')

if [[ $DRY_RUN == 1 ]]; then
  printf 'dry run ok\n  target: %s\n  retention: %s newest archives\n  source: %s\n  paths: %s\n' \
    "$DIR" "$KEEP" "$DATA" "$COUNT"
  sed 's/^/  /' "$LIST"
  exit 0
fi

mkdir -p -- "$DIR"
db_check_dir "$DIR" || exit 1

TS=$(date -u +%Y%m%dT%H%M%SZ)
FINAL="$DIR/data-$TS.tar.gz"
[[ ! -e $FINAL ]] || db_die "refusing to overwrite existing archive: $FINAL"
TMP="$DIR/.data-$TS.tar.gz.partial.$$"

printf 'backing up runtime data to %s (%s paths)\n' "$FINAL" "$COUNT"
if ! tar -C "$DATA" -czf "$TMP" -T "$LIST"; then
  db_die "tar failed (see errors above)"
fi
[[ -s $TMP ]] || db_die "archive is empty"
gzip -t "$TMP" || db_die "archive is not valid gzip"
if ! tar -tzf "$TMP" >/dev/null 2>&1; then
  db_die "archive is not a readable tar"
fi
mv -- "$TMP" "$FINAL"
TMP=''
printf 'backup ok: %s (%s bytes)\n' "$FINAL" "$(wc -c < "$FINAL" | tr -d ' ')"
prune_glob "$DIR" "$KEEP" 'data-*.tar.gz'
