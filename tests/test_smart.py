"""Disk health (SMART): reading the collector's file, the Host page section and the collector."""
# ruff: noqa: F811  (fixtures imported from test_hoststatus are used by name)

import dataclasses
import json
import os
import stat
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from test_hoststatus import host, point_at, signed_in  # noqa: F401  (fixtures)

from repair_tracker import hoststatus, smart
from repair_tracker.hoststatus import ERROR, INFO, OK, WARN

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "deploy" / "smart-check.py"
NOW = datetime(2025, 6, 1, 12, 0, tzinfo=UTC)


def stamp(days_ago=0):
    return (NOW - timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def sata(model="Samsung SSD 870", passed=True, attrs=None):
    table = [{"id": i, "name": "x", "raw": {"value": v}} for i, v in (attrs or {}).items()]
    return {
        "device": {"name": "/dev/sda", "type": "sat"},
        "model_name": model,
        "smart_status": {"passed": passed},
        "ata_smart_attributes": {"table": table},
        "power_on_time": {"hours": 12345},
        "serial_number": "S1234SECRET",
    }


def nvme(**log):
    base = {
        "critical_warning": 0,
        "percentage_used": 3,
        "available_spare": 100,
        "available_spare_threshold": 10,
        "media_errors": 0,
    }
    base.update(log)
    return {
        "device": {"name": "/dev/nvme0", "type": "nvme"},
        "model_name": "WD Blue SN570",
        "smart_status": {"passed": True},
        "nvme_smart_health_information_log": base,
        "serial_number": "NVMESECRET",
    }


# --- judging one disk ---------------------------------------------------------------


def test_healthy_sata():
    name, level, value, detail = smart.judge(sata())
    assert (level, value) == ("ok", "Healthy")
    assert name == "Samsung SSD 870 (/dev/sda)"
    assert "12,345 hours" in detail


def test_failing_is_an_error():
    _, level, value, _ = smart.judge(sata(passed=False))
    assert level == "error" and "failing" in value


@pytest.mark.parametrize(
    "attr,word", [(5, "reallocated"), (197, "waiting"), (198, "could not be corrected")]
)
def test_sector_counts_warn(attr, word):
    _, level, value, _ = smart.judge(sata(attrs={attr: 3}))
    assert level == "warn" and word in value and "3 " in value


def test_single_sector_is_singular():
    assert "1 reallocated sector" in smart.judge(sata(attrs={5: 1}))[2]
    assert "2 reallocated sectors" in smart.judge(sata(attrs={5: 2}))[2]


def test_zero_sector_counts_are_fine():
    assert smart.judge(sata(attrs={5: 0, 197: 0, 198: 0}))[1] == "ok"


def test_failing_beats_sector_warning():
    assert smart.judge(sata(passed=False, attrs={5: 4}))[1] == "error"


def test_healthy_nvme():
    assert smart.judge(nvme())[1:3] == ("ok", "Healthy")


def test_nvme_critical_warning_is_an_error():
    _, level, value, _ = smart.judge(nvme(critical_warning=4))
    assert level == "error" and "critical warning" in value


def test_nvme_wear_threshold():
    assert smart.judge(nvme(percentage_used=89))[1] == "ok"
    _, level, value, _ = smart.judge(nvme(percentage_used=90))
    assert level == "warn" and "90%" in value


def test_nvme_low_spare():
    assert smart.judge(nvme(available_spare=10))[1] == "ok"
    assert smart.judge(nvme(available_spare=9))[1] == "warn"


def test_nvme_media_errors():
    _, level, value, _ = smart.judge(nvme(media_errors=2))
    assert level == "warn" and "2 media errors" in value


def test_nvme_warnings_do_not_lower_an_error():
    assert smart.judge(nvme(critical_warning=1, percentage_used=95))[1] == "error"


@pytest.mark.parametrize(
    "junk", [None, 5, "text", [], {}, {"smart_status": 3}, {"ata_smart_attributes": "x"}]
)
def test_garbage_does_not_raise(junk):
    name, level, value, _ = smart.judge(junk)
    assert level == "ok" and name == "A disk" and value == "Healthy"


def test_odd_field_types_are_skipped():
    disk = sata()
    disk["ata_smart_attributes"] = {"table": ["x", {"id": "5", "raw": {"value": "9"}}, {"id": 5}]}
    disk["nvme_smart_health_information_log"] = {
        "critical_warning": True,
        "percentage_used": "99",
        "media_errors": True,
    }
    assert smart.judge(disk)[1] == "ok"


def test_error_key_is_not_a_failure():
    _, level, value, detail = smart.judge({"device": {"name": "/dev/sdb"}, "error": "no access"})
    assert (level, value, detail) == ("ok", "No answer", "no access")


def test_serial_number_is_never_shown():
    for disk in (sata(), nvme()):
        assert "SECRET" not in " ".join(smart.judge(disk))


def test_long_names_are_cut():
    assert len(smart.judge(sata(model="M" * 500))[0]) < 140


# --- the file -----------------------------------------------------------------------


def test_load(tmp_path):
    f = tmp_path / "s.json"
    assert smart.load(f) is None
    f.write_text("not json")
    assert smart.load(f) is None
    f.write_text("[1]")
    assert smart.load(f) is None
    f.write_text('{"a": 1}')
    assert smart.load(f) == {"a": 1}


def test_checked_at():
    assert smart.checked_at({"checked": "2025-06-01T12:00:00Z"}) == NOW
    assert smart.checked_at({"checked": "yesterday"}) is None
    assert smart.checked_at({"checked": 5}) is None
    assert smart.checked_at({}) is None


# --- the Host page section ----------------------------------------------------------


def lines(host, data=None, quick=False, raw=None):
    path = host.src.smart_path
    if raw is not None:
        path.write_text(raw)
    elif data is not None:
        path.write_text(json.dumps(data))
    report = hoststatus.collect(host.src, quick=quick, now=NOW)
    return next(s for s in report.sections if s.title == "Disk health").lines, report


def test_no_file_is_not_a_problem(host):
    found, report = lines(host)
    assert [(x.value, x.level) for x in found] == [("Not checked yet", INFO)]
    assert not [p for p in report.problems() if p.label.startswith("Disk health")]


def test_default_path_is_in_the_data_folder(host):
    assert host.src.smart_path == host.data / "smart-status.json"


def test_healthy_disks_listed(host):
    found, report = lines(host, {"checked": stamp(), "disks": [sata(), nvme()]})
    assert [x.level for x in found] == [OK, OK]
    assert found[0].label == "Health of Samsung SSD 870 (/dev/sda)"
    assert len(found) == 2
    assert not [p for p in report.problems() if "Health of" in p.label]


def test_failing_disk_in_banner_both_modes(host):
    data = {"checked": stamp(), "disks": [sata(passed=False), nvme()]}
    for quick in (True, False):
        found, report = lines(host, data, quick=quick)
        assert found[0].level == ERROR
        banner = report.problems(banner_only=True)
        assert any("Samsung" in p.label and p.level == ERROR for p in banner)


def test_warning_disk(host):
    found, _ = lines(host, {"checked": stamp(), "disks": [sata(attrs={197: 2})]})
    assert found[0].level == WARN


def test_stale_check_warns(host):
    found, _ = lines(host, {"checked": stamp(29), "disks": [sata()]})
    assert len(found) == 1
    found, report = lines(host, {"checked": stamp(30), "disks": [sata()]})
    assert found[-1].label == "Disk health last checked"
    assert found[-1].level == WARN and "30 days" in found[-1].value


def test_collector_error_shown_as_info(host):
    found, _ = lines(
        host, {"checked": stamp(), "disks": [], "error": "smartmontools is not installed"}
    )
    assert found[0].level == INFO and "not installed" in found[0].detail


def test_no_disks(host):
    found, _ = lines(host, {"checked": stamp(), "disks": []})
    assert found[0].value == "No disk reported" and found[0].level == INFO


@pytest.mark.parametrize("raw", ["garbage", "[]", "null", '{"disks": "x"}', '{"disks": [5, null]}'])
def test_bad_file_does_not_break_the_report(host, raw):
    found, _ = lines(host, raw=raw)
    assert found


def test_model_name_is_escaped_on_the_page(host, app, signed_in):
    bad = sata(model="<script>alert(1)</script>")
    (host.data / "smart-status.json").write_text(json.dumps({"checked": stamp(), "disks": [bad]}))
    point_at(app, host)
    app.config["HOST_SMART_FILE"] = str(host.data / "smart-status.json")
    page = signed_in.get("/host").get_data(as_text=True)
    assert "<script>alert(1)</script>" not in page
    assert "&lt;script&gt;" in page


# --- the collector script -----------------------------------------------------------

FAKE = """#!/bin/sh
# a pretend smartctl
case "$*" in
  *--scan*) cat "$FAKE_DIR/scan.json" ;;
  *) echo "$*" >> "$FAKE_DIR/calls"; cat "$FAKE_DIR/disk.json"; exit 4 ;;
esac
"""


@pytest.fixture
def collector(tmp_path):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    fake = bindir / "smartctl"
    fake.write_text(FAKE)
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    fake_dir = tmp_path / "fake"
    fake_dir.mkdir()
    out = tmp_path / "out" / "smart-status.json"

    def run(scan, disk=None, missing=False):
        (fake_dir / "scan.json").write_text(json.dumps(scan))
        (fake_dir / "disk.json").write_text(json.dumps(disk or sata()))
        env = {
            "PATH": "/usr/bin:/bin",
            "SMART_SMARTCTL": str(fake),
            "FAKE_DIR": str(fake_dir),
            "SMART_OUT": str(out),
            "SMART_GROUP": "",
        }
        if missing:
            env["SMART_SMARTCTL"] = str(tmp_path / "nowhere/smartctl")
        done = subprocess.run(
            [sys.executable, str(SCRIPT)], env=env, capture_output=True, text=True, check=False
        )
        return done, out, fake_dir

    return run


def test_collector_writes_the_file(collector):
    done, out, fake_dir = collector({"devices": [{"name": "/dev/sda", "type": "sat"}]})
    assert done.returncode == 0, done.stderr
    data = json.loads(out.read_text())
    assert len(data["disks"]) == 1 and data["disks"][0]["model_name"] == "Samsung SSD 870"
    assert smart.checked_at(data) is not None
    assert "-d sat" in (fake_dir / "calls").read_text()
    assert stat.S_IMODE(os.stat(out).st_mode) == 0o640
    assert not out.with_name(out.name + ".tmp").exists()


def test_non_zero_smartctl_exit_is_normal(collector):
    done, out, _ = collector({"devices": [{"name": "/dev/sda", "type": "sat"}]})
    assert done.returncode == 0
    assert json.loads(out.read_text())["disks"]


def test_bad_device_names_are_ignored(collector):
    scan = {
        "devices": [
            {"name": "/dev/sda; rm -rf /", "type": "sat"},
            {"name": "sda", "type": "sat"},
            {"name": "/dev/../etc/passwd x", "type": "sat"},
            {"name": 5},
            "junk",
            {"name": "/dev/sdb", "type": "sat; reboot"},
        ]
    }
    done, out, fake_dir = collector(scan)
    assert done.returncode == 0, done.stderr
    calls = (fake_dir / "calls").read_text().splitlines()
    assert len(calls) == 1 and calls[0].endswith("/dev/sdb") and "reboot" not in calls[0]


def test_missing_smartctl_is_recorded(collector):
    done, out, _ = collector({"devices": []}, missing=True)
    assert done.returncode == 0
    data = json.loads(out.read_text())
    assert data["disks"] == [] and "not installed" in data["error"]


def test_unusable_scan_gives_no_disks(collector, tmp_path):
    done, out, fake_dir = collector({"devices": "nope"})
    assert json.loads(out.read_text())["disks"] == []


def test_collector_output_is_read_by_the_app(collector, host):
    done, out, _ = collector({"devices": [{"name": "/dev/sda", "type": "sat"}]}, sata(passed=False))
    src = dataclasses.replace(host.src, smart_file=out)
    found = next(
        s for s in hoststatus.collect(src, quick=True).sections if s.title == "Disk health"
    ).lines
    assert found[0].level == ERROR


# --- the units ------------------------------------------------------------------------


def test_service_unit():
    text = (ROOT / "deploy/repair-tracker-smart.service").read_text()
    assert "Type=oneshot" in text
    assert "ExecStart=/usr/bin/python3 /opt/repair-tracker/bin/smart-check.py" in text
    for line in (
        "NoNewPrivileges=true",
        "ProtectSystem=strict",
        "ReadWritePaths=/var/lib/repair-tracker",
    ):
        assert line in text
    assert "User=" not in text  # it has to be root


def test_timer_unit():
    text = (ROOT / "deploy/repair-tracker-smart.timer").read_text()
    assert "OnBootSec=" in text and "OnUnitActiveSec=1d" in text
    assert "Unit=repair-tracker-smart.service" in text
    assert "WantedBy=timers.target" in text


def test_script_is_executable():
    assert os.access(SCRIPT, os.X_OK)
