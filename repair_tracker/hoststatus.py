"""Reads how the host is doing: disk, memory, load, temperature, updates and backups.
Read-only and nothing to do with the web. Missing files give "not available", not errors.
"""

import json
import os
import re
import shutil
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from . import backup, smart

OK, INFO, WARN, ERROR = "ok", "info", "warn", "error"
LEVEL_WORDS = {OK: "OK", INFO: "", WARN: "Warning", ERROR: "Problem"}

# Memory counts as low when this share or less of it is available.
MEMORY_WARN_PERCENT = 10
MEMORY_ERROR_PERCENT = 5
# Degrees Celsius.
TEMPERATURE_WARN = 80
TEMPERATURE_ERROR = 95


@dataclass(frozen=True)
class Sources:
    """Where to read host data from. Defaults are the real host; tests use sample files."""

    data_dir: Path
    upload_dir: Path
    database: Path
    backup_status_file: Path
    backup_stale_days: int = 30
    disk_warn: int = 85
    disk_error: int = 95
    proc: Path = Path("/proc")
    sys: Path = Path("/sys")
    run: Path = Path("/run")
    update_notifier: Path = Path("/var/lib/update-notifier")
    os_release: Path = Path("/etc/os-release")
    # Where the disk health check leaves its answers. None means the data folder's own file.
    smart_file: Path | None = None

    @property
    def smart_path(self) -> Path:
        """Return the disk health file: the configured one, or the data folder's own."""
        return self.smart_file or self.data_dir / smart.FILE_NAME

    @classmethod
    def from_config(cls, config) -> "Sources":
        """Build from the Flask app config. Missing settings keep their defaults."""
        defaults = {
            "proc": "HOST_PROC_DIR",
            "sys": "HOST_SYS_DIR",
            "run": "HOST_RUN_DIR",
            "update_notifier": "HOST_UPDATE_NOTIFIER_DIR",
            "os_release": "HOST_OS_RELEASE",
            "smart_file": "HOST_SMART_FILE",
        }
        extra = {name: Path(config[key]) for name, key in defaults.items() if config.get(key)}
        return cls(
            data_dir=Path(config["DATABASE"]).parent,
            upload_dir=Path(config["UPLOAD_DIR"]),
            database=Path(config["DATABASE"]),
            backup_status_file=Path(config["BACKUP_STATUS_FILE"]),
            backup_stale_days=config["BACKUP_STALE_DAYS"],
            disk_warn=config.get("HOST_DISK_WARN_PERCENT", 85),
            disk_error=config.get("HOST_DISK_ERROR_PERCENT", 95),
            **extra,
        )


@dataclass(frozen=True)
class Line:
    """One row on the Host page: label, value, level and optional detail."""

    label: str
    value: str
    level: str = INFO
    detail: str = ""
    # Whether a problem on this line goes in the banner at the top of every page.
    banner: bool = True

    @property
    def word(self) -> str:
        """Return the level as a word, such as "Warning". Empty for plain information."""
        return LEVEL_WORDS[self.level]


@dataclass(frozen=True)
class Section:
    """A titled group of lines on the Host page."""

    title: str
    lines: list[Line] = field(default_factory=list)


@dataclass(frozen=True)
class Report:
    """Everything the Host page shows: when it was read, and its sections."""

    collected_at: str
    sections: list[Section]

    def problems(self, banner_only: bool = False) -> list[Line]:
        """Return every line at warning or problem level."""
        return [
            line
            for section in self.sections
            for line in section.lines
            if line.level in (WARN, ERROR) and (line.banner or not banner_only)
        ]


# --- formatting -----------------------------------------------------------------------


def human_bytes(count: float) -> str:
    """Show a byte count in words, e.g. 12345678 as '11.8 MB'."""
    size = float(count)
    if size < 1024:
        return f"{int(size)} B"
    for unit in ("KB", "MB", "GB"):
        size /= 1024
        if size < 1024 or unit == "GB":
            return f"{size:.1f} {unit}"
    raise AssertionError("not reached")


def human_duration(seconds: float) -> str:
    """Show seconds as words, e.g. '3 days, 4 hours' or 'under a minute'."""
    minutes = int(seconds // 60)
    days, minutes = divmod(minutes, 60 * 24)
    hours, minutes = divmod(minutes, 60)

    def unit(number: int, word: str) -> str:
        return f"{number} {word}{'' if number == 1 else 's'}"

    if days:
        return ", ".join([unit(days, "day"), unit(hours, "hour")])
    if hours:
        return ", ".join([unit(hours, "hour"), unit(minutes, "minute")])
    return unit(minutes, "minute") if minutes else "under a minute"


def _percent(part: float, whole: float) -> int:
    """Return `part` as a whole-number percentage of `whole`, or 0 if `whole` is 0."""
    return round(100 * part / whole) if whole else 0


# --- parsers: text in, numbers out ----------------------------------------------------


def parse_meminfo(text: str) -> dict[str, int]:
    """Read /proc/meminfo text into {name: kilobytes}."""
    found = {}
    for line in text.splitlines():
        match = re.match(r"^(\w+):\s+(\d+)", line)
        if match:
            found[match.group(1)] = int(match.group(2))
    return found


def parse_uptime(text: str) -> float | None:
    """Read /proc/uptime text as seconds since start, or None if unreadable."""
    try:
        return float(text.split()[0])
    except (IndexError, ValueError):
        return None


def parse_loadavg(text: str) -> tuple[float, float, float] | None:
    """Read /proc/loadavg text as the 1, 5 and 15 minute loads, or None if unreadable."""
    try:
        one, five, fifteen = (float(part) for part in text.split()[:3])
    except ValueError:
        return None
    return one, five, fifteen


def parse_updates(text: str) -> tuple[int, int] | None:
    """Read the updates file as (updates available, how many are security), or None."""
    pending = re.search(r"^(\d+) updates? can be applied", text, re.MULTILINE)
    if pending is None:
        return None
    security = re.search(r"^(\d+) of these updates?", text, re.MULTILINE)
    return int(pending.group(1)), int(security.group(1)) if security else 0


def parse_os_release(text: str) -> str | None:
    """Read PRETTY_NAME from os-release, e.g. "Ubuntu 24.04 LTS", or None."""
    match = re.search(r'^PRETTY_NAME="?([^"\n]+)"?', text, re.MULTILINE)
    return match.group(1) if match else None


# --- readers: look at the host --------------------------------------------------------


def _read(path: Path) -> str | None:
    """Return a file's text, or None if it cannot be read."""
    try:
        return path.read_text(errors="replace")
    except OSError:
        return None


def read_temperatures(sys_dir: Path) -> list[tuple[str, float]]:
    """Read the thermal zones as (name, degrees Celsius), hottest first."""
    found = []
    for zone in sorted((sys_dir / "class" / "thermal").glob("thermal_zone*")):
        reading = _read(zone / "temp")
        try:
            # The kernel reports thousandths of a degree.
            degrees = int((reading or "").strip()) / 1000
        except ValueError:
            continue
        found.append(((_read(zone / "type") or zone.name).strip(), degrees))
    return sorted(found, key=lambda zone: zone[1], reverse=True)


def disk_usage(path: Path) -> tuple[int, int, int] | None:
    """Return (total, used, free) bytes for the disk holding `path`, or None if unreadable."""
    try:
        total, used, free = shutil.disk_usage(path)
        return total, used, free
    except OSError:
        return None


def folder_size(path: Path) -> tuple[int, int]:
    """Return (bytes, file count) under a folder. Unreadable items count as nothing."""
    total = files = 0
    stack = [path]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    try:
                        # Links are not followed, so a loop of links cannot run for ever.
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(Path(entry.path))
                        elif entry.is_file(follow_symlinks=False):
                            total += entry.stat(follow_symlinks=False).st_size
                            files += 1
                    except OSError:
                        continue
        except OSError:
            continue
    return total, files


def level_for_percent(percent: int, warn: int, error: int) -> str:
    """Return "error" at or above `error`, "warn" at or above `warn`, else "ok"."""
    if percent >= error:
        return ERROR
    return WARN if percent >= warn else OK


# --- the lines ------------------------------------------------------------------------


def _disk_line(label: str, path: Path, sources: Sources, detail: str = "") -> Line:
    """Build the line showing how full the disk holding `path` is."""
    usage = disk_usage(path)
    if usage is None:
        return Line(label, "Not available", INFO, detail="Could not read the disk.")
    total, used, free = usage
    percent = _percent(used, used + free)
    level = level_for_percent(percent, sources.disk_warn, sources.disk_error)
    value = f"{percent}% used, {human_bytes(free)} free of {human_bytes(total)}"
    return Line(label, value, level, detail)


def _same_disk(first: Path, second: Path) -> bool:
    """Return True if both paths are on the same disk. False if either is unreadable."""
    try:
        return os.stat(first).st_dev == os.stat(second).st_dev
    except OSError:
        return False


def _disk_lines(sources: Sources, backup_dir: Path | None) -> list[Line]:
    """Build the disk lines, noting when backups share a disk with the data."""
    if backup_dir is None or not backup_dir.exists():
        return [_disk_line("Disk holding the data", sources.data_dir, sources)]
    if _same_disk(sources.data_dir, backup_dir):
        return [
            _disk_line("Disk holding the data and backups", sources.data_dir, sources),
            Line(
                "Backups are on the same disk as the data",
                "Yes",
                INFO,
                "If this disk fails, the backups go with it. Copy the backup folder elsewhere "
                "now and then.",
            ),
        ]
    return [
        _disk_line("Disk holding the data", sources.data_dir, sources),
        _disk_line("Disk holding the backups", backup_dir, sources),
    ]


def _memory_lines(sources: Sources) -> list[Line]:
    """Build the memory and swap lines. Memory is flagged when little is free."""
    text = _read(sources.proc / "meminfo")
    info = parse_meminfo(text) if text else {}
    total, available = info.get("MemTotal"), info.get("MemAvailable")
    if not total or available is None:
        return [Line("Memory", "Not available", INFO)]
    # /proc/meminfo is in kilobytes; multiply by 1024 for bytes.
    percent = _percent(available, total)
    level = (
        ERROR if percent <= MEMORY_ERROR_PERCENT else WARN if percent <= MEMORY_WARN_PERCENT else OK
    )
    lines = [
        Line(
            "Memory",
            f"{human_bytes(available * 1024)} available of {human_bytes(total * 1024)} "
            f"({percent}%)",
            level,
        )
    ]
    swap_total, swap_free = info.get("SwapTotal", 0), info.get("SwapFree", 0)
    if swap_total:
        used = human_bytes((swap_total - swap_free) * 1024)
        lines.append(Line("Swap", f"{used} used of {human_bytes(swap_total * 1024)}", INFO))
    else:
        lines.append(Line("Swap", "None", INFO))
    return lines


def _load_line(sources: Sources) -> Line:
    """Build the line showing the load averages."""
    text = _read(sources.proc / "loadavg")
    load = parse_loadavg(text) if text else None
    if load is None:
        return Line("Load", "Not available", INFO)
    cpus = os.cpu_count() or 1
    one, five, fifteen = load
    return Line(
        "Load",
        f"{one:.2f}, {five:.2f}, {fifteen:.2f}",
        INFO,
        f"Averages over 1, 5 and 15 minutes, on {cpus} processor{'' if cpus == 1 else 's'}. "
        "A steady figure above the number of processors means the host is busy.",
    )


def _uptime_line(sources: Sources) -> Line:
    """Build the line showing how long the host has been running."""
    text = _read(sources.proc / "uptime")
    seconds = parse_uptime(text) if text else None
    if seconds is None:
        return Line("Up for", "Not available", INFO)
    return Line("Up for", human_duration(seconds), INFO)


def _temperature_line(sources: Sources) -> Line:
    """Build the line for the hottest sensor, flagged when too hot."""
    zones = read_temperatures(sources.sys)
    if not zones:
        return Line("Temperature", "Not available", INFO)
    name, degrees = zones[0]
    level = ERROR if degrees >= TEMPERATURE_ERROR else WARN if degrees >= TEMPERATURE_WARN else OK
    return Line("Temperature", f"{degrees:.0f} \u00b0C", level, f"The hottest sensor ({name}).")


def _update_lines(sources: Sources) -> list[Line]:
    """Build the lines for a pending restart and waiting updates."""
    lines = []
    needs_reboot = (sources.run / "reboot-required").exists()
    lines.append(
        Line(
            "Restart needed",
            "Yes" if needs_reboot else "No",
            WARN if needs_reboot else OK,
            "An update has been installed that takes effect after a restart."
            if needs_reboot
            else "",
        )
    )
    path = sources.update_notifier / "updates-available"
    text = _read(path)
    counts = parse_updates(text) if text else None
    if counts is None:
        lines.append(Line("Updates waiting", "Not available", INFO))
    else:
        pending, security = counts
        try:
            stamp = datetime.fromtimestamp(path.stat().st_mtime, UTC).strftime("%d %b %Y")
            detail = f"As Ubuntu last checked, on {stamp}. Security updates install by themselves."
        except OSError:
            detail = "Security updates install by themselves."
        lines.append(
            Line("Updates waiting", f"{pending}, of which {security} security", INFO, detail)
        )
    return lines


def _backup_lines(sources: Sources, dest: Path | None, quick: bool) -> list[Line]:
    """Build the lines for the last backup and the backup folder.
    `dest` is the backup folder or None. `quick` skips measuring it, which is slow.
    """
    lines = []
    message = backup.banner_message(sources.backup_status_file, sources.backup_stale_days)
    try:
        status = json.loads(sources.backup_status_file.read_text())
        when = datetime.strptime(status["when"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
        text = f"{when.strftime('%d %b %Y, %H:%M')} UTC: {status.get('message', '')}"
    except (OSError, ValueError, KeyError, TypeError):
        text = "No backup status has been written yet."
    # Backups have their own banner, so not repeated in the host one.
    lines.append(Line("Last backup", text, ERROR if message else OK, message or "", banner=False))
    if dest is None:
        lines.append(Line("Backup folder", "Not known until the next backup", INFO))
        return lines
    if not dest.exists():
        lines.append(
            Line("Backup folder", "Not found", WARN, f"{dest} does not exist.", banner=False)
        )
        return lines
    generations = backup.list_generations(dest)
    lines.append(Line("Backups kept", str(len(generations)), INFO, f"In {dest / backup.ROOT_NAME}"))
    if not quick:
        size, files = folder_size(dest / backup.ROOT_NAME)
        lines.append(Line("Backup folder size", f"{human_bytes(size)} in {files} files", INFO))
    return lines


def _smart_lines(sources: Sources, now: datetime) -> list[Line]:
    """Build one line per disk, from the last disk health check (not a fresh one)."""
    data = smart.load(sources.smart_path)
    if data is None:
        return [
            Line(
                "Disk health",
                "Not checked yet",
                INFO,
                "The check runs a few minutes after the host starts. See the install guide.",
            )
        ]
    when = smart.checked_at(data)
    if isinstance(data.get("error"), str) and data["error"].strip():
        return [Line("Disk health", "Not available", INFO, data["error"].strip()[:120])]
    disks = data.get("disks") if isinstance(data.get("disks"), list) else []
    if not disks:
        return [
            Line(
                "Disk health",
                "No disk reported",
                INFO,
                "None of this host's disks gave health figures. A virtual machine often does not.",
            )
        ]
    lines = []
    for disk in disks:
        name, level, value, detail = smart.judge(disk)
        lines.append(Line(f"Health of {name}", value, level, detail))
    if when is not None and (now - when).days >= smart.STALE_DAYS:
        lines.append(
            Line(
                "Disk health last checked",
                f"{(now - when).days} days ago",
                WARN,
                "The check normally runs after each start. Is it switched on?",
            )
        )
    return lines


def _data_lines(sources: Sources) -> list[Line]:
    """Build the lines for the size of the database, photos and documents."""
    try:
        database = human_bytes(sources.database.stat().st_size)
    except OSError:
        database = "Not available"
    size, files = folder_size(sources.upload_dir)
    return [
        Line("Database", database, INFO),
        Line("Photos and documents", f"{human_bytes(size)} in {files} files", INFO),
    ]


# --- putting it together --------------------------------------------------------------


def collect(sources: Sources, quick: bool = False, now: datetime | None = None) -> Report:
    """Gather the host report. quick=True skips the slow folder sizes, for the banner."""
    dest_text = backup.read_dest(sources.data_dir)
    dest = Path(dest_text) if dest_text else None

    host = [
        _uptime_line(sources),
        *_memory_lines(sources),
        _load_line(sources),
        _temperature_line(sources),
    ]
    release = _read(sources.os_release)
    name = parse_os_release(release) if release else None
    if name and not quick:
        host.insert(0, Line("System", name, INFO))

    sections = [
        Section("Disk", _disk_lines(sources, dest)),
        Section("Host", host),
        Section("Updates", [] if quick else _update_lines(sources)),
        Section("Backups", _backup_lines(sources, dest, quick)),
        Section("Disk health", _smart_lines(sources, now or datetime.now(UTC))),
    ]
    if quick:
        # The banner only needs the restart notice from the updates section.
        needs_reboot = (sources.run / "reboot-required").exists()
        sections[2] = Section(
            "Updates",
            [
                Line(
                    "Restart needed",
                    "Yes" if needs_reboot else "No",
                    WARN if needs_reboot else OK,
                )
            ],
        )
    else:
        sections.append(Section("Data", _data_lines(sources)))
    stamp = (now or datetime.now(UTC)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return Report(stamp, sections)


def banner_text(report: Report) -> tuple[str, str] | None:
    """Return (warning text, level) for the banner, or None if all is well."""
    problems = report.problems(banner_only=True)
    if not problems:
        return None
    level = ERROR if any(line.level == ERROR for line in problems) else WARN
    parts = []
    for line in problems:
        if line.label.startswith("Disk"):
            parts.append(f"{line.label.lower()} is {line.value.split('%')[0]}% full")
        elif line.label == "Memory":
            parts.append("memory is running low")
        elif line.label == "Temperature":
            parts.append(f"the host is running hot ({line.value})")
        elif line.label == "Restart needed":
            parts.append("a restart is needed to finish an update")
        else:
            parts.append(f"{line.label.lower()}: {line.value}")
    return "The host needs attention: " + "; ".join(parts) + ".", level
