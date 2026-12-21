#!/usr/bin/env python3
"""Ask each disk how it is, with smartctl, and write the answers to one file.

This runs as root, because reading a disk's health needs it, and it is kept as small as it can
be. It does nothing with the answers except put them in a file. The web app, which is not root,
reads the file and works out what it means. The file is readable by the app's group only.

    smart-check.py            write /var/lib/repair-tracker/smart-status.json

SMART_OUT and SMART_GROUP change the file and who may read it, for tests.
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
# An absolute path, because this runs as root and must not search PATH for the program.
SMARTCTL = os.environ.get("SMART_SMARTCTL", "/usr/sbin/smartctl")
TIMEOUT = 60
# What the scan may name. It comes from the kernel, but nothing odd is ever passed on.
_DEVICE = re.compile(r"^/dev/[A-Za-z0-9/_-]{1,40}$")
_TYPE = re.compile(r"^[A-Za-z0-9,+_-]{1,30}$")


def smartctl(*args: str) -> dict:
    """Run smartctl with JSON output and return what it printed. Its exit status is a set of
    flags that are non-zero for any warning, so it is not treated as a failure."""
    try:
        done = subprocess.run(
            [SMARTCTL, "-j", *args],  # nosec B603: fixed program, arguments checked in collect()
            capture_output=True,
            text=True,
            timeout=TIMEOUT,
            check=False,
        )
    except FileNotFoundError:
        raise
    except subprocess.TimeoutExpired:
        return {"error": "smartctl did not answer in time"}
    try:
        data = json.loads(done.stdout)
    except ValueError:
        return {"error": "smartctl gave no usable answer"}
    return data if isinstance(data, dict) else {"error": "smartctl gave no usable answer"}


def collect() -> dict:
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
        args = ["-H", "-A", "-i"]
        if isinstance(kind, str) and _TYPE.match(kind):
            args += ["-d", kind]
        answer = smartctl(*args, name)
        answer.setdefault("device", {}).setdefault("name", name)
        result["disks"].append(answer)
    return result


def write(result: dict) -> None:
    """Write the file so that it is all there or not there at all."""
    OUT.parent.mkdir(parents=True, exist_ok=True)
    temp = OUT.with_name(OUT.name + ".tmp")
    temp.write_text(json.dumps(result, indent=1))
    try:
        os.chown(temp, 0, grp.getgrnam(GROUP).gr_gid)
    except (KeyError, PermissionError):
        pass  # no such group here, or not root: leave the owner as it is
    os.chmod(temp, 0o640)
    os.replace(temp, OUT)


if __name__ == "__main__":
    write(collect())
    print(f"Wrote {OUT}")
    sys.exit(0)
