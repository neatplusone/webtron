#!/usr/bin/env bash
# Produce a single, consistent SQLite file from the live WAL-mode database so it
# can be safely shipped to the new container. Run this on the machine that holds
# the current data/ directory, with the Webtron app STOPPED.
#
#   ./scripts/make-db-snapshot.sh [SRC_DB] [OUT_FILE]
#
# Defaults: SRC_DB=../data/tracker.db  OUT_FILE=./tracker-migrate.db
# Then set  webtron_db_snapshot: "<abs path to OUT_FILE>"  in group_vars/all/main.yml
# and run:  ansible-playbook site.yml --tags seed-data --ask-vault-pass
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
SRC_DB="${1:-$HERE/../../data/tracker.db}"
OUT="${2:-$HERE/../tracker-migrate.db}"

if [ ! -f "$SRC_DB" ]; then
  echo "Source DB not found: $SRC_DB" >&2
  exit 1
fi

# Refuse to run if the source DB is currently open (app still running).
if command -v fuser >/dev/null 2>&1 && fuser "$SRC_DB" >/dev/null 2>&1; then
  echo "ERROR: $SRC_DB is open by another process. Stop the Webtron app first." >&2
  exit 1
fi

echo "Creating consistent snapshot -> $OUT"
rm -f "$OUT" "$OUT-wal" "$OUT-shm"
# VACUUM INTO folds the WAL in and produces a clean, compacted single file.
sqlite3 "$SRC_DB" "VACUUM INTO '$OUT'"

echo "Verifying integrity..."
sqlite3 "$OUT" "PRAGMA integrity_check;"

echo "Row counts (source vs snapshot):"
for t in items snapshots; do
  s=$(sqlite3 "$SRC_DB" "SELECT count(*) FROM $t;" 2>/dev/null || echo "n/a")
  d=$(sqlite3 "$OUT"    "SELECT count(*) FROM $t;" 2>/dev/null || echo "n/a")
  printf "  %-12s source=%s snapshot=%s\n" "$t" "$s" "$d"
done

echo "Done. Set webtron_db_snapshot to: $(cd "$(dirname "$OUT")" && pwd)/$(basename "$OUT")"
