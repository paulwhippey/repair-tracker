"""A snapshot of how the host is doing: disk, memory, load, temperature, updates and backups.

Nothing here knows about the web. `collect` reads a few files under /proc, /sys and /run and
asks the disk for its sizes, and returns plain data that a page, the warning banner and a
command line tool all show. Every reader takes its folder from `Sources`, and the parsers take
text, so tests can feed in sample files. A reader that cannot find its file (on a Mac, where
there is no /proc) returns nothing, and the page says "not available" for that line.

It needs no special permissions, so it runs inside the app's sandbox. Reading is all it does.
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
    """Where to look. The defaults are the real host. Tests point them at sample files."""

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
        return self.smart_file or self.data_dir / smart.FILE_NAME

    @classmethod
    def from_config(cls, config) -> "Sources":
        """Build from a Flask app's config. Settings that are not given keep the defaults."""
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
    label: str
    value: str
    level: str = INFO
    detail: str = ""
    # Whether a problem on this line goes in the banner at the top of every page.
    banner: bool = True

    @property
    def word(self) -> str:
        return LEVEL_WORDS[self.level]


@dataclass(frozen=True)
class Section:
    title: str
    lines: list[Line] = field(default_factory=list)


@dataclass(frozen=True)
class Report:
    collected_at: str
    sections: list[Section]

    def problems(self, banner_only: bool = False) -> list[Line]:
        """Every line at warning or problem level."""
        return [
            line
            for section in self.sections
            for line in section.lines
            if line.level in (WARN, ERROR) and (line.banner or not banner_only)
        ]


# --- formatting -----------------------------------------------------------------------


def human_bytes(count: float) -> str:
    """12345678 as '11.8 MB'. Units go up in steps of 1024."""
    size = float(count)
    if size < 1024:
        return f"{int(size)} B"
    for unit in ("KB", "MB", "GB"):
        size /= 1024
        if size < 1024 or unit == "GB":
            return f"{size:.1f} {unit}"
    raise AssertionError("not reached")


def human_duration(seconds: float) -> str:
    """'3 days, 4 hours', '2 hours, 5 minutes' or 'under a minute'."""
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
    return round(100 * part / whole) if whole else 0


# --- parsers: text in, numbers out ----------------------------------------------------


def parse_meminfo(text: str) -> dict[str, int]:
    """/proc/meminfo as {name: kilobytes}."""
    found = {}
    for line in text.splitlines():
        match = re.match(r"^(\w+):\s+(\d+)", line)
        if match:
            found[match.group(1)] = int(match.group(2))
    return found


def parse_uptime(text: str) -> float | None:
    try:
        return float(text.split()[0])
    except (IndexError, ValueError):
        return None


def parse_loadavg(text: str) -> tuple[float, float, float] | None:
    try:
        one, five, fifteen = (float(part) for part in text.split()[:3])
    except ValueError:
        return None
    return one, five, fifteen


def parse_updates(text: str) -> tuple[int, int] | None:
    """Ubuntu's updates-available file as (updates that can be applied, of which security)."""
    pending = re.search(r"^(\d+) updates? can be applied", text, re.MULTILINE)
    if pending is None:
        return None
    security = re.search(r"^(\d+) of these updates?", text, re.MULTILINE)
    return int(pending.group(1)), int(security.group(1)) if security else 0


def parse_os_release(text: str) -> str | None:
    match = re.search(r'^PRETTY_NAME="?([^"\n]+)"?', text, re.MULTILINE)
    return match.group(1) if match else None


# --- readers: look at the host --------------------------------------------------------


def _read(path: Path) -> str | None:
    try:
        return path.read_text(errors="replace")
    except OSError:
        return None


def read_temperatures(sys_dir: Path) -> list[tuple[str, float]]:
    """The thermal zones as (name, degrees Celsius), hottest first."""
    found = []
    for zone in sorted((sys_dir / "class" / "thermal").glob("thermal_zone*")):
        reading = _read(zone / "temp")
        try:
            degrees = int((reading or "").strip()) / 1000
        except ValueError:
            continue
        found.append(((_read(zone / "type") or zone.name).strip(), degrees))
    return sorted(found, key=lambda zone: zone[1], reverse=True)


def disk_usage(path: Path) -> tuple[int, int, int] | None:
    """(total, used, free) in bytes for the disk holding path, or None if it cannot be read.

    Used and free are the figures `df` shows, so used and free add up to the part of the disk
    a normal user can fill, and the percentage matches `df`.
    """
    try:
        total, used, free = shutil.disk_usage(path)
        return total, used, free
    except OSError:
        return None


def folder_size(path: Path) -> tuple[int, int]:
    """(bytes, files) under a folder. A folder or file that cannot be read counts as nothing."""
    total = files = 0
    stack = [path]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    try:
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
    if percent >= error:
        return ERROR
    return WARN if percent >= warn else OK


# --- the lines ------------------------------------------------------------------------


def _disk_line(label: str, path: Path, src: Sources, detail: str = "") -> Line:
    usage = disk_usage(path)
    if usage is None:
        return Line(label, "Not available", INFO, detail="Could not read the disk.")
    total, used, free = usage
    percent = _percent(used, used + free)
    level = level_for_percent(percent, src.disk_warn, src.disk_error)
    value = f"{percent}% used, {human_bytes(free)} free of {human_bytes(total)}"
    return Line(label, value, level, detail)


def _same_disk(a: Path, b: Path) -> bool:
    try:
        return os.stat(a).st_dev == os.stat(b).st_dev
    except OSError:
        return False


def _disk_lines(src: Sources, backup_dir: Path | None) -> list[Line]:
    if backup_dir is None or not backup_dir.exists():
        return [_disk_line("Disk holding the data", src.data_dir, src)]
    if _same_disk(src.data_dir, backup_dir):
        return [
            _disk_line("Disk holding the data and backups", src.data_dir, src),
            Line(
                "Backups are on the same disk as the data",
                "Yes",
                INFO,
                "If this disk fails, the backups go with it. Copy the backup folder elsewhere "
                "now and then.",
            ),
        ]
    return [
        _disk_line("Disk holding the data", src.data_dir, src),
        _disk_line("Disk holding the backups", backup_dir, src),
    ]


def _memory_lines(src: Sources) -> list[Line]:
    text = _read(src.proc / "meminfo")
    info = parse_meminfo(text) if text else {}
    total, available = info.get("MemTotal"), info.get("MemAvailable")
    if not total or available is None:
        return [Line("Memory", "Not available", INFO)]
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


def _load_line(src: Sources) -> Line:
    text = _read(src.proc / "loadavg")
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


def _uptime_line(src: Sources) -> Line:
    text = _read(src.proc / "uptime")
    seconds = parse_uptime(text) if text else None
    if seconds is None:
        return Line("Up for", "Not available", INFO)
    return Line("Up for", human_duration(seconds), INFO)


def _temperature_line(src: Sources) -> Line:
    zones = read_temperatures(src.sys)
    if not zones:
        return Line("Temperature", "Not available", INFO)
    name, degrees = zones[0]
    level = ERROR if degrees >= TEMPERATURE_ERROR else WARN if degrees >= TEMPERATURE_WARN else OK
    return Line("Temperature", f"{degrees:.0f} \u00b0C", level, f"The hottest sensor ({name}).")


def _update_lines(src: Sources) -> list[Line]:
    lines = []
    needs_reboot = (src.run / "reboot-required").exists()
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
    path = src.update_notifier / "updates-available"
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


def _backup_lines(src: Sources, dest: Path | None, quick: bool) -> list[Line]:
    lines = []
    message = backup.banner_message(src.backup_status_file, src.backup_stale_days)
    try:
        status = json.loads(src.backup_status_file.read_text())
        when = datetime.strptime(status["when"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
        text = f"{when.strftime('%d %b %Y, %H:%M')} UTC: {status.get('message', '')}"
    except (OSError, ValueError, KeyError, TypeError):
        text = "No backup status has been written yet."
    # The backup problem already has its own banner, so it is not repeated in the host one.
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


def _smart_lines(src: Sources, now: datetime) -> list[Line]:
    """One line for each disk the health check reported on. It is the health check's answer,
    from when it last ran, and not asked for now."""
    data = smart.load(src.smart_path)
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


def _data_lines(src: Sources) -> list[Line]:
    try:
        database = human_bytes(src.database.stat().st_size)
    except OSError:
        database = "Not available"
    size, files = folder_size(src.upload_dir)
    return [
        Line("Database", database, INFO),
        Line("Photos and documents", f"{human_bytes(size)} in {files} files", INFO),
    ]


# --- putting it together --------------------------------------------------------------


def collect(src: Sources, quick: bool = False, now: datetime | None = None) -> Report:
    """Gather the report. quick=True skips the slow parts (walking the photo and backup
    folders) for the banner that is worked out on every page."""
    dest_text = backup.read_dest(src.data_dir)
    dest = Path(dest_text) if dest_text else None

    host = [_uptime_line(src), *_memory_lines(src), _load_line(src), _temperature_line(src)]
    release = _read(src.os_release)
    name = parse_os_release(release) if release else None
    if name and not quick:
        host.insert(0, Line("System", name, INFO))

    sections = [
        Section("Disk", _disk_lines(src, dest)),
        Section("Host", host),
        Section("Updates", [] if quick else _update_lines(src)),
        Section("Backups", _backup_lines(src, dest, quick)),
        Section("Disk health", _smart_lines(src, now or datetime.now(UTC))),
    ]
    if quick:
        # The banner needs the restart notice and nothing else from the updates section.
        needs_reboot = (src.run / "reboot-required").exists()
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
        sections.append(Section("Data", _data_lines(src)))
    stamp = (now or datetime.now(UTC)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return Report(stamp, sections)


def banner_text(report: Report) -> tuple[str, str] | None:
    """The one-line warning for every page, and its level, or None if all is well."""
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
