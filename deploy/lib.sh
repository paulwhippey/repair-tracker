#!/usr/bin/env bash
# Shared by backup.sh and restore.sh. It is sourced, not run on its own.
# shellcheck disable=SC2034  # the settings below are used by the scripts that source this file
#
# Everything that needs root (making the backup folder) happens here. Everything that
# touches the data is done by repair_tracker/backup.py, run as the app's own user. That keeps
# SQLite from leaving root-owned files in the data folder, which would lock the app out.

CONFIG="${REPAIR_TRACKER_BACKUP_CONF:-/etc/repair-tracker/backup.conf}"

# Defaults. backup.conf can change any of them.
BACKUP_DIR=/var/backups
BACKUP_COPY_DIR=
BACKUP_COPY_ANY_FOLDER=0
DATA_DIR=/var/lib/repair-tracker
APP_DIR=/opt/repair-tracker/app
SERVICE_USER=repairtracker
KEEP_GENERATIONS=10
MIN_INTERVAL_HOURS=6


say() {
  printf 'repair-tracker: %s\n' "$*"
}

load_config() {
  if [ -f "$CONFIG" ]; then
    # shellcheck source=/dev/null
    . "$CONFIG"
  fi
}

# Run the Python backup tool as the app's user.
tool() {
  runuser -u "$SERVICE_USER" -- env PYTHONPATH="$APP_DIR" PYTHONDONTWRITEBYTECODE=1 \
    python3 -m repair_tracker.backup "$@"
}

# Record that something went wrong, so the app shows a warning, and stop.
fail() {
  say "$1"
  tool status --data "$DATA_DIR" --fail "$1" || true
  exit 1
}

# Make sure the backup folder exists and belongs to the app's user. The user's number can
# differ on a rebuilt host, which would leave existing backups unreadable to the program that
# must read them. $1 is the folder that holds the repair-tracker backup folder.
prepare_backup_dir() {
  install -d -m 0755 "$1"
  install -d -m 0750 "$1/repair-tracker"
  if ! chown -R "$SERVICE_USER:$SERVICE_USER" "$1/repair-tracker"; then
    say "Warning: could not change the owner of the backup files."
  fi
}
