#!/usr/bin/env bash
# Run one of the app's own commands as the app's user.
#
#   sudo repair-tracker-admin create-user alice
#   sudo repair-tracker-admin check-stock
#   sudo repair-tracker-admin reindex-search
#   sudo repair-tracker-admin delete-item R-0007 --user alice
#   sudo repair-tracker-admin host-status
set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
  exec sudo "$0" "$@"
fi

SERVICE_USER=repairtracker
APP_DIR=/opt/repair-tracker/app
DATA_DIR=/var/lib/repair-tracker

exec runuser -u "$SERVICE_USER" -- env \
  PYTHONPATH="$APP_DIR" PYTHONDONTWRITEBYTECODE=1 REPAIR_TRACKER_INSTANCE="$DATA_DIR" \
  python3 -m flask --app repair_tracker "$@"
