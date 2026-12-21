"""Tests for the shell scripts and systemd files in deploy/.

The scripts need root and systemd, which a test machine does not have. So
the tests put fake versions of runuser, systemctl, chown and so on at the front of
the PATH. The fakes write each call to a log, which shows what the script did and in what
order. Everything the scripts hand to Python (the actual backup and restore) runs for real.
"""

import configparser
import os
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

from repair_tracker import backup, db, images, items, users

ROOT = Path(__file__).resolve().parent.parent
DEPLOY = ROOT / "deploy"
PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000d49444154789c6360f8cf000002020100a9c5a2c60000000049454e44ae426082"
)

pytestmark = pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")

FAKES = {
    # Each fake logs its own name and arguments. State files stand in for what the real
    # commands would change.
    "chown": """
echo "chown $*" >> "$FAKE_LOG"
exit 0
""",
    "flock": """
echo "flock $*" >> "$FAKE_LOG"
if [ "${FAKE_FLOCK_BUSY:-0}" = 1 ]; then exit 1; fi
exit 0
""",
    "mountpoint": """
echo "mountpoint $*" >> "$FAKE_LOG"
if [ "${FAKE_MOUNTPOINT:-1}" = 1 ]; then exit 0; else exit 1; fi
""",
    "runuser": """
# runuser -u USER -- command...   Run the command as the current user, as a test cannot switch.
echo "runuser $2 $*" >> "$FAKE_LOG"
# A backup into the folder named here fails, the way a full or failing disk would.
if [ -n "${FAKE_FAIL_DEST:-}" ] && printf '%s\n' "$*" | grep -q -- "--dest $FAKE_FAIL_DEST"; then
  echo "Error: The disk is full." >&2
  exit 3
fi
shift 3
exec "$@"
""",
    "systemctl": """
echo "systemctl $*" >> "$FAKE_LOG"
if [ "$1" = is-active ]; then
  if [ "${FAKE_SERVICE_ACTIVE:-1}" = 1 ]; then exit 0; else exit 3; fi
fi
exit 0
""",
    "ss": """
if [ -n "${FAKE_SS_PEERS:-}" ]; then printf '%s\\n' "$FAKE_SS_PEERS"; fi
exit 0
""",
}


@pytest.fixture
def host(tmp_path):
    """A pretend host: data folder, backup folder, fake commands and a config pointing at them."""
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    for name, body in FAKES.items():
        path = fake_bin / name
        path.write_text("#!/bin/sh\n" + body)
        path.chmod(path.stat().st_mode | stat.S_IEXEC)

    data = tmp_path / "data"
    data.mkdir()
    db.migrate(str(data / backup.DB_NAME))
    conn = db.connect(str(data / backup.DB_NAME))
    uid = users.create_user(conn, "alice", "correct horse battery")
    items.create_item(
        conn,
        uid,
        {"make": "Marantz", "model": "2270", "fault": "", "purchase_pence": 0, "fees_pence": 0,
         "acquired_on": "2026-12-01"},
    )  # fmt: skip
    conn.close()
    images.store(str(data / "uploads"), PNG, "png", folder="photos")

    backups = tmp_path / "backups"
    config = tmp_path / "backup.conf"
    config.write_text(
        f"BACKUP_DIR={backups}\n"
        f"DATA_DIR={data}\nAPP_DIR={ROOT}\nSERVICE_USER=nobody\nKEEP_GENERATIONS=10\n"
        f"MIN_INTERVAL_HOURS=6\n"
    )
    log = tmp_path / "calls.log"
    log.write_text("")

    python_dir = str(Path(sys.executable).parent)
    env = {
        "PATH": f"{fake_bin}:{python_dir}:{os.environ['PATH']}",
        "HOME": str(tmp_path),
        "REPAIR_TRACKER_BACKUP_CONF": str(config),
        "LOCKFILE": str(tmp_path / "lock"),
        "FAKE_LOG": str(log),
    }

    class Host:
        pass

    h = Host()
    h.tmp, h.data, h.backups, h.log, h.env, h.config = (
        tmp_path, data, backups, log, env, config,
    )  # fmt: skip

    def run(script, *args, extra_env=None, stdin=subprocess.DEVNULL):
        return subprocess.run(
            ["bash", str(DEPLOY / script), *args],
            env={**env, **(extra_env or {})},
            capture_output=True,
            text=True,
            stdin=stdin,
            timeout=120,
            # Not the repo folder, or Python would find the code without APP_DIR. systemd
            # starts these from /, and so does this.
            cwd=tmp_path,
        )

    h.run = run
    h.calls = lambda: [line for line in log.read_text().splitlines()]
    h.status = lambda: backup.json.loads((data / backup.STATUS_NAME).read_text())
    return h


def commands(calls):
    return [call.split()[0] for call in calls]


# --- backup.sh ------------------------------------------------------------------------


def test_a_backup_is_made_in_the_backup_folder(host):
    result = host.run("backup.sh")
    assert result.returncode == 0, result.stderr + result.stdout
    assert backup.list_generations(host.backups) != []
    assert backup.verify_generation(host.backups, backup.list_generations(host.backups)[-1]) == []
    assert host.status()["ok"] is True


def test_the_copying_is_done_as_the_app_user_not_as_root(host):
    host.run("backup.sh")
    assert any(
        c.startswith("runuser nobody") and "repair_tracker.backup run" in c for c in host.calls()
    )


def test_the_backup_folder_is_handed_to_the_app_user_before_copying(host):
    host.run("backup.sh")
    calls = host.calls()
    chown = next(i for i, c in enumerate(calls) if c.startswith("chown -R nobody:nobody"))
    copy = next(i for i, c in enumerate(calls) if "repair_tracker.backup run" in c)
    assert chown < copy


def test_the_backup_folder_is_not_readable_by_other_users(host):
    host.run("backup.sh")
    mode = (host.backups / backup.ROOT_NAME).stat().st_mode & 0o777
    assert mode == 0o750


def test_a_failed_backup_says_why(host):
    (host.data / backup.DB_NAME).unlink()
    result = host.run("backup.sh")
    assert result.returncode == 1
    assert "database was not found" in host.status()["message"]


def test_an_unexpected_crash_is_reported(host):
    host.config.write_text(
        host.config.read_text().replace(f"APP_DIR={ROOT}", "APP_DIR=/nonexistent")
    )
    result = host.run("backup.sh")
    assert result.returncode == 1
    assert "stopped unexpectedly" in result.stdout


def test_a_second_backup_soon_after_is_skipped_unless_forced(host):
    host.run("backup.sh")
    again = host.run("backup.sh")
    assert again.returncode == 0
    assert len(backup.list_generations(host.backups)) == 1
    assert "No new backup needed" in host.status()["message"]
    # A backup is named for the second it was made in, so wait for the next second. Without
    # this the test fails now and then, when both runs land in the same second.
    time.sleep(1.1)
    forced = host.run("backup.sh", "--force")
    assert forced.returncode == 0, forced.stderr
    assert len(backup.list_generations(host.backups)) == 2


def test_a_backup_already_running_is_left_alone(host):
    result = host.run("backup.sh", extra_env={"FAKE_FLOCK_BUSY": "1"})
    assert result.returncode == 0
    assert "already running" in result.stdout
    assert not host.backups.exists()


# --- restore.sh -----------------------------------------------------------------------


@pytest.fixture
def backed_up(host):
    assert host.run("backup.sh").returncode == 0
    host.log.write_text("")
    return host


def test_listing_shows_the_backups(backed_up):
    result = backed_up.run("restore.sh", "--list")
    assert result.returncode == 0
    assert result.stdout.strip() == backup.list_generations(backed_up.backups)[0]


def test_a_trial_restore_goes_to_a_scratch_folder_and_leaves_the_app_running(backed_up):
    scratch = backed_up.tmp / "scratch"
    result = backed_up.run("restore.sh", "--yes", "--data-dir", str(scratch))
    assert result.returncode == 0, result.stderr + result.stdout
    assert (scratch / backup.DB_NAME).exists()
    assert (scratch / "uploads" / "photos").is_dir()
    assert not any(c.startswith("systemctl stop") for c in backed_up.calls())


def test_a_real_restore_stops_the_app_then_starts_it_again(backed_up):
    conn = db.connect(str(backed_up.data / backup.DB_NAME))
    conn.execute("UPDATE items SET make = 'Changed after the backup'")
    conn.commit()
    conn.close()
    result = backed_up.run("restore.sh", "--yes")
    assert result.returncode == 0, result.stderr + result.stdout
    systemctl = [c for c in backed_up.calls() if c.startswith("systemctl") and "is-active" not in c]
    assert systemctl == [
        "systemctl stop repair-tracker.service",
        "systemctl start repair-tracker.service",
    ]
    conn = db.connect(str(backed_up.data / backup.DB_NAME))
    assert conn.execute("SELECT make FROM items").fetchone()[0] == "Marantz"
    conn.close()
    kept = list(backed_up.data.glob("before-restore-*"))
    assert len(kept) == 1  # the replaced database is kept, not deleted


def test_the_app_is_started_again_even_if_the_restore_fails(backed_up):
    generation = backup.list_generations(backed_up.backups)[0]
    damaged = backed_up.backups / backup.ROOT_NAME / "generations" / generation / backup.DB_NAME
    damaged.write_bytes(damaged.read_bytes() + b"x")
    before = backup.sha256_file(backed_up.data / backup.DB_NAME)
    result = backed_up.run("restore.sh", "--yes")
    assert result.returncode != 0
    assert "is damaged" in result.stderr or "checksum" in result.stderr
    assert backup.sha256_file(backed_up.data / backup.DB_NAME) == before  # untouched
    # A damaged backup is caught by the check, before the app is stopped.
    assert not any(c.startswith("systemctl stop") for c in backed_up.calls())


def test_restore_hands_the_backup_files_to_the_app_user_before_reading_them(backed_up):
    # On a rebuilt host the app user may have a different number, so the backup files
    # would otherwise belong to a stranger and be unreadable.
    result = backed_up.run("restore.sh", "--yes", "--data-dir", str(backed_up.tmp / "s3"))
    assert result.returncode == 0, result.stderr
    calls = backed_up.calls()
    chown = next(i for i, c in enumerate(calls) if c.startswith("chown -R nobody:nobody"))
    first_read = next(i for i, c in enumerate(calls) if "repair_tracker.backup verify" in c)
    assert chown < first_read


def test_restore_will_not_go_ahead_without_a_person_to_confirm(backed_up):
    before = backup.sha256_file(backed_up.data / backup.DB_NAME)
    result = backed_up.run("restore.sh")  # no --yes, and no terminal
    assert result.returncode == 1
    assert "needs a person to confirm" in result.stdout
    assert backup.sha256_file(backed_up.data / backup.DB_NAME) == before
    assert not any(c.startswith("systemctl stop") for c in backed_up.calls())


def test_restore_from_another_folder(backed_up):
    scratch = backed_up.tmp / "scratch2"
    result = backed_up.run(
        "restore.sh", "--yes", "--source-dir", str(backed_up.backups), "--data-dir", str(scratch)
    )
    assert result.returncode == 0, result.stderr + result.stdout
    assert (scratch / backup.DB_NAME).exists()


def test_restore_with_no_backups_says_so(host):
    result = host.run("restore.sh", "--yes")
    assert result.returncode == 1
    assert "No backups were found" in result.stdout


def test_restore_rejects_unknown_options(host):
    result = host.run("restore.sh", "--wipe-everything")
    assert result.returncode == 2
    assert "Unknown option" in result.stdout


# --- install.sh (dry run) -------------------------------------------------------------


def install(host, *args, extra_env=None):
    return host.run(
        "install.sh", "--dry-run", *args, extra_env={"SUDO_USER": "", **(extra_env or {})}
    )


def planned(result):
    return [line[2:] for line in result.stdout.splitlines() if line.startswith("+ ")]


FULL = [
    "--yes",
    "--lan",
    "192.168.1.0/24",
    "--ssh-from",
    "192.168.1.10",
]


def test_a_dry_run_lists_the_whole_install_and_changes_nothing(host):
    result = install(host, *FULL)
    assert result.returncode == 0, result.stderr + result.stdout
    steps = planned(result)
    joined = "\n".join(steps)
    assert "apt-get install -y python3 python3-flask python3-pil gunicorn" in joined
    assert "python3-pkg-resources" in joined  # gunicorn 20.1 needs it
    assert "bluez" in joined  # pairing the label printer (bluetoothctl)
    assert "useradd --system --user-group --no-create-home" in joined
    assert "write /etc/repair-tracker/repair-tracker.env (mode 0640)" in joined
    assert "systemctl enable repair-tracker.service" in joined
    assert "systemctl restart repair-tracker.service" in joined
    assert "systemctl enable --now repair-tracker-backup.timer" in joined
    assert "status --data /var/lib/repair-tracker --fail No backup has been made yet." in joined
    assert "unattended-upgrades" in joined


def test_the_ssh_rule_is_in_place_before_the_firewall_is_switched_on(host):
    steps = planned(install(host, *FULL))
    allow_ssh = next(
        i for i, s in enumerate(steps) if s.startswith("ufw allow from 192.168.1.10 to any port 22")
    )
    allow_app = next(
        i
        for i, s in enumerate(steps)
        if s.startswith("ufw allow from 192.168.1.0/24 to any port 8080")
    )
    enable = next(i for i, s in enumerate(steps) if s.startswith("ufw --force enable"))
    default_deny = next(i for i, s in enumerate(steps) if s == "ufw default deny incoming")
    assert default_deny < allow_ssh < enable
    assert allow_app < enable


def test_the_app_port_follows_the_port_option(host):
    steps = "\n".join(planned(install(host, *FULL, "--port", "9090")))
    assert "to any port 9090 proto tcp" in steps
    assert "REPAIR_TRACKER_BIND" not in steps  # the file's text is not printed, only its path


def test_without_both_networks_the_firewall_is_left_alone(host):
    for args in (
        ["--yes"],
        ["--yes", "--lan", "192.168.1.0/24"],
        ["--yes", "--ssh-from", "192.168.1.10"],
    ):
        result = install(host, *args)
        assert result.returncode == 0
        assert not any(s.startswith("ufw") for s in planned(result)), args
        assert "Not changed" in result.stdout


def test_no_firewall_option(host):
    result = install(host, *FULL, "--no-firewall")
    assert not any(s.startswith("ufw") for s in planned(result))
    assert "Skipped (--no-firewall)" in result.stdout


@pytest.mark.parametrize("flag", ["--lan", "--ssh-from"])
@pytest.mark.parametrize(
    "bad", ["everyone", "192.168.1.0/99", "999.1.1.1", "192.168.1.0/24; reboot"]
)
def test_a_bad_network_is_refused(host, flag, bad):
    args = [a if a != "192.168.1.0/24" and a != "192.168.1.10" else a for a in FULL]
    args[args.index(flag) + 1] = bad
    result = install(host, *args)
    assert result.returncode == 1
    assert "not a valid" in result.stderr
    assert not any(s.startswith("ufw --force enable") for s in planned(result))


def test_the_firewall_will_not_lock_out_the_person_installing(host):
    result = install(host, *FULL, extra_env={"SSH_CONNECTION": "10.9.9.9 51000 192.168.1.2 22"})
    assert result.returncode == 1
    assert "10.9.9.9" in result.stderr and "lock them out" in result.stderr
    assert not any(s.startswith("ufw") for s in planned(result))


def test_the_lockout_check_also_looks_at_other_open_ssh_sessions(host):
    peers = "0 0 192.168.1.2:22 [::ffff:10.9.9.9]:51000"
    result = install(host, *FULL, extra_env={"FAKE_SS_PEERS": peers})
    assert result.returncode == 1 and "10.9.9.9" in result.stderr


def test_an_ssh_session_from_the_allowed_address_is_fine(host):
    peers = "0 0 192.168.1.2:22 [::ffff:192.168.1.10]:51000"
    result = install(
        host,
        *FULL,
        extra_env={"SSH_CONNECTION": "192.168.1.10 51000 192.168.1.2 22", "FAKE_SS_PEERS": peers},
    )
    assert result.returncode == 0, result.stderr
    assert any(s.startswith("ufw --force enable") for s in planned(result))


def test_ssh_hardening_needs_a_key_to_fall_back_on(host):
    result = install(
        host,
        *FULL,
        extra_env={"SUDO_USER": "alice", "AUTHORIZED_KEYS_FILE": str(host.tmp / "none")},
    )
    assert "no SSH key to fall back on" in result.stdout
    assert not any("sshd_config.d" in s for s in planned(result))


def test_ssh_hardening_with_a_key_writes_its_settings_and_reloads(host):
    keys = host.tmp / "authorized_keys"
    keys.write_text("ssh-ed25519 AAAA test@host\n")
    result = install(
        host, *FULL, extra_env={"SUDO_USER": "alice", "AUTHORIZED_KEYS_FILE": str(keys)}
    )
    steps = planned(result)
    assert "write /etc/ssh/sshd_config.d/10-repair-tracker.conf (mode 0644)" in steps
    assert "systemctl try-reload-or-restart ssh" in steps


def test_no_ssh_hardening_option(host):
    keys = host.tmp / "authorized_keys"
    keys.write_text("ssh-ed25519 AAAA test@host\n")
    result = install(
        host,
        *FULL,
        "--no-ssh-hardening",
        extra_env={"SUDO_USER": "alice", "AUTHORIZED_KEYS_FILE": str(keys)},
    )
    assert not any("sshd_config.d" in s for s in planned(result))


def test_without_a_terminal_and_without_yes_nothing_risky_happens(host):
    keys = host.tmp / "authorized_keys"
    keys.write_text("ssh-ed25519 AAAA test@host\n")
    args = ["--lan", "192.168.1.0/24", "--ssh-from", "192.168.1.10"]
    result = install(
        host, *args, extra_env={"SUDO_USER": "alice", "AUTHORIZED_KEYS_FILE": str(keys)}
    )
    steps = planned(result)
    assert not any(s.startswith("ufw") for s in steps)
    assert not any("sshd_config.d" in s for s in steps)
    assert not any(
        s.startswith("systemctl enable --now repair-tracker-backup.timer") for s in steps
    )


@pytest.mark.parametrize(
    "args",
    [
        ["--port", "80"],
        ["--port", "abc"],
        ["--port", "70000"],
        ["--base-url", "http://nuc.local:8080"],  # removed, so it is refused
        ["--frobnicate"],
    ],
)
def test_bad_options_are_refused(host, args):
    result = install(host, "--yes", *args)
    assert result.returncode == 1
    assert planned(result) == []


def test_help_describes_the_options(host):
    result = host.run("install.sh", "--help")
    assert result.returncode == 0
    assert "--dry-run" in result.stdout and "--ssh-from" in result.stdout


def test_the_install_no_longer_asks_for_a_base_url(host):
    result = install(host, "--yes")
    assert "base-url" not in result.stdout
    assert "BASE_URL" not in (DEPLOY / "install.sh").read_text()


# --- the systemd files and the examples ----------------------------------------------


def parse_unit(name):
    parser = configparser.ConfigParser(strict=False, interpolation=None, delimiters=("=",))
    parser.optionxform = str
    parser.read(DEPLOY / name)
    return parser


def test_the_web_service_runs_as_its_own_user_inside_a_sandbox():
    service = parse_unit("repair-tracker.service")["Service"]
    assert service["User"] == "repairtracker"
    for setting, value in {
        "NoNewPrivileges": "true",
        "ProtectSystem": "strict",
        "ProtectHome": "true",
        "PrivateTmp": "true",
        "PrivateDevices": "true",
        "RestrictSUIDSGID": "true",
        "StateDirectory": "repair-tracker",
        "UMask": "0027",
    }.items():
        assert service[setting] == value, setting
    assert service["CapabilityBoundingSet"] == ""  # no special powers at all
    families = service["RestrictAddressFamilies"].split()
    assert "AF_BLUETOOTH" in families  # for printing labels
    assert set(families) == {"AF_UNIX", "AF_INET", "AF_INET6", "AF_BLUETOOTH"}  # and nothing else
    assert service["Restart"] == "on-failure"
    assert "--preload" in service["ExecStart"]
    assert "${REPAIR_TRACKER_BIND}" in service["ExecStart"]
    assert service["ExecStart"].endswith("wsgi:app")


def test_the_web_service_can_only_write_to_its_own_data_folder():
    service = parse_unit("repair-tracker.service")["Service"]
    assert "ReadWritePaths" not in service  # StateDirectory is the one writable place
    assert service["WorkingDirectory"] == "/opt/repair-tracker/app"


def test_the_backup_timer_runs_after_boot_and_daily():
    timer = parse_unit("repair-tracker-backup.timer")["Timer"]
    assert timer["OnBootSec"] == "5min"
    assert timer["OnUnitActiveSec"] == "1d"
    assert timer["Unit"] == "repair-tracker-backup.service"
    assert parse_unit("repair-tracker-backup.service")["Service"]["Type"] == "oneshot"


def test_every_setting_the_service_uses_is_in_the_example_file():
    example = (DEPLOY / "repair-tracker.env.example").read_text()
    for name in (
        "REPAIR_TRACKER_INSTANCE",
        "REPAIR_TRACKER_BIND",
        "REPAIR_TRACKER_HTTPS",
    ):
        assert f"\n{name}=" in "\n" + example, name


def test_the_install_script_writes_the_same_settings_as_the_example():
    script = (DEPLOY / "install.sh").read_text()
    example = (DEPLOY / "repair-tracker.env.example").read_text()
    for line in example.splitlines():
        if line.startswith("REPAIR_TRACKER_"):
            assert line.split("=")[0] + "=" in script, line


def test_the_default_backup_settings_match_the_example_file():
    example = {
        line.split("=")[0]: line.split("=", 1)[1]
        for line in (DEPLOY / "backup.conf.example").read_text().splitlines()
        if "=" in line and not line.startswith("#")
    }
    library = (DEPLOY / "lib.sh").read_text()
    for name, value in example.items():
        assert f"{name}={value}" in library, name


def test_every_script_passes_bash_syntax_check_and_is_executable():
    for script in DEPLOY.glob("*.sh"):
        assert subprocess.run(["bash", "-n", str(script)]).returncode == 0, script
        assert script.stat().st_mode & stat.S_IXUSR, f"{script} is not executable"


def test_no_script_contains_a_password_or_key():
    for path in DEPLOY.iterdir():
        text = path.read_text().lower()
        assert "password=" not in text and "passphrase=" not in text, path


def test_the_safety_copy_runs_from_the_installed_copy_not_the_download_folder():
    # The folder the install is started from may be in a home folder that the app's user cannot
    # enter, which made "python3 -m repair_tracker.backup" fail with "No module named".
    script = (DEPLOY / "install.sh").read_text()
    copy = script.index('cp -r "$SRC/repair_tracker"')
    snapshot = script.index("repair_tracker.backup snapshot")
    line = script[script.rindex("run runuser", 0, snapshot) : snapshot]
    assert copy < snapshot
    assert 'PYTHONPATH="$APP_DIR.new"' in line
    assert 'PYTHONPATH="$SRC"' not in script


# --- install.sh --https ---------------------------------------------------------------

HTTPS = ["--https", "ronalson.local"]
ENV_FILE = "/etc/repair-tracker/repair-tracker.env"


def https_steps(host, *extra):
    result = install(host, *FULL, *HTTPS, *extra)
    assert result.returncode == 0, result.stderr + result.stdout
    return planned(result), result


def test_without_https_nothing_about_caddy_or_port_443_is_planned(host):
    steps, result = planned(install(host, *FULL)), install(host, *FULL)
    joined = "\n".join(steps)
    for word in ("caddy", "443", "Caddyfile", "REPAIR_TRACKER_BIND", "set "):
        assert word not in joined, word
    assert "ufw allow from 192.168.1.0/24 to any port 8080 proto tcp" in joined
    assert "The app is at http://" in result.stdout


def test_https_installs_caddy_and_writes_its_settings_from_the_template(host):
    steps, _ = https_steps(host)
    joined = "\n".join(steps)
    assert "apt-get install -y caddy" in joined
    assert "write /etc/caddy/Caddyfile (mode 0644)" in joined
    assert "systemctl enable caddy" in joined and "systemctl restart caddy" in joined


def test_https_makes_the_app_listen_on_this_host_only_and_turns_on_the_secure_settings(host):
    steps, _ = https_steps(host)
    assert f"set REPAIR_TRACKER_BIND=127.0.0.1:8080 in {ENV_FILE}" in steps
    assert f"set REPAIR_TRACKER_HTTPS=1 in {ENV_FILE}" in steps


def test_https_follows_the_port_option(host):
    steps, _ = https_steps(host, "--port", "9000")
    joined = "\n".join(steps)
    assert f"set REPAIR_TRACKER_BIND=127.0.0.1:9000 in {ENV_FILE}" in steps
    assert "ufw delete allow from 192.168.1.0/24 to any port 9000 proto tcp" in joined
    assert "port 8080" not in joined


def test_https_opens_443_and_80_and_takes_away_the_apps_own_port(host):
    steps, _ = https_steps(host)
    joined = "\n".join(steps)
    assert "ufw allow from 192.168.1.0/24 to any port 443 proto tcp" in steps
    assert "ufw allow from 192.168.1.0/24 to any port 80 proto tcp" in steps
    assert "ufw delete allow from 192.168.1.0/24 to any port 8080 proto tcp" in steps
    assert "ufw allow from 192.168.1.0/24 to any port 8080" not in joined


def test_the_ssh_rule_is_still_first_and_the_firewall_last_with_https(host):
    steps, _ = https_steps(host)
    ssh = steps.index("ufw allow from 192.168.1.10 to any port 22 proto tcp")
    web = steps.index("ufw allow from 192.168.1.0/24 to any port 443 proto tcp")
    enable = steps.index("ufw --force enable")
    assert ssh < web < enable


def test_caddy_is_running_before_the_firewall_changes_and_after_the_app_is_up(host):
    steps, _ = https_steps(host)
    app = steps.index("systemctl restart repair-tracker.service")
    caddy = steps.index("systemctl restart caddy")
    firewall = steps.index("ufw default deny incoming")
    assert app < caddy < firewall


def test_the_certificate_is_copied_where_the_app_can_offer_it(host):
    steps, _ = https_steps(host)
    root = "/var/lib/caddy/.local/share/caddy/pki/authorities/local/root.crt"
    copy = f"install -m 0640 -o root -g repairtracker {root} /var/lib/repair-tracker/https/root.crt"
    assert copy in steps
    assert (
        "install -d -o repairtracker -g repairtracker -m 0750 /var/lib/repair-tracker/https"
        in steps
    )
    assert steps.index("systemctl restart caddy") < steps.index(copy)


def test_the_summary_gives_the_secure_address_and_says_how_to_trust_it(host):
    _, result = https_steps(host)
    assert "The app is at https://ronalson.local" in result.stdout
    assert "trust the certificate once" in result.stdout
    assert "Download the certificate" in result.stdout and "docs/install.md" in result.stdout
    assert "http://" not in result.stdout.split("The app is at", 1)[1].splitlines()[0]


def test_https_without_a_firewall_choice_says_the_ports_stay_closed_until_one_is_made(host):
    result = install(host, "--yes", *HTTPS)
    assert result.returncode == 0
    assert "ports 80 and 443 stay closed" in result.stdout
    assert not any(step.startswith("ufw") for step in planned(result))


def test_https_with_no_firewall_option_leaves_the_firewall_alone(host):
    steps, _ = https_steps(host, "--no-firewall")
    assert not any(step.startswith("ufw") for step in steps)


@pytest.mark.parametrize(
    "name", ["ronalson.local", "ronalson", "repairs.example.com", "a-b.c1.local", "x"]
)
def test_ordinary_host_names_are_accepted(host, name):
    assert install(host, "--yes", "--https", name).returncode == 0


@pytest.mark.parametrize(
    "name",
    ["Ronalson.local", "ron alson.local", "https://ronalson.local", "ronalson.local/",
     "-a.local", "a-.local", "a..local", ".local", "a_b.local", "ronalson.local:443",
     "x" * 64 + ".local", ("a" * 60 + ".") * 5 + "com", "a;b.local", "$(id).local", "a|b", ""],
)  # fmt: skip
def test_anything_that_is_not_a_plain_host_name_is_refused_before_anything_happens(host, name):
    result = install(host, "--yes", "--https", name)
    assert result.returncode != 0
    assert planned(result) == []


def test_the_https_option_needs_a_name(host):
    result = install(host, "--yes", "--https")
    assert result.returncode != 0 and planned(result) == []


def test_the_help_describes_the_https_option(host):
    result = host.run("install.sh", "--help")
    assert "--https NAME" in result.stdout and "Caddy" in result.stdout


# --- the Caddyfile --------------------------------------------------------------------


def rendered(name="ronalson.local", port="8080"):
    text = (DEPLOY / "Caddyfile.template").read_text()
    return text.replace("__HOSTNAME__", name).replace("__PORT__", port)


def test_the_caddyfile_serves_the_name_with_its_own_authority_and_passes_on_to_the_app():
    text = rendered()
    assert "\nronalson.local {\n" in text
    assert "tls internal" in text
    assert "reverse_proxy 127.0.0.1:8080" in text
    assert "__" not in text  # every placeholder was filled


def test_the_caddyfile_does_not_reach_out_or_open_anything_extra():
    text = rendered()
    for risky in ("0.0.0.0", "acme", "email", "http://", "*.", "file_server", "root *", "admin"):
        assert risky not in text, risky
    assert "skip_install_trust" in text  # the host does not need to trust its own authority


def test_the_caddyfile_names_the_port_it_was_given():
    assert "reverse_proxy 127.0.0.1:9000" in rendered(port="9000")


def test_the_installer_recognises_its_own_caddyfile_by_the_first_line():
    first = (DEPLOY / "Caddyfile.template").read_text().splitlines()[0]
    script = (DEPLOY / "install.sh").read_text()
    marker = "# Managed by Repair Tracker"
    assert first.startswith(marker) and f"'^{marker}'" in script


@pytest.mark.skipif(shutil.which("caddy") is None, reason="Caddy is not installed here")
@pytest.mark.parametrize("name", ["ronalson.local", "repairs.example.com", "nuc"])
def test_real_caddy_accepts_the_file(tmp_path, name):
    path = tmp_path / "Caddyfile"
    path.write_text(rendered(name))
    result = subprocess.run(
        ["caddy", "validate", "--config", str(path), "--adapter", "caddyfile"],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr[-500:]


# --- the small shell functions --------------------------------------------------------


def shell_function(name):
    """The text of one function from install.sh, so it can be run on its own."""
    script = (DEPLOY / "install.sh").read_text().splitlines()
    start = script.index(f"{name}() {{")
    end = next(i for i in range(start, len(script)) if script[i] == "}")
    return "\n".join(script[start : end + 1])


def run_shell(code, tmp_path):
    return subprocess.run(
        ["bash", "-c", code], capture_output=True, text=True, cwd=tmp_path, timeout=30
    )


def test_set_env_changes_a_line_adds_a_missing_one_and_touches_nothing_else(tmp_path):
    env = tmp_path / "x.env"
    env.write_text(
        "# a comment about REPAIR_TRACKER_BIND=old\nA=1\nREPAIR_TRACKER_BIND=0.0.0.0:8080\n"
        "REPAIR_TRACKER_HTTPS=0\nB=2\n"
    )
    code = f"DRY_RUN=0\n{shell_function('set_env')}\n"
    code += (
        f"set_env {env} REPAIR_TRACKER_BIND 127.0.0.1:8080\nset_env {env} REPAIR_TRACKER_HTTPS 1\n"
    )
    code += f"set_env {env} NEW_ONE x\n"
    assert run_shell(code, tmp_path).returncode == 0
    assert env.read_text() == (
        "# a comment about REPAIR_TRACKER_BIND=old\nA=1\nREPAIR_TRACKER_BIND=127.0.0.1:8080\n"
        "REPAIR_TRACKER_HTTPS=1\nB=2\nNEW_ONE=x\n"
    )


def test_set_env_does_not_mistake_a_longer_name_for_the_one_it_was_asked_to_change(tmp_path):
    env = tmp_path / "x.env"
    env.write_text("REPAIR_TRACKER_HTTPS_EXTRA=keep\n")
    code = f"DRY_RUN=0\n{shell_function('set_env')}\nset_env {env} REPAIR_TRACKER_HTTPS 1\n"
    run_shell(code, tmp_path)
    assert env.read_text() == "REPAIR_TRACKER_HTTPS_EXTRA=keep\nREPAIR_TRACKER_HTTPS=1\n"


def test_set_env_only_says_what_it_would_do_in_a_dry_run(tmp_path):
    env = tmp_path / "x.env"
    env.write_text("A=1\n")
    code = f"DRY_RUN=1\n{shell_function('set_env')}\nset_env {env} A 2\n"
    result = run_shell(code, tmp_path)
    assert env.read_text() == "A=1\n"
    assert f"+ set A=2 in {env}" in result.stdout


def test_try_run_carries_on_when_the_command_fails_but_a_dry_run_only_prints(tmp_path):
    code = f"DRY_RUN=0\n{shell_function('try_run')}\ntry_run false\ntry_run true\necho carried-on\n"
    assert run_shell("set -e\n" + code, tmp_path).stdout.strip() == "carried-on"
    dry = f"DRY_RUN=1\n{shell_function('try_run')}\ntry_run touch {tmp_path}/made\n"
    assert "+ touch" in run_shell(dry, tmp_path).stdout
    assert not (tmp_path / "made").exists()


def test_set_env_keeps_the_files_mode(tmp_path):
    env = tmp_path / "x.env"
    env.write_text("A=1\n")
    env.chmod(0o640)
    code = f"DRY_RUN=0\n{shell_function('set_env')}\nset_env {env} A 2\n"
    run_shell(code, tmp_path)
    assert env.read_text() == "A=2\n" and (env.stat().st_mode & 0o777) == 0o640


# --- the second copy of the backups ---------------------------------------------------


@pytest.fixture
def second(host):
    """A second backup place, as a mounted disk would be, named in the config."""
    folder = host.tmp / "usb"
    folder.mkdir()
    host.config.write_text(host.config.read_text() + f"BACKUP_COPY_DIR={folder}\n")
    host.copy = folder
    return host


def runs(host):
    return [c for c in host.calls() if c.startswith("runuser") and "repair_tracker.backup run" in c]


def test_without_a_second_place_there_is_one_backup_and_the_old_behaviour(host):
    assert host.run("backup.sh").returncode == 0
    assert len(runs(host)) == 1 and "mountpoint" not in commands(host.calls())


def test_a_second_place_gets_its_own_complete_backup(second):
    result = second.run("backup.sh")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Second copy finished." in result.stdout and "Backup finished." in result.stdout
    assert len(runs(second)) == 2
    for place in (second.backups, second.copy):
        names = backup.list_generations(place)
        assert len(names) == 1
        assert backup.verify_generation(place, names[0]) == []
    assert second.status()["ok"] is True
    assert (second.copy / backup.ROOT_NAME).is_dir()


def test_the_second_copy_does_not_change_what_the_app_is_told(second):
    second.run("backup.sh")
    status = second.status()
    assert status["dest"] == str(second.backups)  # the first backup's place, not the second
    assert "No new backup" not in status["message"]


def test_the_second_copy_asks_the_disk_check_and_hands_the_folder_to_the_app_user(second):
    second.run("backup.sh")
    assert f"mountpoint -q {second.copy}" in second.calls()
    assert any(
        c.startswith("chown -R nobody:nobody") and str(second.copy) in c for c in second.calls()
    )


def test_a_second_place_that_is_not_there_is_never_made_and_the_first_backup_stands(second):
    second.copy.rmdir()
    result = second.run("backup.sh")
    assert result.returncode == 1
    assert not second.copy.exists()  # a missing disk's folder must not appear on the host's disk
    assert len(backup.list_generations(second.backups)) == 1
    status = second.status()
    assert status["ok"] is False
    assert "second copy was not" in status["message"] and "was not found" in status["message"]
    assert "plugged in" in status["message"]


def test_a_folder_that_is_not_a_mounted_disk_is_refused_and_left_empty(second):
    result = second.run("backup.sh", extra_env={"FAKE_MOUNTPOINT": "0"})
    assert result.returncode == 1
    assert list(second.copy.iterdir()) == []
    assert "not a mounted disk" in second.status()["message"]
    assert len(backup.list_generations(second.backups)) == 1


def test_an_ordinary_folder_is_allowed_when_the_config_says_so(second):
    second.config.write_text(second.config.read_text() + "BACKUP_COPY_ANY_FOLDER=1\n")
    result = second.run("backup.sh", extra_env={"FAKE_MOUNTPOINT": "0"})
    assert result.returncode == 0 and len(backup.list_generations(second.copy)) == 1
    assert "mountpoint" not in commands(second.calls())


def test_the_same_folder_twice_is_refused(host):
    host.config.write_text(host.config.read_text() + f"BACKUP_COPY_DIR={host.backups}\n")
    result = host.run("backup.sh")
    assert result.returncode == 1
    assert "same folder as BACKUP_DIR" in host.status()["message"]
    assert len(runs(host)) == 1


def test_a_failure_in_the_second_copy_is_shown_with_its_reason(second):
    result = second.run("backup.sh", extra_env={"FAKE_FAIL_DEST": str(second.copy)})
    assert result.returncode == 1
    status = second.status()
    assert status["ok"] is False
    assert status["message"] == (
        "The backup was made, but the second copy was not: Error: The disk is full."
    )
    assert len(backup.list_generations(second.backups)) == 1  # the first one was kept


def test_the_warning_clears_the_next_time_both_backups_work(second):
    second.run("backup.sh", extra_env={"FAKE_MOUNTPOINT": "0"})
    assert second.status()["ok"] is False
    time.sleep(1.1)
    assert second.run("backup.sh", "--force").returncode == 0
    assert second.status()["ok"] is True
    assert len(backup.list_generations(second.copy)) == 1


def test_a_failed_first_backup_is_not_followed_by_a_second_copy(second):
    (second.data / backup.DB_NAME).unlink()
    assert second.run("backup.sh").returncode == 1
    assert len(runs(second)) == 1 and "mountpoint" not in commands(second.calls())
    assert list((second.copy).iterdir()) == []


def test_force_applies_to_both_copies_and_each_keeps_its_own_generations(second):
    second.config.write_text(second.config.read_text() + "KEEP_GENERATIONS=1\n")
    second.run("backup.sh")
    time.sleep(1.1)
    assert second.run("backup.sh", "--force").returncode == 0
    for place in (second.backups, second.copy):
        assert len(backup.list_generations(place)) == 1, place  # pruned to 1 in each
    assert all("--force" in c for c in runs(second)[2:])


def test_a_backup_skipped_for_being_recent_is_skipped_in_both_places(second):
    second.run("backup.sh")
    again = second.run("backup.sh")
    assert again.returncode == 0
    assert len(backup.list_generations(second.backups)) == 1
    assert len(backup.list_generations(second.copy)) == 1


def test_a_restore_can_come_from_the_second_copy(second):
    second.run("backup.sh")
    scratch = second.tmp / "scratch"
    result = second.run(
        "restore.sh", "--yes", "--source-dir", str(second.copy), "--data-dir", str(scratch)
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert (scratch / backup.DB_NAME).exists()


def test_the_example_config_explains_the_second_place_and_leaves_it_off():
    example = (DEPLOY / "backup.conf.example").read_text()
    assert "# BACKUP_COPY_DIR=/mnt/backup-usb" in example
    assert "\nBACKUP_COPY_DIR=" not in example  # off until someone turns it on
    library = (DEPLOY / "lib.sh").read_text()
    assert "BACKUP_COPY_DIR=\n" in library and "BACKUP_COPY_ANY_FOLDER=0" in library


# --- uninstall.sh -----------------------------------------------------------------------
UNIT_NAMES = [
    "repair-tracker.service",
    "repair-tracker-backup.service",
    "repair-tracker-backup.timer",
    "repair-tracker-smart.service",
    "repair-tracker-smart.timer",
]


@pytest.fixture
def installed(host):
    """The host after an install: program, settings, units, commands, Caddy and SSH files."""
    t = host.tmp
    fake = t / "bin"
    for name, body in {
        "id": 'if [ "$1" = -u ]; then echo 0; else exit 0; fi',
        "ufw": 'echo "ufw $*" >> "$FAKE_LOG"',
        "userdel": 'echo "userdel $*" >> "$FAKE_LOG"',
    }.items():
        (fake / name).write_text("#!/bin/sh\n" + body + "\n")
        (fake / name).chmod(0o755)
    prefix, conf, units, local = (
        t / "opt/repair-tracker",
        t / "etc/repair-tracker",
        t / "units",
        t / "local",
    )
    for folder in (prefix / "app", prefix / "bin", conf, units, local, t / "caddy", t / "sshd"):
        folder.mkdir(parents=True)
    (prefix / "bin/backup.sh").write_text("x")
    (conf / "repair-tracker.env").write_text("SECRET_KEY=x\n")
    for unit in UNIT_NAMES:
        (units / unit).write_text("[Unit]\n")
    for command in ("backup", "restore", "admin", "uninstall"):
        (local / f"repair-tracker-{command}").symlink_to(prefix / "bin/backup.sh")
    (local / "repair-tracker-other").symlink_to(prefix / "bin/backup.sh")
    (t / "caddy/Caddyfile").write_text("# Managed by Repair Tracker\nx\n")
    (t / "sshd/10-repair-tracker.conf").write_text("PasswordAuthentication no\n")
    # The data folder is named as it is on a real host, which the script insists on.
    real = t / "lib/repair-tracker"
    real.parent.mkdir()
    host.data.rename(real)
    host.config.write_text(host.config.read_text().replace(str(host.data), str(real)))
    host.data = real
    host.run("backup.sh", "--force")
    host.prefix, host.conf, host.units, host.local = prefix, conf, units, local
    host.env.update(
        REPAIR_TRACKER_PREFIX=str(prefix),
        REPAIR_TRACKER_CONF_DIR=str(conf),
        REPAIR_TRACKER_UNIT_DIR=str(units),
        REPAIR_TRACKER_LOCAL_BIN=str(local),
        REPAIR_TRACKER_CADDYFILE=str(t / "caddy/Caddyfile"),
        REPAIR_TRACKER_SSHD_CONF=str(t / "sshd/10-repair-tracker.conf"),
    )
    host.config.write_text(host.config.read_text() + "SERVICE_USER=repairtracker\n")
    return host


def test_uninstall_dry_run_changes_nothing(installed):
    result = installed.run("uninstall.sh", "--dry-run", "--delete-data", "--delete-backups")
    assert result.returncode == 0, result.stderr + result.stdout
    assert installed.prefix.exists() and installed.data.exists() and installed.backups.exists()
    steps = planned(result)
    assert any(s.startswith("systemctl disable --now repair-tracker-smart.timer") for s in steps)
    assert any(s.startswith("rm -rf") and s.endswith("opt/repair-tracker") for s in steps)
    assert not any("--- " in s for s in steps)
    assert not any(c.startswith("systemctl") for c in installed.calls())


def test_uninstall_removes_the_program_and_keeps_data_and_backups(installed):
    result = installed.run("uninstall.sh", "--yes")
    assert result.returncode == 0, result.stderr + result.stdout
    assert not installed.prefix.exists() and not installed.conf.exists()
    assert not any(installed.units.iterdir())
    assert not any(
        p.name.startswith("repair-tracker-")
        for p in installed.local.iterdir()
        if p.name != "repair-tracker-other"
    )
    assert installed.data.exists() and (installed.data / backup.DB_NAME).exists()
    assert (installed.backups / "repair-tracker").exists()
    calls = installed.calls()
    for unit in UNIT_NAMES:
        assert f"systemctl disable --now {unit}" in calls
    assert "systemctl daemon-reload" in calls
    assert not any(c.startswith("userdel") for c in calls)
    assert "Kept the data" in result.stdout


def test_uninstall_leaves_a_link_that_is_not_its_own(installed):
    other = installed.tmp / "elsewhere.sh"
    other.write_text("x")
    (installed.local / "repair-tracker-backup").unlink()
    (installed.local / "repair-tracker-backup").symlink_to(other)
    installed.run("uninstall.sh", "--yes")
    assert (installed.local / "repair-tracker-backup").is_symlink()
    assert not (installed.local / "repair-tracker-admin").exists()


def test_uninstall_without_yes_or_a_terminal_changes_nothing(installed):
    result = installed.run("uninstall.sh")
    assert result.returncode == 1
    assert installed.prefix.exists() and installed.units.joinpath(UNIT_NAMES[0]).exists()
    assert not any(c.startswith("systemctl") for c in installed.calls())


def test_uninstall_deletes_data_and_backups_only_when_asked(installed):
    result = installed.run("uninstall.sh", "--yes", "--delete-data", "--delete-backups")
    assert result.returncode == 0, result.stderr + result.stdout
    assert not installed.data.exists()
    assert not (installed.backups / "repair-tracker").exists()
    assert any(c.startswith("userdel repairtracker") for c in installed.calls())


def test_uninstall_deletes_one_kind_at_a_time(installed):
    installed.run("uninstall.sh", "--yes", "--delete-backups")
    assert installed.data.exists() and not (installed.backups / "repair-tracker").exists()
    assert not any(c.startswith("userdel") for c in installed.calls())


def test_deleting_data_without_yes_or_a_terminal_stops_before_anything_changes(installed):
    result = installed.run("uninstall.sh", "--delete-data")
    assert result.returncode == 1
    assert installed.data.exists() and installed.prefix.exists()


@pytest.mark.skipif(not hasattr(os, "openpty"), reason="needs a pseudo terminal")
def test_deleting_data_needs_the_phrase_typed(installed):
    import pty

    def attempt(typed):
        pid, fd = pty.fork()
        if pid == 0:
            os.chdir(installed.tmp)
            os.execvpe(
                "bash", ["bash", str(DEPLOY / "uninstall.sh"), "--delete-data"], {**installed.env}
            )
        os.read(fd, 4096)
        for line in typed:
            os.write(fd, line.encode())
            time.sleep(0.5)
        output = b""
        try:
            while chunk := os.read(fd, 4096):
                output += chunk
        except OSError:
            pass
        os.waitpid(pid, 0)
        return output.decode()

    attempt(["y\n", "yes\n"])
    assert installed.data.exists()
    attempt(["y\n", "delete my data\n"])
    assert not installed.data.exists()


def test_second_copy_folder_backups_go_too(installed):
    second = installed.tmp / "usb"
    (second / "repair-tracker").mkdir(parents=True)
    installed.config.write_text(installed.config.read_text() + f"BACKUP_COPY_DIR={second}\n")
    installed.run("uninstall.sh", "--yes", "--delete-backups")
    assert second.exists() and not (second / "repair-tracker").exists()


def test_uninstall_never_deletes_a_folder_that_is_not_its_own(installed):
    precious = installed.tmp / "photos"
    precious.mkdir()
    (precious / "keep.txt").write_text("x")
    installed.config.write_text(installed.config.read_text() + f"DATA_DIR={precious}\n")
    result = installed.run("uninstall.sh", "--yes", "--delete-data")
    assert (precious / "keep.txt").exists()
    assert "not a folder named repair-tracker" in result.stdout


def test_uninstall_refuses_a_relative_or_dotted_path(installed):
    (installed.tmp / "x").mkdir()
    (installed.tmp / "repair-tracker").mkdir()
    for bad in ("data/repair-tracker", f"{installed.tmp}/x/../repair-tracker"):
        installed.config.write_text(installed.config.read_text() + f"DATA_DIR={bad}\n")
        result = installed.run("uninstall.sh", "--dry-run", "--delete-data")
        assert not any(s.startswith("rm -rf") and bad in s for s in planned(result))


def test_uninstall_puts_back_the_caddyfile_that_was_there(installed):
    caddy = installed.tmp / "caddy/Caddyfile"
    (installed.tmp / "caddy/Caddyfile.pre-repair-tracker").write_text("# mine\n")
    installed.run("uninstall.sh", "--yes")
    assert caddy.read_text() == "# mine\n"
    assert "systemctl restart caddy" in installed.calls()


def test_uninstall_removes_its_own_caddyfile_and_stops_caddy(installed):
    installed.run("uninstall.sh", "--yes")
    assert not (installed.tmp / "caddy/Caddyfile").exists()
    assert "systemctl disable --now caddy" in installed.calls()


def test_uninstall_leaves_a_caddyfile_it_did_not_write(installed):
    caddy = installed.tmp / "caddy/Caddyfile"
    caddy.write_text("example.com {\n}\n")
    installed.run("uninstall.sh", "--yes")
    assert caddy.read_text() == "example.com {\n}\n"
    assert not any(c.endswith(" caddy") for c in installed.calls())


def test_uninstall_leaves_the_ssh_and_firewall_settings_unless_asked(installed):
    installed.run("uninstall.sh", "--yes")
    assert (installed.tmp / "sshd/10-repair-tracker.conf").exists()
    assert not any(c.startswith("ufw") for c in installed.calls())


def test_uninstall_restores_ssh_and_removes_firewall_rules_when_asked(installed):
    result = installed.run("uninstall.sh", "--yes", "--restore-ssh", "--lan", "192.168.1.0/24")
    assert result.returncode == 0, result.stderr + result.stdout
    assert not (installed.tmp / "sshd/10-repair-tracker.conf").exists()
    calls = installed.calls()
    assert "systemctl try-reload-or-restart ssh" in calls
    for port in ("80", "443", "8080"):
        assert f"ufw delete allow from 192.168.1.0/24 to any port {port} proto tcp" in calls
    assert not any(c.startswith("ufw") and "ssh" in c.lower() for c in calls)


def test_uninstall_rejects_bad_options(installed):
    assert installed.run("uninstall.sh", "--wipe").returncode == 1
    assert installed.run("uninstall.sh", "--port", "x").returncode == 1


def test_uninstall_can_be_run_twice(installed):
    assert installed.run("uninstall.sh", "--yes").returncode == 0
    assert installed.run("uninstall.sh", "--yes", "--delete-data").returncode == 0
    assert not installed.data.exists()


def test_install_puts_the_uninstaller_and_the_disk_check_in_place(host):
    joined = "\n".join(planned(install(host, *FULL)))
    assert "uninstall.sh /opt/repair-tracker/bin/uninstall.sh" in joined
    assert "smart-check.py /opt/repair-tracker/bin/smart-check.py" in joined
    assert "repair-tracker-uninstall" in joined
    assert "smartmontools" in joined
    assert "systemctl enable --now repair-tracker-smart.timer" in joined
    for unit in ("repair-tracker-smart.service", "repair-tracker-smart.timer"):
        assert f"{unit} /etc/systemd/system/{unit}" in joined
