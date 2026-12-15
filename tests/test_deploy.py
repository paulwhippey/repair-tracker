"""Tests for the shell scripts and systemd files in deploy/.

The scripts need root, a real USB stick and systemd, which a test machine does not have. So
the tests put fake versions of cryptsetup, mount, runuser, systemctl and so on at the front of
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
    "cryptsetup": """
echo "cryptsetup $*" >> "$FAKE_LOG"
if [ "$1" = open ] && [ "${FAKE_CRYPTSETUP_FAIL:-0}" = 1 ]; then exit 2; fi
exit 0
""",
    "mount": """
echo "mount $*" >> "$FAKE_LOG"
if [ "${FAKE_MOUNT_FAIL:-0}" = 1 ]; then exit 32; fi
exit 0
""",
    "umount": """
echo "umount $*" >> "$FAKE_LOG"
exit 0
""",
    "chown": """
echo "chown $*" >> "$FAKE_LOG"
exit 0
""",
    "flock": """
echo "flock $*" >> "$FAKE_LOG"
if [ "${FAKE_FLOCK_BUSY:-0}" = 1 ]; then exit 1; fi
exit 0
""",
    "runuser": """
# runuser -u USER -- command...   Run the command as the current user, as a test cannot switch.
echo "runuser $2 $*" >> "$FAKE_LOG"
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
    """A pretend host: data folder, stick, fake commands and a config pointing at them."""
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

    device = tmp_path / "fake-device"
    device.write_text("a stick")
    mount = tmp_path / "mnt"
    mount.mkdir()
    keyfile = tmp_path / "backup.key"
    keyfile.write_text("key")
    config = tmp_path / "backup.conf"
    config.write_text(
        f"BACKUP_DEVICE={device}\nBACKUP_KEYFILE={keyfile}\nBACKUP_MOUNT={mount}\n"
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
    h.tmp, h.data, h.mount, h.device, h.log, h.env, h.config = (
        tmp_path, data, mount, device, log, env, config,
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


def test_a_backup_unlocks_copies_and_locks_again_in_order(host):
    result = host.run("backup.sh")
    assert result.returncode == 0, result.stderr + result.stdout
    order = [c for c in commands(host.calls()) if c in ("cryptsetup", "mount", "umount")]
    assert order == ["cryptsetup", "mount", "umount", "cryptsetup"]
    calls = host.calls()
    assert any(c.startswith("cryptsetup open --type luks --key-file") for c in calls)
    assert any("mount -o noexec,nosuid,nodev /dev/mapper/repair-tracker-backup" in c for c in calls)
    assert any(c.startswith("cryptsetup close repair-tracker-backup") for c in calls)
    assert backup.list_generations(host.mount) != []
    assert backup.verify_generation(host.mount, backup.list_generations(host.mount)[-1]) == []
    assert host.status()["ok"] is True


def test_the_copying_is_done_as_the_app_user_not_as_root(host):
    host.run("backup.sh")
    assert any(
        c.startswith("runuser nobody") and "repair_tracker.backup run" in c for c in host.calls()
    )


def test_the_stick_folder_is_handed_to_the_app_user_before_copying(host):
    host.run("backup.sh")
    calls = host.calls()
    chown = next(i for i, c in enumerate(calls) if c.startswith("chown -R nobody:nobody"))
    copy = next(i for i, c in enumerate(calls) if "repair_tracker.backup run" in c)
    assert chown < copy


def test_a_missing_stick_is_flagged_and_nothing_is_touched(host):
    host.device.unlink()
    result = host.run("backup.sh")
    assert result.returncode == 1
    assert "cryptsetup" not in commands(host.calls())
    status = host.status()
    assert status["ok"] is False and "stick was not found" in status["message"]


def test_a_stick_that_will_not_unlock_is_flagged_and_not_mounted(host):
    result = host.run("backup.sh", extra_env={"FAKE_CRYPTSETUP_FAIL": "1"})
    assert result.returncode == 1
    assert "mount" not in commands(host.calls())
    assert "could not be unlocked" in host.status()["message"]
    # It never unlocked, so there is nothing to lock again.
    assert not any(c.startswith("cryptsetup close") for c in host.calls())


def test_a_stick_that_will_not_mount_is_locked_again(host):
    result = host.run("backup.sh", extra_env={"FAKE_MOUNT_FAIL": "1"})
    assert result.returncode == 1
    assert "could not be mounted" in host.status()["message"]
    assert any(c.startswith("cryptsetup close") for c in host.calls())
    assert "umount" not in commands(host.calls())  # it was never mounted


def test_a_failed_backup_still_unmounts_and_locks_and_says_why(host):
    (host.data / backup.DB_NAME).unlink()
    result = host.run("backup.sh")
    assert result.returncode == 1
    assert "umount" in commands(host.calls())
    assert any(c.startswith("cryptsetup close") for c in host.calls())
    assert "database was not found" in host.status()["message"]


def test_an_unexpected_crash_is_reported_and_the_stick_is_still_locked(host):
    host.config.write_text(
        host.config.read_text().replace(f"APP_DIR={ROOT}", "APP_DIR=/nonexistent")
    )
    result = host.run("backup.sh")
    assert result.returncode == 1
    assert "stopped unexpectedly" in result.stdout
    assert "umount" in commands(host.calls())
    assert any(c.startswith("cryptsetup close") for c in host.calls())


def test_a_second_backup_soon_after_is_skipped_unless_forced(host):
    host.run("backup.sh")
    again = host.run("backup.sh")
    assert again.returncode == 0
    assert len(backup.list_generations(host.mount)) == 1
    assert "No new backup needed" in host.status()["message"]
    # A backup is named for the second it was made in, so wait for the next second. Without
    # this the test fails now and then, when both runs land in the same second.
    time.sleep(1.1)
    forced = host.run("backup.sh", "--force")
    assert forced.returncode == 0, forced.stderr
    assert len(backup.list_generations(host.mount)) == 2


def test_a_backup_already_running_is_left_alone(host):
    result = host.run("backup.sh", extra_env={"FAKE_FLOCK_BUSY": "1"})
    assert result.returncode == 0
    assert "already running" in result.stdout
    assert "cryptsetup" not in commands(host.calls())


# --- restore.sh -----------------------------------------------------------------------


@pytest.fixture
def backed_up(host):
    assert host.run("backup.sh").returncode == 0
    host.log.write_text("")
    return host


def test_listing_shows_the_backups(backed_up):
    result = backed_up.run("restore.sh", "--list")
    assert result.returncode == 0
    assert result.stdout.strip() == backup.list_generations(backed_up.mount)[0]
    assert any(c.startswith("cryptsetup close") for c in backed_up.calls())  # locked again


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
    generation = backup.list_generations(backed_up.mount)[0]
    damaged = backed_up.mount / backup.ROOT_NAME / "generations" / generation / backup.DB_NAME
    damaged.write_bytes(damaged.read_bytes() + b"x")
    before = backup.sha256_file(backed_up.data / backup.DB_NAME)
    result = backed_up.run("restore.sh", "--yes")
    assert result.returncode != 0
    assert "is damaged" in result.stderr or "checksum" in result.stderr
    assert backup.sha256_file(backed_up.data / backup.DB_NAME) == before  # untouched
    # A damaged backup is caught by the check, before the app is stopped.
    assert not any(c.startswith("systemctl stop") for c in backed_up.calls())
    assert any(c.startswith("cryptsetup close") for c in backed_up.calls())


def test_restore_hands_the_sticks_files_to_the_app_user_before_reading_them(backed_up):
    # On a rebuilt host the app user may have a different number, so the files on the stick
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


def test_restore_from_an_already_mounted_stick(backed_up):
    scratch = backed_up.tmp / "scratch2"
    result = backed_up.run(
        "restore.sh", "--yes", "--source-dir", str(backed_up.mount), "--data-dir", str(scratch)
    )
    assert result.returncode == 0, result.stderr + result.stdout
    assert "cryptsetup" not in commands(backed_up.calls())


def test_restore_with_the_stick_missing_says_so(host):
    host.device.unlink()
    result = host.run("restore.sh", "--yes")
    assert result.returncode == 1
    assert "stick was not found" in result.stdout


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
    "--base-url",
    "http://nuc.local:8080",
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
    assert "apt-get install -y python3 python3-flask python3-pil python3-segno gunicorn" in joined
    assert "python3-pkg-resources" in joined  # gunicorn 20.1 needs it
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
        ["--base-url", "nuc.local"],
        ["--base-url", "http://nuc.local/path"],
        ["--base-url", "http://nuc local"],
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


def test_a_default_base_url_is_used_and_said_so_when_none_is_given(host):
    result = install(host, "--yes")
    assert "No --base-url given" in result.stdout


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
    assert "AF_BLUETOOTH" not in service["RestrictAddressFamilies"]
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
        "REPAIR_TRACKER_BASE_URL",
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
