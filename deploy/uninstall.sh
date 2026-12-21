#!/usr/bin/env bash
# Remove Repair Tracker from this host.
#
#   sudo repair-tracker-uninstall --dry-run     show what it would do, and change nothing
#   sudo repair-tracker-uninstall               remove the program, and keep the data and backups
#
# What it removes: the app and backup and disk health services and timers, the program in
# /opt/repair-tracker, the repair-tracker-* commands, and the settings in /etc/repair-tracker.
# If the installer set up HTTPS, the Caddy settings it wrote are put back as they were.
#
# What it keeps unless you ask: your data (the database, photos and documents) and your backups.
# What it never touches: the packages the installer added, such as Caddy and smartmontools, and
# the firewall and SSH settings, unless you ask for those below.
#
# Options:
#   --delete-data        also delete the data folder. This cannot be undone.
#   --delete-backups     also delete the backups, in the backup folder and in the second copy
#                        folder if there is one. This cannot be undone.
#   --lan CIDR           also remove the firewall rules the installer added for this network
#   --port N             the app's port, for the firewall rule (default 8080)
#   --restore-ssh        also remove the SSH settings that turned off passwords and root login.
#                        This makes the host less safe, so it is not done unless asked.
#   --yes                do not ask questions. With --delete-data or --delete-backups this is
#                        the confirmation.
#   --dry-run            print the commands instead of running them
#
# Deleting data or backups asks you to type a phrase, unless --yes is given. With no terminal
# and no --yes it is skipped.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=lib.sh
. "$HERE/lib.sh"
PREFIX="${REPAIR_TRACKER_PREFIX:-/opt/repair-tracker}"
CONF_DIR="${REPAIR_TRACKER_CONF_DIR:-/etc/repair-tracker}"
UNIT_DIR="${REPAIR_TRACKER_UNIT_DIR:-/etc/systemd/system}"
LOCAL_BIN="${REPAIR_TRACKER_LOCAL_BIN:-/usr/local/bin}"
CADDYFILE="${REPAIR_TRACKER_CADDYFILE:-/etc/caddy/Caddyfile}"
SSHD_CONF="${REPAIR_TRACKER_SSHD_CONF:-/etc/ssh/sshd_config.d/10-repair-tracker.conf}"
DRY_RUN=0
ASSUME_YES=0
DELETE_DATA=0
DELETE_BACKUPS=0
RESTORE_SSH=0
LAN=""
PORT=8080
UNITS="repair-tracker.service repair-tracker-backup.service repair-tracker-backup.timer repair-tracker-smart.service repair-tracker-smart.timer"
COMMANDS="repair-tracker-backup repair-tracker-restore repair-tracker-admin repair-tracker-uninstall"

# The functions here print with say, from lib.sh.
die() {
  printf 'Error: %s\n' "$*" >&2
  exit 1
}
run() {
  if [ "$DRY_RUN" -eq 1 ]; then
    printf '+ %s\n' "$*"
  else
    "$@"
  fi
}
# A command that may fail, such as stopping a unit that was never installed.
try_run() {
  if [ "$DRY_RUN" -eq 1 ]; then
    printf '+ %s\n' "$*"
  else
    "$@" >/dev/null 2>&1 || true
  fi
}
ask() {
  local answer
  if [ "$ASSUME_YES" -eq 1 ]; then
    return 0
  fi
  if [ ! -t 0 ]; then
    return 1
  fi
  read -r -p "$1 [y/N] " answer
  case "$answer" in
    y | Y | yes | YES) return 0 ;;
    *) return 1 ;;
  esac
}
# Ask for something that cannot be undone. The answer has to be a whole phrase, so that a
# habitual "y" does not delete anything. With --yes the flag that asked for it is enough.
ask_phrase() {
  local what="$1" phrase="$2" answer
  if [ "$ASSUME_YES" -eq 1 ] || [ "$DRY_RUN" -eq 1 ]; then
    return 0
  fi
  if [ ! -t 0 ]; then
    say "Not deleting $what: there is no terminal to confirm on, and no --yes."
    return 1
  fi
  say "This will delete $what for good."
  read -r -p "Type \"$phrase\" to go ahead: " answer
  [ "$answer" = "$phrase" ]
}
# Delete a folder, but only one that is plainly this program's: an absolute path with no "..",
# named repair-tracker. A wrong setting then cannot point this at something else.
remove_folder() {
  local path="${1%/}"
  case "$path" in
    /*) ;;
    *) say "Not removing $path: it is not an absolute path."; return 0 ;;
  esac
  case "/$path/" in
    */../*) say "Not removing $path: it has \"..\" in it."; return 0 ;;
  esac
  case "$(basename "$path")" in
    repair-tracker*) ;;
    *) say "Not removing $path: it is not a folder named repair-tracker."; return 0 ;;
  esac
  if [ ! -e "$path" ] && [ ! -L "$path" ]; then
    say "Not there: $path"
    return 0
  fi
  if [ -L "$path" ]; then
    run rm -f "$path"
  else
    run rm -rf "$path"
  fi
}

while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run) DRY_RUN=1; shift ;;
    --yes) ASSUME_YES=1; shift ;;
    --delete-data) DELETE_DATA=1; shift ;;
    --delete-backups) DELETE_BACKUPS=1; shift ;;
    --restore-ssh) RESTORE_SSH=1; shift ;;
    --lan) LAN="${2:?--lan needs a network}"; shift 2 ;;
    --port) PORT="${2:?--port needs a number}"; shift 2 ;;
    -h | --help) sed -n '2,29p' "$0"; exit 0 ;;
    *) die "Unknown option: $1 (try --help)" ;;
  esac
done
if ! [[ "$PORT" =~ ^[0-9]{1,5}$ ]] || [ "$PORT" -lt 1 ] || [ "$PORT" -gt 65535 ]; then
  die "The port must be a number from 1 to 65535."
fi
if [ "$DRY_RUN" -eq 0 ] && [ "$(id -u)" -ne 0 ]; then
  die "Run this as root: sudo repair-tracker-uninstall"
fi

# The settings say where the data and backups are, so they are read before they are removed.
load_config

step_units() {
  say "== Stopping and removing the services"
  local unit
  for unit in $UNITS; do
    try_run systemctl disable --now "$unit"
  done
  for unit in $UNITS; do
    if [ -e "$UNIT_DIR/$unit" ]; then
      run rm -f "$UNIT_DIR/$unit"
    fi
  done
  try_run systemctl daemon-reload
  try_run systemctl reset-failed
}
step_caddy() {
  [ -f "$CADDYFILE" ] || return 0
  if ! grep -q '^# Managed by Repair Tracker' "$CADDYFILE"; then
    return 0
  fi
  say "== HTTPS settings"
  if [ -f "$CADDYFILE.pre-repair-tracker" ]; then
    run mv -f "$CADDYFILE.pre-repair-tracker" "$CADDYFILE"
    say "The Caddyfile that was there before is back."
    try_run systemctl restart caddy
  else
    run rm -f "$CADDYFILE"
    say "Caddy has no settings of its own left, so it is stopped. The package stays installed."
    try_run systemctl disable --now caddy
  fi
}
step_firewall() {
  [ -n "$LAN" ] || return 0
  say "== Firewall rules for $LAN"
  if [ "$DRY_RUN" -eq 0 ] && ! command -v ufw >/dev/null 2>&1; then
    say "ufw is not installed, so there is nothing to remove."
    return
  fi
  local port
  for port in 80 443 "$PORT"; do
    try_run ufw delete allow from "$LAN" to any port "$port" proto tcp
  done
  say "The rule for SSH, and the firewall itself, are left as they are."
}
step_ssh() {
  [ "$RESTORE_SSH" -eq 1 ] || return 0
  say "== SSH settings"
  if [ ! -f "$SSHD_CONF" ]; then
    say "The installer's SSH settings are not there."
    return
  fi
  run rm -f "$SSHD_CONF"
  try_run systemctl try-reload-or-restart ssh
  say "Password logins and root login are allowed again if nothing else forbids them."
}
step_program() {
  say "== Removing the program and its commands"
  local name target
  for name in $COMMANDS; do
    # Only a link that points into this program is removed, never a file someone else made.
    if [ -L "$LOCAL_BIN/$name" ]; then
      target="$(readlink "$LOCAL_BIN/$name")"
      case "$target" in
        "$PREFIX"/*) run rm -f "$LOCAL_BIN/$name" ;;
        *) say "Left $LOCAL_BIN/$name: it does not point into $PREFIX." ;;
      esac
    fi
  done
  remove_folder "$PREFIX"
  remove_folder "$CONF_DIR"
}
step_data() {
  say "== Data and backups"
  if [ "$DELETE_DATA" -eq 1 ]; then
    if ask_phrase "the data in $DATA_DIR (the database, photos and documents)" "delete my data"; then
      remove_folder "$DATA_DIR"
      DATA_DELETED=1
    else
      say "The data in $DATA_DIR was kept."
    fi
  else
    say "Kept the data in $DATA_DIR."
  fi
  if [ "$DELETE_BACKUPS" -eq 1 ]; then
    if ask_phrase "the backups in $BACKUP_DIR/repair-tracker${BACKUP_COPY_DIR:+ and $BACKUP_COPY_DIR/repair-tracker}" "delete my backups"; then
      remove_folder "$BACKUP_DIR/repair-tracker"
      if [ -n "$BACKUP_COPY_DIR" ]; then
        remove_folder "$BACKUP_COPY_DIR/repair-tracker"
      fi
    else
      say "The backups were kept."
    fi
  else
    say "Kept the backups in $BACKUP_DIR/repair-tracker${BACKUP_COPY_DIR:+ and $BACKUP_COPY_DIR/repair-tracker}."
  fi
}
step_user() {
  # The user owns the data and the backups. Keeping it while they exist keeps their owner
  # meaningful, and a later install finds it again.
  if [ "$DATA_DELETED" -eq 1 ] && id "$SERVICE_USER" >/dev/null 2>&1; then
    say "== Removing the $SERVICE_USER user"
    try_run userdel "$SERVICE_USER"
  fi
}

DATA_DELETED=0
say "Repair Tracker will be removed from this host."
say "  Removed:  the services and timers, $PREFIX, the repair-tracker-* commands, $CONF_DIR"
say "  Kept:     the data in $DATA_DIR$([ "$DELETE_DATA" -eq 1 ] && printf ' (unless you confirm deleting it)')"
say "  Kept:     the backups$([ "$DELETE_BACKUPS" -eq 1 ] && printf ' (unless you confirm deleting them)')"
if [ "$DRY_RUN" -eq 0 ] && ! ask "Go ahead?"; then
  die "Stopped. Nothing was changed. (Without a terminal, use --yes.)"
fi
step_units
step_caddy
step_firewall
step_ssh
step_data
step_user
step_program
say ""
say "== Done"
say "The packages the installer added (python3-flask, gunicorn, caddy, smartmontools and"
say "others) are still installed. Remove them with apt if nothing else needs them."
# The script itself lives in the folder that was just removed, so it stops reading here.
exit 0
