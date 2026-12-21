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
# An optional second copy, in its own folder with its own generations, for example on a USB
# disk. The first backup is already safe, so a problem here does not undo it. It is recorded
# the same way, so the app shows a warning.
if [ -n "$BACKUP_COPY_DIR" ]; then
  copy_problem=""
  if [ "$BACKUP_COPY_DIR" = "$BACKUP_DIR" ]; then
    copy_problem="BACKUP_COPY_DIR is the same folder as BACKUP_DIR, so it is not a second copy."
  elif [ ! -d "$BACKUP_COPY_DIR" ]; then
    # It is never created, because if a disk is not plugged in its folder would be made on this
    # host's own disk, and the "copy" would sit beside the original.
    copy_problem="$BACKUP_COPY_DIR was not found. Is the disk plugged in?"
  elif [ "$BACKUP_COPY_ANY_FOLDER" != 1 ] && ! mountpoint -q "$BACKUP_COPY_DIR"; then
    copy_problem="$BACKUP_COPY_DIR is not a mounted disk, so it would be on this host's own disk. Plug the disk in, or set BACKUP_COPY_ANY_FOLDER=1."
  elif ! prepare_backup_dir "$BACKUP_COPY_DIR" 2>/dev/null; then
    copy_problem="Could not make the backup folder in $BACKUP_COPY_DIR."
  else
    copy_rc=0
    copy_out="$(tool run --data "$DATA_DIR" --dest "$BACKUP_COPY_DIR" \
      --keep "$KEEP_GENERATIONS" --min-interval-hours "$MIN_INTERVAL_HOURS" --no-status "$@" 2>&1)" || copy_rc=$?
    if [ "$copy_rc" -ne 0 ]; then
      copy_problem="$(printf '%s' "$copy_out" | tail -n 1)"
      copy_problem="${copy_problem:-The backup program stopped (code $copy_rc).}"
    fi
  fi
  if [ -n "$copy_problem" ]; then
    fail "The backup was made, but the second copy was not: $copy_problem"
  fi
  say "Second copy finished."
fi
say "Backup finished."
