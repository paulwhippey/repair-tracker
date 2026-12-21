"""What the disks' own health reports (SMART) mean.

A small program run as root (deploy/smart-check.py) asks each disk and writes the answers to
smart-status.json in the data folder. This reads that file. The file holds whatever the disks
said, so none of it is trusted: a value that is missing or the wrong kind is skipped, never an
error, and nothing from it is used except as text to show or a number to compare.

The rules are deliberately few and plain:
- The disk saying it is failing is a problem.
- Any sector it has had to replace, could not read or is waiting to deal with is a warning,
  because a disk that starts doing that tends to do more.
- An NVMe disk that reports a critical warning is a problem, and one that has used nearly all
  of its rated life, is nearly out of spare cells or has had media errors is a warning.
"""

import json
from datetime import UTC, datetime
from pathlib import Path

FILE_NAME = "smart-status.json"
# A check older than this is itself worth a mention. The host is often off, and the check runs
# after each start, so a month without one means it has stopped running.
STALE_DAYS = 30
WEAR_WARN_PERCENT = 90

# ATA attribute numbers: reallocated, waiting to be reallocated, could not be corrected.
_ATA_WATCHED = {
    5: "reallocated sector",
    197: "sector waiting to be reallocated",
    198: "sector that could not be corrected",
}


def _int(value) -> int | None:
    """A whole number, or None. A bool is not a number here."""
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _text(value, limit: int = 80) -> str:
    return value.strip()[:limit] if isinstance(value, str) else ""


def _plural(count: int, word: str) -> str:
    return f"{count:,} {word}{'' if count == 1 else 's'}"


def load(path: Path) -> dict | None:
    """The file's contents, or None if it is not there or is not what is expected."""
    try:
        data = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def checked_at(data: dict) -> datetime | None:
    try:
        return datetime.strptime(data["checked"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except (KeyError, TypeError, ValueError):
        return None


def judge(disk) -> tuple[str, str, str, str]:
    """Look at one disk's answer. Returns (name, level, value, detail), with level one of
    "ok", "warn" or "error"."""
    disk = disk if isinstance(disk, dict) else {}
    device = disk.get("device") if isinstance(disk.get("device"), dict) else {}
    model = _text(disk.get("model_name")) or _text(disk.get("model_family"))
    path = _text(device.get("name"), 40)
    name = f"{model} ({path})" if model and path else model or path or "A disk"

    if _text(disk.get("error")):
        return name, "ok", "No answer", _text(disk["error"], 120)

    problems: list[str] = []
    level = "ok"

    status = disk.get("smart_status") if isinstance(disk.get("smart_status"), dict) else {}
    if status.get("passed") is False:
        level = "error"
        problems.append("the disk says it is failing")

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
