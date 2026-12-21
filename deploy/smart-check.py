#!/usr/bin/env python3
"""Ask each disk about its health with smartctl and write the answers to one file.
Runs as root and only saves the answers. The web app reads the file and judges them.
Usage: smart-check.py (writes /var/lib/repair-tracker/smart-status.json).
SMART_OUT and SMART_GROUP change the file and its group, for tests.
"""

import grp
import json
import os
import re
import subprocess  # nosec B404: only ever runs smartctl, with no shell
import sys
from datetime import UTC, datetime
from pathlib import Path

OUT = Path(os.environ.get("SMART_OUT", "/var/lib/repair-tracker/smart-status.json"))
GROUP = os.environ.get("SMART_GROUP", "repairtracker")
# Absolute path: this runs as root and must not search PATH.
SMARTCTL = os.environ.get("SMART_SMARTCTL", "/usr/sbin/smartctl")
# Seconds to wait for one smartctl run.
TIMEOUT = 60
# Only device names and types matching these are passed to smartctl.
_DEVICE = re.compile(r"^/dev/[A-Za-z0-9/_-]{1,40}$")
_TYPE = re.compile(r"^[A-Za-z0-9,+_-]{1,30}$")


def smartctl(*args: str) -> dict:
    """Run smartctl and return its JSON output as a dict.
    Its exit status is non-zero for any warning, so it is not treated as a failure.
    """
    try:
        done = subprocess.run(
            [SMARTCTL, "-j", *args],  # nosec B603: fixed program, arguments checked in collect()
            capture_output=True,
            text=True,
            timeout=TIMEOUT,
            check=False,
        )
    except FileNotFoundError:
        raise  # collect() reports that smartmontools is missing
    except subprocess.TimeoutExpired:
        return {"error": "smartctl did not answer in time"}
    try:
        data = json.loads(done.stdout)
    except ValueError:
        return {"error": "smartctl gave no usable answer"}
    return data if isinstance(data, dict) else {"error": "smartctl gave no usable answer"}


def collect() -> dict:
    """Ask smartctl about every disk. Return the time checked and one answer per disk.
    Has an "error" entry if smartctl is not installed.
    """
    result: dict = {"checked": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), "disks": []}
    try:
        scan = smartctl("--scan")
    except FileNotFoundError:
        result["error"] = "smartmontools is not installed"
        return result
    for device in scan.get("devices", []) if isinstance(scan.get("devices"), list) else []:
        name = device.get("name") if isinstance(device, dict) else None
        kind = device.get("type") if isinstance(device, dict) else None
        if not isinstance(name, str) or not _DEVICE.match(name):
            continue
        # -H health verdict, -A attributes, -i model and serial number.
        args = ["-H", "-A", "-i"]
        if isinstance(kind, str) and _TYPE.match(kind):
            args += ["-d", kind]
        answer = smartctl(*args, name)
        answer.setdefault("device", {}).setdefault("name", name)
        result["disks"].append(answer)
    return result


def write(result: dict) -> None:
    """Write the result file in one step, so it is never half written."""
    OUT.parent.mkdir(parents=True, exist_ok=True)
    temp = OUT.with_name(OUT.name + ".tmp")
    # Write a temporary file, then swap it in.
    temp.write_text(json.dumps(result, indent=1))
    try:
        os.chown(temp, 0, grp.getgrnam(GROUP).gr_gid)
    except (KeyError, PermissionError):
        pass  # no such group, or not root: leave the owner alone
    os.chmod(temp, 0o640)
    os.replace(temp, OUT)


if __name__ == "__main__":
    write(collect())
    print(f"Wrote {OUT}")
    sys.exit(0)
