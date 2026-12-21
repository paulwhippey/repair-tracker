#!/usr/bin/env bash
# Install or upgrade Repair Tracker on an Ubuntu 24.04 host.
#
#   sudo ./deploy/install.sh --dry-run          show what it would do, and change nothing
#   sudo ./deploy/install.sh                    install, asking before each larger step
#
# Options:
#   --port N           the port the app listens on (default 8080)
#   --https NAME       serve the app over HTTPS at this name, for example ronalson.local.
#                      Installs Caddy, which makes its own certificate authority and signs for
#                      NAME. The app then listens on this host only, and the firewall opens
#                      ports 80 and 443 to --lan instead of the app's port.
#   --lan CIDR         who may reach the app through the firewall, for example 192.168.1.0/24
#   --ssh-from ADDR    who may SSH in through the firewall, for example 192.168.1.10
#   --no-firewall      leave the firewall alone
#   --no-ssh-hardening leave the SSH settings alone
#   --yes              do not ask questions
#   --dry-run          print the commands instead of running them
#
# It is safe to run again. An upgrade keeps your settings and data, and takes a copy of the
# database first. The firewall and SSH steps need --lan and --ssh-from, so that it can never
# lock you out by guessing.
set -euo pipefail

PREFIX=/opt/repair-tracker
APP_DIR="$PREFIX/app"
BIN_DIR="$PREFIX/bin"
CONF_DIR=/etc/repair-tracker
DATA_DIR=/var/lib/repair-tracker
SERVICE_USER=repairtracker
UNIT_DIR=/etc/systemd/system
SRC="$(cd "$(dirname "$0")/.." && pwd)"

DRY_RUN=0
ASSUME_YES=0
LAN=""
SSH_FROM=""
HTTPS_HOST=""
PORT=8080
DO_FIREWALL=1
DO_SSH=1

say() {
  printf '%s\n' "$*"
}

die() {
  printf 'Error: %s\n' "$*" >&2
  exit 1
}

# Run a command, or only print it when this is a dry run.
run() {
  if [ "$DRY_RUN" -eq 1 ]; then
    printf '+ %s\n' "$*"
  else
    "$@"
  fi
}

# Write standard input to a file with the given mode, or say that it would be.
write_file() {
  local path="$1" mode="$2"
  if [ "$DRY_RUN" -eq 1 ]; then
    printf '+ write %s (mode %s)\n' "$path" "$mode"
    cat >/dev/null
  else
    install -m "$mode" /dev/stdin "$path"
  fi
}

# Run a command that is allowed to fail, such as removing a firewall rule that may not exist.
try_run() {
  if [ "$DRY_RUN" -eq 1 ]; then
    printf '+ %s\n' "$*"
  else
    "$@" || true
  fi
}
# Set KEY=VALUE in a settings file, changing the line if there is one and adding it if not.
# Nothing else in the file is touched, and the file keeps its owner and mode. The value must
# not contain a backslash or a newline.
set_env() {
  local file="$1" key="$2" value="$3" tmp
  if [ "$DRY_RUN" -eq 1 ]; then
    printf '+ set %s=%s in %s\n' "$key" "$value" "$file"
  elif grep -q "^${key}=" "$file"; then
    tmp="$(mktemp)"
    awk -v key="$key" -v value="$value" \
      'index($0, key "=") == 1 { print key "=" value; next } { print }' "$file" >"$tmp"
    cat "$tmp" >"$file"
    rm -f "$tmp"
  else
    printf '%s=%s\n' "$key" "$value" >>"$file"
  fi
}
# Ask a yes or no question. With --yes the answer is yes. With no terminal it is no.
confirm() {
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

valid_network() {
  python3 -c 'import ipaddress, sys; ipaddress.ip_network(sys.argv[1], strict=False)' "$1" 2>/dev/null
}

ip_in_network() {
  python3 -c '
import ipaddress, sys
address = ipaddress.ip_address(sys.argv[1])
if address.version == 6 and address.ipv4_mapped:
    address = address.ipv4_mapped
sys.exit(0 if address in ipaddress.ip_network(sys.argv[2], strict=False) else 1)
' "$1" "$2" 2>/dev/null
}

# The addresses that people are connected to this host from over SSH right now.
ssh_clients() {
  if [ -n "${SSH_CONNECTION:-}" ]; then
    printf '%s\n' "${SSH_CONNECTION%% *}"
  fi
  if command -v ss >/dev/null 2>&1; then
    ss -Htn state established '( sport = :22 )' 2>/dev/null |
      awk '{print $4}' | sed -e 's/:[0-9]*$//' -e 's/^\[//' -e 's/\]$//' || true
  fi
}

# --- reading the command line ---

while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run) DRY_RUN=1; shift ;;
    --yes) ASSUME_YES=1; shift ;;
    --port) PORT="${2:?--port needs a number}"; shift 2 ;;
    --https) HTTPS_HOST="${2:?--https needs a name, such as ronalson.local}"; shift 2 ;;
    --lan) LAN="${2:?--lan needs a network}"; shift 2 ;;
    --ssh-from) SSH_FROM="${2:?--ssh-from needs an address}"; shift 2 ;;
    --no-firewall) DO_FIREWALL=0; shift ;;
    --no-ssh-hardening) DO_SSH=0; shift ;;
    -h | --help) sed -n '2,27p' "$0"; exit 0 ;;
    *) die "Unknown option: $1 (try --help)" ;;
  esac
done

if ! [[ "$PORT" =~ ^[0-9]{1,5}$ ]] || [ "$PORT" -lt 1024 ] || [ "$PORT" -gt 65535 ]; then
  die "The port must be a number from 1024 to 65535."
fi
# A host name: letters, digits and hyphens in dot separated parts, such as ronalson.local.
if [ -n "$HTTPS_HOST" ] && {
  ! [[ "$HTTPS_HOST" =~ ^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*$ ]] ||
    [ "${#HTTPS_HOST}" -gt 253 ]
}; then
  die "--https needs a plain lower case host name such as ronalson.local, not '$HTTPS_HOST'."
fi
if [ "$DRY_RUN" -eq 0 ] && [ "$(id -u)" -ne 0 ]; then
  die "Run this as root: sudo ./deploy/install.sh"
fi
if [ ! -f "$SRC/repair_tracker/__init__.py" ] || [ ! -f "$SRC/wsgi.py" ]; then
  die "This does not look like the Repair Tracker folder: $SRC"
fi

# --- the steps ---

step_check_system() {
  say "== Checking the system"
  if [ -r /etc/os-release ]; then
    # shellcheck source=/dev/null
    . /etc/os-release
    if [ "${ID:-}" != "ubuntu" ] || [ "${VERSION_ID:-}" != "24.04" ]; then
      say "This is ${PRETTY_NAME:-an unknown system}. It was written for Ubuntu 24.04."
      confirm "Carry on anyway?" || die "Stopped."
    fi
  fi
  if [ "$DRY_RUN" -eq 1 ]; then
    say "(dry run: nothing below is being changed)"
  fi
}

step_packages() {
  say "== Installing packages from Ubuntu (these get security updates automatically)"
  run apt-get update
  # python3-pkg-resources is listed because gunicorn 20.1 imports it, and a bare Python no
  # longer includes it.
  run apt-get install -y python3 python3-flask python3-pil gunicorn \
    python3-pkg-resources util-linux ufw unattended-upgrades bluez smartmontools
  if [ -n "$HTTPS_HOST" ]; then
    # Caddy is in Ubuntu's own repository, so it gets security updates like the rest.
    run apt-get install -y caddy
  fi
}

step_user_and_folders() {
  say "== Creating the app's user and folders"
  if id "$SERVICE_USER" >/dev/null 2>&1; then
    say "The user $SERVICE_USER already exists."
  else
    run useradd --system --user-group --no-create-home --home-dir "$DATA_DIR" \
      --shell /usr/sbin/nologin "$SERVICE_USER"
  fi
  run install -d -o "$SERVICE_USER" -g "$SERVICE_USER" -m 0750 "$DATA_DIR"
  run install -d -o root -g "$SERVICE_USER" -m 0750 "$CONF_DIR"
}

step_app() {
  say "== Installing the app"
  run install -d -m 0755 "$PREFIX" "$BIN_DIR" "$APP_DIR.new"
  run cp -r "$SRC/repair_tracker" "$SRC/wsgi.py" "$APP_DIR.new/"
  run find "$APP_DIR.new" -name __pycache__ -prune -exec rm -rf {} +
  run chown -R root:root "$APP_DIR.new"
  run chmod -R go-w,a+rX "$APP_DIR.new"
  if [ -f "$DATA_DIR/repair_tracker.db" ]; then
    say "Taking a safety copy of the database before upgrading."
    # Run from the copy just made, which the app's user can read. The folder the install was
    # started from may be in someone's home folder, which that user cannot enter.
    run runuser -u "$SERVICE_USER" -- env PYTHONPATH="$APP_DIR.new" PYTHONDONTWRITEBYTECODE=1 \
      python3 -m repair_tracker.backup snapshot --data "$DATA_DIR"
  fi
  if [ -d "$APP_DIR" ]; then
    run mv "$APP_DIR" "$APP_DIR.old"
  fi
  run mv "$APP_DIR.new" "$APP_DIR"
  run rm -rf "$APP_DIR.old"
  # Compiled once now, because the app cannot write them itself when it runs.
  run python3 -m compileall -q "$APP_DIR"

  for script in lib.sh backup.sh restore.sh admin.sh smart-check.py uninstall.sh; do
    run install -m 0755 "$SRC/deploy/$script" "$BIN_DIR/$script"
  done
  run ln -sf "$BIN_DIR/backup.sh" /usr/local/bin/repair-tracker-backup
  run ln -sf "$BIN_DIR/restore.sh" /usr/local/bin/repair-tracker-restore
  run ln -sf "$BIN_DIR/admin.sh" /usr/local/bin/repair-tracker-admin
  run ln -sf "$BIN_DIR/uninstall.sh" /usr/local/bin/repair-tracker-uninstall
}

step_config() {
  say "== Writing settings (existing ones are never overwritten)"
  local env_file="$CONF_DIR/repair-tracker.env"
  if [ -f "$env_file" ]; then
    say "Keeping the existing $env_file"
  else
    write_file "$env_file" 0640 <<EOF
# Settings for Repair Tracker. systemd reads this when the service starts.
# After changing it: sudo systemctl restart repair-tracker
REPAIR_TRACKER_INSTANCE=$DATA_DIR
REPAIR_TRACKER_BIND=0.0.0.0:$PORT
REPAIR_TRACKER_HTTPS=0
EOF
    run chown "root:$SERVICE_USER" "$env_file"
  fi
  if [ -n "$HTTPS_HOST" ]; then
    # With Caddy in front, only Caddy may reach the app, so it listens on this host's own
    # address, and it is told its visitors are using HTTPS. This also changes a file that
    # was written before HTTPS was turned on.
    set_env "$env_file" REPAIR_TRACKER_BIND "127.0.0.1:$PORT"
    set_env "$env_file" REPAIR_TRACKER_HTTPS 1
  fi
  if [ -f "$CONF_DIR/backup.conf" ]; then
    say "Keeping the existing $CONF_DIR/backup.conf"
  else
    run install -m 0600 -o root -g root "$SRC/deploy/backup.conf.example" "$CONF_DIR/backup.conf"
  fi
}

step_services() {
  say "== Starting the app"
  for unit in repair-tracker.service repair-tracker-backup.service repair-tracker-backup.timer \
    repair-tracker-smart.service repair-tracker-smart.timer; do
    run install -m 0644 "$SRC/deploy/$unit" "$UNIT_DIR/$unit"
  done
  run systemctl daemon-reload
  run systemctl enable repair-tracker.service
  run systemctl restart repair-tracker.service

  if [ ! -e "$DATA_DIR/backup-status.json" ]; then
    # Until the first backup, the app shows a warning, so a missing backup is never silent.
    run runuser -u "$SERVICE_USER" -- env PYTHONPATH="$APP_DIR" PYTHONDONTWRITEBYTECODE=1 \
      python3 -m repair_tracker.backup status --data "$DATA_DIR" --fail "No backup has been made yet."
  fi
  if confirm "Back up automatically a few minutes after every start?"; then
    run systemctl enable --now repair-tracker-backup.timer
  fi
  if confirm "Check the disks' health a few minutes after every start, and daily?"; then
    run systemctl enable --now repair-tracker-smart.timer
  fi

  if [ "$DRY_RUN" -eq 1 ]; then
    say "+ wait for the app to answer on port $PORT"
    return
  fi
  local tries=0
  until python3 -c '
import sys, urllib.request
urllib.request.urlopen("http://127.0.0.1:%s/login" % sys.argv[1], timeout=2)
' "$PORT" 2>/dev/null; do
    tries=$((tries + 1))
    if [ "$tries" -ge 20 ]; then
      die "The app did not start. See: journalctl -u repair-tracker -n 50"
    fi
    sleep 1
  done
  say "The app is answering on port $PORT."
}
step_https() {
  [ -n "$HTTPS_HOST" ] || return 0
  say "== HTTPS with Caddy, at $HTTPS_HOST"
  local caddyfile=/etc/caddy/Caddyfile root=/var/lib/caddy/.local/share/caddy/pki/authorities/local/root.crt
  if [ -f "$caddyfile" ] && ! grep -q '^# Managed by Repair Tracker' "$caddyfile"; then
    run cp -p "$caddyfile" "$caddyfile.pre-repair-tracker"
    say "The Caddyfile that was there is kept as $caddyfile.pre-repair-tracker"
  fi
  if [ "$DRY_RUN" -eq 1 ]; then
    printf '+ write %s (mode 0644)\n' "$caddyfile"
  else
    sed -e "s/__HOSTNAME__/$HTTPS_HOST/g" -e "s/__PORT__/$PORT/g" \
      "$SRC/deploy/Caddyfile.template" | install -m 0644 /dev/stdin "$caddyfile"
  fi
  if [ "$DRY_RUN" -eq 0 ] && ! caddy validate --config "$caddyfile" --adapter caddyfile >/dev/null 2>&1; then
    if [ -f "$caddyfile.pre-repair-tracker" ]; then cp -p "$caddyfile.pre-repair-tracker" "$caddyfile"; fi
    die "Caddy did not accept its settings, so nothing was changed. Run: caddy validate --config $caddyfile"
  fi
  run systemctl enable caddy
  run systemctl restart caddy
  if [ "$DRY_RUN" -eq 1 ]; then
    say "+ wait for Caddy to make its certificate authority"
    run install -d -o "$SERVICE_USER" -g "$SERVICE_USER" -m 0750 "$DATA_DIR/https"
    run install -m 0640 -o root -g "$SERVICE_USER" "$root" "$DATA_DIR/https/root.crt"
    say "+ check that https://$HTTPS_HOST answers"
    return
  fi
  local tries=0
  until [ -s "$root" ]; do
    tries=$((tries + 1))
    if [ "$tries" -ge 30 ]; then
      say "Caddy has not made its certificate yet. See: journalctl -u caddy -n 50"
      return 0
    fi
    sleep 1
  done
  # A copy the app can read, so the Config page can offer it for download. It is a public
  # certificate, not a key. The key stays where only Caddy can read it.
  run install -d -o "$SERVICE_USER" -g "$SERVICE_USER" -m 0750 "$DATA_DIR/https"
  run install -m 0640 -o root -g "$SERVICE_USER" "$root" "$DATA_DIR/https/root.crt"
  tries=0
  until https_answers; do
    tries=$((tries + 1))
    if [ "$tries" -ge 20 ]; then
      say "Warning: https://$HTTPS_HOST did not answer from this host. See: journalctl -u caddy -n 50"
      return 0
    fi
    sleep 1
  done
  say "https://$HTTPS_HOST answers."
}
# Ask Caddy for the sign-in page, using the name the certificate is for. The certificate is not
# checked, because this host does not trust its own authority.
https_answers() {
  python3 -c '
import socket, ssl, sys
name = sys.argv[1]
context = ssl.create_default_context()
context.check_hostname = False
context.verify_mode = ssl.CERT_NONE
with socket.create_connection(("127.0.0.1", 443), timeout=3) as plain:
    with context.wrap_socket(plain, server_hostname=name) as tls:
        tls.sendall(("GET /login HTTP/1.1\r\nHost: %s\r\nConnection: close\r\n\r\n" % name).encode())
        sys.exit(0 if tls.recv(64).startswith(b"HTTP/1.1 200") else 1)
' "$HTTPS_HOST" 2>/dev/null
}

step_firewall() {
  say "== Firewall"
  if [ "$DO_FIREWALL" -eq 0 ]; then
    say "Skipped (--no-firewall)."
    return
  fi
  if [ -z "$LAN" ] || [ -z "$SSH_FROM" ]; then
    say "Not changed. To set it up, run again with --lan (who may reach the app, for example"
    say "192.168.1.0/24) and --ssh-from (who may SSH in, for example 192.168.1.10)."
    if [ -n "$HTTPS_HOST" ]; then
      say "If the firewall is already on, ports 80 and 443 stay closed until you do."
    fi
    return
  fi
  valid_network "$LAN" || die "--lan is not a valid address or network: $LAN"
  valid_network "$SSH_FROM" || die "--ssh-from is not a valid address or network: $SSH_FROM"

  # Never turn the firewall on if it would cut off the person doing this.
  local client
  while read -r client; do
    [ -n "$client" ] || continue
    if ! ip_in_network "$client" "$SSH_FROM"; then
      die "Someone is connected over SSH from $client, which --ssh-from $SSH_FROM does not include. The firewall would lock them out. Include that address and try again."
    fi
  done < <(ssh_clients)

  if ! confirm "Turn on the firewall? SSH only from $SSH_FROM, the app only from $LAN, everything else blocked."; then
    say "Firewall left alone."
    return
  fi
  # The SSH rule goes in before the firewall is switched on.
  run ufw default deny incoming
  run ufw default allow outgoing
  run ufw allow from "$SSH_FROM" to any port 22 proto tcp
  if [ -n "$HTTPS_HOST" ]; then
    # Caddy answers on 443, and on 80 only to send people to 443. The app's own port is no
    # longer used by anyone but Caddy, so a rule left from before HTTPS is taken away.
    run ufw allow from "$LAN" to any port 443 proto tcp
    run ufw allow from "$LAN" to any port 80 proto tcp
    try_run ufw delete allow from "$LAN" to any port "$PORT" proto tcp
  else
    run ufw allow from "$LAN" to any port "$PORT" proto tcp
  fi
  run ufw --force enable
}

step_ssh() {
  say "== SSH settings"
  if [ "$DO_SSH" -eq 0 ]; then
    say "Skipped (--no-ssh-hardening)."
    return
  fi
  local login_user="${SUDO_USER:-}"
  local keys="${AUTHORIZED_KEYS_FILE:-/home/$login_user/.ssh/authorized_keys}"
  if [ -z "$login_user" ] || [ ! -s "$keys" ]; then
    say "Skipped. There is no SSH key to fall back on in $keys, so turning off passwords"
    say "could lock you out. Set one up from your own computer with ssh-copy-id, then run again."
    return
  fi
  if ! confirm "Turn off SSH password logins and root login? Your SSH key will still work."; then
    say "SSH settings left alone."
    return
  fi
  local conf=/etc/ssh/sshd_config.d/10-repair-tracker.conf
  write_file "$conf" 0644 <<'EOF'
# Written by the Repair Tracker installer. Only keys can sign in, and not as root.
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitRootLogin no
EOF
  if [ "$DRY_RUN" -eq 0 ] && ! sshd -t; then
    rm -f "$conf"
    die "The SSH settings did not pass its own check, so they were removed. Nothing changed."
  fi
  run systemctl try-reload-or-restart ssh
}

step_updates() {
  say "== Automatic security updates"
  run dpkg-reconfigure -f noninteractive unattended-upgrades
  run systemctl enable --now unattended-upgrades
}

step_summary() {
  say ""
  say "== Done"
  if [ -n "$HTTPS_HOST" ]; then
    say "The app is at https://$HTTPS_HOST"
    say ""
    say "Each computer has to trust the certificate once, or its browser will warn. Sign in,"
    say "open Config, and use Download the certificate, or copy $DATA_DIR/https/root.crt."
    say "The steps for Firefox and for a Mac are in docs/install.md, part 'HTTPS'."
  else
    say "The app is at http://$(hostname).local:$PORT"
  fi
  say ""
  say "Next:"
  say "  1. Make the first user:        sudo repair-tracker-admin create-user YOURNAME"
  say "  2. Make the first backup:      sudo repair-tracker-backup --force"
  say "  3. Test a restore once:        sudo repair-tracker-restore --data-dir /tmp/restore-test"
  say "  4. Check the app's logs:       journalctl -u repair-tracker -n 50"
}

step_check_system
step_packages
step_user_and_folders
step_app
step_config
step_services
step_https
step_firewall
step_ssh
step_updates
step_summary
