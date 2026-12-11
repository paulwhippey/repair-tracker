#!/usr/bin/env bash
# Shared by backup.sh and restore.sh. It is sourced, not run on its own.
# shellcheck disable=SC2034  # the settings below are used by the scripts that source this file
#
# Everything that needs root (unlocking and mounting the stick) happens here. Everything that
# touches the data is done by repair_tracker/backup.py, run as the app's own user. That keeps
# SQLite from leaving root-owned files in the data folder, which would lock the app out.

CONFIG="${REPAIR_TRACKER_BACKUP_CONF:-/etc/repair-tracker/backup.conf}"

# Defaults. backup.conf can change any of them.
BACKUP_DEVICE=/dev/disk/by-label/rt-backup
BACKUP_KEYFILE=/etc/repair-tracker/backup.key
BACKUP_MAPPER=repair-tracker-backup
BACKUP_MOUNT=/mnt/repair-tracker-backup
DATA_DIR=/var/lib/repair-tracker
APP_DIR=/opt/repair-tracker/app
SERVICE_USER=repairtracker
KEEP_GENERATIONS=10
MIN_INTERVAL_HOURS=6

STICK_OPENED=0
STICK_MOUNTED=0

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

# Unlock and mount the stick. Returns 10 if it is not plugged in, 11 if it will not unlock,
# 12 if it will not mount, and 0 if it is ready.
open_stick() {
  if [ ! -e "$BACKUP_DEVICE" ]; then
    return 10
  fi
  if ! cryptsetup open --type luks --key-file "$BACKUP_KEYFILE" "$BACKUP_DEVICE" "$BACKUP_MAPPER"; then
    return 11
  fi
  STICK_OPENED=1
  mkdir -p "$BACKUP_MOUNT"
  # noexec, nosuid and nodev mean nothing on the stick can be run or act as a device.
  if ! mount -o noexec,nosuid,nodev "/dev/mapper/$BACKUP_MAPPER" "$BACKUP_MOUNT"; then
    return 12
  fi
  STICK_MOUNTED=1
  return 0
}

# Unmount and lock the stick, but only if this script was the one that unlocked it. It is
# called from a trap, so it runs even when something has gone wrong.
close_stick() {
  if [ "$STICK_MOUNTED" -eq 1 ]; then
    if umount "$BACKUP_MOUNT"; then
      STICK_MOUNTED=0
    else
      say "Warning: could not unmount $BACKUP_MOUNT."
    fi
  fi
  if [ "$STICK_OPENED" -eq 1 ] && [ "$STICK_MOUNTED" -eq 0 ]; then
    if cryptsetup close "$BACKUP_MAPPER"; then
      STICK_OPENED=0
    else
      say "Warning: could not lock the stick again."
    fi
  fi
}

# Make the backup files on the stick belong to the app's user. The user's number can differ
# on a rebuilt host, which would leave the files unreadable to the program that must read them.
# $1 is where the stick is mounted.
hand_stick_to_app_user() {
  if [ -d "$1/repair-tracker" ]; then
    if ! chown -R "$SERVICE_USER:$SERVICE_USER" "$1/repair-tracker"; then
      say "Warning: could not change the owner of the files on the stick."
    fi
  fi
}

# Explain why the stick could not be opened, then stop. $1 is the code open_stick returned.
stick_problem() {
  case "$1" in
    10) fail "The backup stick was not found. Plug it in, then run: sudo repair-tracker-backup" ;;
    11) fail "The backup stick could not be unlocked. Check the key file $BACKUP_KEYFILE." ;;
    *) fail "The backup stick could not be mounted." ;;
  esac
}
