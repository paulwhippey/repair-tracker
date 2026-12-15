#!/usr/bin/env bash
# Back up Repair Tracker to a folder on this host's disk (BACKUP_DIR in backup.conf). systemd runs this a few minutes after
# every start. To run it by hand: sudo repair-tracker-backup [--force]
set -euo pipefail

here="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
# shellcheck source=lib.sh
. "$here/lib.sh"
load_config

# Only one backup at a time.
LOCKFILE="${LOCKFILE:-/run/repair-tracker-backup.lock}"
exec 9>"$LOCKFILE"
if ! flock -n 9; then
  say "A backup is already running."
  exit 0
fi

prepare_backup_dir "$BACKUP_DIR"
rc=0
tool run --data "$DATA_DIR" --dest "$BACKUP_DIR" \
  --keep "$KEEP_GENERATIONS" --min-interval-hours "$MIN_INTERVAL_HOURS" "$@" || rc=$?

if [ "$rc" -eq 3 ]; then
  # The tool stopped on a problem it understands, and has already recorded why, so the app
  # will show it.
  say "The backup failed. The reason is shown as a warning in the app."
  exit 1
elif [ "$rc" -ne 0 ]; then
  fail "The backup program stopped unexpectedly (code $rc). See: journalctl -u repair-tracker-backup"
fi
say "Backup finished."
