#!/usr/bin/env bash
# Restore Repair Tracker from the backup folder (BACKUP_DIR in backup.conf).
#
#   sudo repair-tracker-restore [--generation NAME|latest] [--yes]
#
# Options:
#   --generation NAME   which backup to restore (default: latest). List them with --list.
#   --list              show the backups and stop
#   --source-dir DIR    use the backups in DIR, such as a copy on another disk
#   --data-dir DIR      restore into DIR instead of the live data, for a trial run. The app
#                       is left running.
#   --yes               do not ask for confirmation
#
# The backup is checked completely before anything is changed. The database it replaces is
# moved aside, not deleted.
set -euo pipefail

here="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
# shellcheck source=lib.sh
. "$here/lib.sh"
load_config

GENERATION=latest
ASSUME_YES=0
LIST_ONLY=0
SOURCE_DIR=""
TARGET_DATA="$DATA_DIR"
STOP_SERVICE=1

while [ $# -gt 0 ]; do
  case "$1" in
    --generation) GENERATION="${2:?--generation needs a value}"; shift 2 ;;
    --list) LIST_ONLY=1; shift ;;
    --source-dir) SOURCE_DIR="${2:?--source-dir needs a folder}"; shift 2 ;;
    --data-dir) TARGET_DATA="${2:?--data-dir needs a folder}"; STOP_SERVICE=0; shift 2 ;;
    --yes) ASSUME_YES=1; shift ;;
    -h | --help) sed -n '2,16p' "$0"; exit 0 ;;
    *) say "Unknown option: $1"; exit 2 ;;
  esac
done

SERVICE_WAS_ACTIVE=0
restart_service() {
  if [ "$SERVICE_WAS_ACTIVE" -eq 1 ]; then
    say "Starting the app again."
    systemctl start repair-tracker.service || say "Warning: the app did not start. Check: systemctl status repair-tracker"
    SERVICE_WAS_ACTIVE=0
  fi
}
cleanup() {
  restart_service
}
trap cleanup EXIT

SOURCE="${SOURCE_DIR:-$BACKUP_DIR}"
if [ ! -d "$SOURCE/repair-tracker" ]; then
  say "No backups were found in $SOURCE."
  exit 1
fi
# Backups copied from another host may belong to a different user number.
if ! chown -R "$SERVICE_USER:$SERVICE_USER" "$SOURCE/repair-tracker"; then
  say "Warning: could not change the owner of the backup files."
fi
if [ "$LIST_ONLY" -eq 1 ]; then
  tool list --dest "$SOURCE"
  exit 0
fi

say "Checking backup '$GENERATION' before changing anything..."
tool verify --dest "$SOURCE" --generation "$GENERATION"

if [ "$ASSUME_YES" -ne 1 ]; then
  if [ ! -t 0 ]; then
    say "This needs a person to confirm. Run it from a terminal, or add --yes."
    exit 1
  fi
  say "This will restore backup '$GENERATION' into $TARGET_DATA."
  if [ "$STOP_SERVICE" -eq 1 ]; then
    say "The app will be stopped while this happens. The database it replaces is kept aside."
  fi
  read -r -p "Type yes to continue: " answer
  if [ "$answer" != "yes" ]; then
    say "Cancelled. Nothing was changed."
    exit 1
  fi
fi

if [ "$STOP_SERVICE" -eq 1 ] && systemctl is-active --quiet repair-tracker.service; then
  say "Stopping the app."
  SERVICE_WAS_ACTIVE=1
  systemctl stop repair-tracker.service
fi

if [ "$TARGET_DATA" != "$DATA_DIR" ]; then
  install -d -m 0750 "$TARGET_DATA"
  chown "$SERVICE_USER:$SERVICE_USER" "$TARGET_DATA"
fi

tool restore --data "$TARGET_DATA" --src "$SOURCE" --generation "$GENERATION"
say "Restore finished. Sign in and check your items, then run: sudo repair-tracker-backup --force"
