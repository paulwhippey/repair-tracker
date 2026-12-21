"""Reads the disk health file (SMART) and decides if each disk is OK, a warning or a problem.

The file is written by deploy/smart-check.py, which runs as root. Its contents are not trusted.
"""

import json
from datetime import UTC, datetime
from pathlib import Path

FILE_NAME = "smart-status.json"
# Warn if the last check is older than this many days.
STALE_DAYS = 30
# Warn when an NVMe disk has used this much of its rated life.
WEAR_WARN_PERCENT = 90

# SATA attributes that mean bad sectors. Any count above zero is a warning.
_ATA_WATCHED = {
    5: "reallocated sector",
    197: "sector waiting to be reallocated",
    198: "sector that could not be corrected",
}


def _int(value) -> int | None:
    """Return the value if it is a whole number, otherwise None."""
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _text(value, limit: int = 80) -> str:
    """Return the value as trimmed text, cut to `limit` characters, or "" if it is not text."""
    return value.strip()[:limit] if isinstance(value, str) else ""


def _plural(count: int, word: str) -> str:
    """Return a count with its noun, e.g. "1 media error" or "2 media errors"."""
    return f"{count:,} {word}{'' if count == 1 else 's'}"


def load(path: Path) -> dict | None:
    """Read the health file. Return its contents, or None if missing or unreadable."""
    try:
        data = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def checked_at(data: dict) -> datetime | None:
    """Return when the check ran (UTC), or None if the time is missing or invalid."""
    try:
        return datetime.strptime(data["checked"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except (KeyError, TypeError, ValueError):
        return None


def judge(disk) -> tuple[str, str, str, str]:
    """Decide how healthy one disk is, from its entry in the health file.

    Returns (name, level, summary, detail). Level is "ok", "warn" or "error".
    Example: ("Samsung SSD 870 (/dev/sda)", "warn", "Check: 3 reallocated sectors", "")
    """
    disk = disk if isinstance(disk, dict) else {}
    device = disk.get("device") if isinstance(disk.get("device"), dict) else {}
    model = _text(disk.get("model_name")) or _text(disk.get("model_family"))
    path = _text(device.get("name"), 40)
    name = f"{model} ({path})" if model and path else model or path or "A disk"

    if _text(disk.get("error")):
        # The disk did not answer. Not a disk fault, so not a warning.
        return name, "ok", "No answer", _text(disk["error"], 120)

    problems: list[str] = []
    level = "ok"

    # Every disk type: the disk's own pass/fail verdict.
    status = disk.get("smart_status") if isinstance(disk.get("smart_status"), dict) else {}
    if status.get("passed") is False:
        level = "error"
        problems.append("the disk says it is failing")

    # SATA disks: count bad sectors.
    ata = disk.get("ata_smart_attributes")
    table = ata.get("table") if isinstance(ata, dict) else None
    for row in table if isinstance(table, list) else []:
        if not isinstance(row, dict):
            continue
        attribute = _int(row.get("id"))
        raw = row.get("raw") if isinstance(row.get("raw"), dict) else {}
        count = _int(raw.get("value"))
        if attribute in _ATA_WATCHED and count:
            if level == "ok":
                level = "warn"
            problems.append(_plural(count, _ATA_WATCHED[attribute]))

    # NVMe disks: critical warning, wear, spare cells and media errors.
    nvme = disk.get("nvme_smart_health_information_log")
    if isinstance(nvme, dict):
        if _int(nvme.get("critical_warning")):
            level = "error"
            problems.append("the disk reports a critical warning")
        used = _int(nvme.get("percentage_used"))
        if used is not None and used >= WEAR_WARN_PERCENT:
            level = "warn" if level == "ok" else level
            problems.append(f"{used}% of its rated life used")
        spare, floor = (
            _int(nvme.get("available_spare")),
            _int(nvme.get("available_spare_threshold")),
        )
        if spare is not None and floor is not None and spare < floor:
            level = "warn" if level == "ok" else level
            problems.append("its spare cells are running out")
        errors = _int(nvme.get("media_errors"))
        if errors:
            level = "warn" if level == "ok" else level
            problems.append(_plural(errors, "media error"))

    hours = disk.get("power_on_time")
    hours = _int(hours.get("hours")) if isinstance(hours, dict) else None
    if problems:
        value = ("Failing: " if level == "error" else "Check: ") + ", ".join(problems)
    else:
        value = "Healthy"
    detail = f"{hours:,} hours powered on." if hours is not None else ""
    return name, level, value, detail
