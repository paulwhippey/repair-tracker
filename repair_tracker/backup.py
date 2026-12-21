"""Backs up to a folder on the local disk and restores from it.
Run as `python3 -m repair_tracker.backup <command>`. The scripts in deploy/ call it.
Layout under <dest>/repair-tracker: blobs/ holds each photo and PDF once (named by hash),
and generations/<timestamp>/ holds one backup: the database copy and manifest.json.
The latest result goes to backup-status.json, which the web app shows as a warning.
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

DB_NAME = "repair_tracker.db"
STATUS_NAME = "backup-status.json"
ROOT_NAME = "repair-tracker"
FORMAT = 1
# Exit code for a problem the tool understood and reported. 1 or 2 mean something unexpected.
EXIT_HANDLED_FAILURE = 3
STAMP = "%Y%m%dT%H%M%SZ"

# Folders under uploads/ and the file types each may hold. Copied from the web app so this
# file runs without it.
BLOB_FOLDERS = {"photos": {"jpg", "png", "webp"}, "documents": {"pdf"}}

_BLOB_NAME = re.compile(r"^([0-9a-f]{64})\.([a-z]{3,4})$")
_GENERATION_NAME = re.compile(r"^\d{8}T\d{6}Z$")


class BackupError(Exception):
    """A backup or restore stopped. The message is written for a person to read."""


# --- small helpers --------------------------------------------------------------------


def _now() -> datetime:
    """Return the current time in UTC."""
    return datetime.now(UTC)


def _iso(moment: datetime) -> str:
    """Format a time as the status and manifest files store it, e.g. 2026-12-11T13:00:00Z."""
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_file(path: Path) -> str:
    """Return a file's SHA-256 hash as hex, reading it in 1 MB pieces."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_json(path: Path, data: dict) -> None:
    """Write a JSON file so it is either complete or absent (write, then rename)."""
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps(data, indent=2))
    os.chmod(temp, 0o640)
    os.replace(temp, path)


# --- the status the web app shows -----------------------------------------------------


def read_dest(data_dir: Path) -> str | None:
    """Return the backup folder the status file records, or None."""
    try:
        value = json.loads((Path(data_dir) / STATUS_NAME).read_text()).get("dest")
    except (OSError, ValueError, AttributeError):
        return None
    return value if isinstance(value, str) and value else None


def write_status(
    data_dir: Path,
    succeeded: bool,
    message: str,
    now: datetime | None = None,
    dest: Path | None = None,
) -> None:
    """Record how the last backup or restore went, for the web app to show.
    succeeded is False for a failure, and also for a restore (it asks for a new backup).
    dest is the backup folder; if not given, the one already recorded is kept.
    """
    moment = now or _now()
    status = {"ok": succeeded, "when": _iso(moment), "message": message[:300]}
    folder = str(dest) if dest is not None else read_dest(data_dir)
    if folder:
        status["dest"] = folder
    _write_json(Path(data_dir) / STATUS_NAME, status)


def banner_message(path, stale_days: int = 30, now: datetime | None = None) -> str | None:
    """Return the warning to show, or None if all is well.
    A missing status file gives None: backups are not set up on this host.
    """
    path = Path(path)
    if not path.exists():
        return None
    try:
        status = json.loads(path.read_text())
        succeeded = bool(status["ok"])
        when = datetime.strptime(status["when"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
        message = str(status.get("message", ""))
    except (OSError, ValueError, KeyError, TypeError):
        return "The backup status file cannot be read. Check that backups are working."
    if not succeeded:
        return f"The last backup needs attention: {message}"
    age = (now or _now()) - when
    if age > timedelta(days=stale_days):
        return f"No backup has been made for {age.days} days."
    return None


# --- what there is to back up ---------------------------------------------------------


def list_blobs(data_dir: Path) -> list[tuple[str, str]]:
    """Return the photos and documents on this host as (folder, file name) pairs."""
    found = []
    # Only hash-named files of an allowed type are backed up. Stray files are ignored.
    for folder, extensions in BLOB_FOLDERS.items():
        directory = Path(data_dir) / "uploads" / folder
        if not directory.is_dir():
            continue
        for entry in sorted(directory.iterdir()):
            match = _BLOB_NAME.match(entry.name)
            if match and match.group(2) in extensions and entry.is_file():
                found.append((folder, entry.name))
    return found


def snapshot_db(source: Path, target: Path) -> None:
    """Copy the database with SQLite's backup, which is safe while the app runs.
    The copy is taken out of WAL mode (one file), then integrity checked.
    """
    source, target = Path(source), Path(target)
    if not source.exists():
        raise BackupError(f"The database was not found at {source}.")
    # The 30 second timeout lets the copy wait for the app's writes.
    origin = sqlite3.connect(str(source), timeout=30)
    copy = sqlite3.connect(str(target))
    try:
        origin.backup(copy)
        copy.execute("PRAGMA journal_mode = DELETE")
        integrity = copy.execute("PRAGMA integrity_check").fetchall()
        if integrity != [("ok",)]:
            raise BackupError("The copy of the database failed its integrity check.")
    finally:
        copy.close()
        origin.close()
    os.chmod(target, 0o640)


def _copy_blob(source: Path, target: Path, expected_sha256: str) -> None:
    """Copy a file, checking its hash. Raises ValueError if the content is damaged."""
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o750)
    file_descriptor, temp_name = tempfile.mkstemp(dir=target.parent, suffix=".tmp")
    digest = hashlib.sha256()
    try:
        with os.fdopen(file_descriptor, "wb") as target_file, open(source, "rb") as source_file:
            for chunk in iter(lambda: source_file.read(1024 * 1024), b""):
                digest.update(chunk)
                target_file.write(chunk)
        if digest.hexdigest() != expected_sha256:
            raise ValueError("damaged")
        os.chmod(temp_name, 0o640)
        # The rename is atomic, so the target is never half written.
        os.replace(temp_name, target)
    except BaseException:
        Path(temp_name).unlink(missing_ok=True)
        raise


# --- generations ----------------------------------------------------------------------


def _generations_dir(dest: Path) -> Path:
    """Return the folder that holds one sub-folder per backup."""
    return Path(dest) / ROOT_NAME / "generations"


def list_generations(dest: Path) -> list[str]:
    """Return the names of complete backups, oldest first."""
    directory = _generations_dir(dest)
    if not directory.is_dir():
        return []
    return sorted(
        entry.name
        for entry in directory.iterdir()
        if entry.is_dir() and _GENERATION_NAME.match(entry.name)
    )


def _resolve(dest: Path, generation: str) -> str:
    """Return a backup's name ("latest" is the newest). Raises BackupError if not found."""
    available = list_generations(dest)
    if generation == "latest":
        if not available:
            raise BackupError("There are no backups in the backup folder.")
        return available[-1]
    if generation not in available:
        listing = ", ".join(available) or "none"
        raise BackupError(f"There is no backup called {generation}. Available: {listing}.")
    return generation


def _read_manifest(generation_dir: Path) -> dict:
    """Read a backup's manifest. Raises BackupError if unreadable or of another format."""
    try:
        manifest = json.loads((generation_dir / "manifest.json").read_text())
    except (OSError, ValueError) as error:
        raise BackupError(f"The backup's manifest cannot be read: {error}") from None
    if manifest.get("format") != FORMAT:
        raise BackupError("The backup was made by a different version and cannot be read.")
    return manifest


def _check_blob_entry(entry) -> tuple[str, str]:
    """Check one manifest entry and return (folder, file name). The manifest is not trusted.
    Raises BackupError if the entry could point outside the expected folders or names.
    """
    try:
        folder, name = entry["folder"], entry["name"]
    except (KeyError, TypeError):
        raise BackupError("The manifest has a malformed file entry.") from None
    match = _BLOB_NAME.match(name) if isinstance(name, str) else None
    if folder not in BLOB_FOLDERS or match is None or match.group(2) not in BLOB_FOLDERS[folder]:
        raise BackupError(f"The manifest names a file that is not allowed: {name!r}.")
    return folder, name


def verify_generation(dest: Path, generation: str) -> list[str]:
    """Check a backup against its manifest. Return the problems found, empty if all is well."""
    root = Path(dest) / ROOT_NAME
    generation_dir = root / "generations" / generation
    problems: list[str] = []
    try:
        manifest = _read_manifest(generation_dir)
    except BackupError as error:
        return [str(error)]

    database = generation_dir / DB_NAME
    expected = manifest.get("db", {})
    if not database.is_file():
        problems.append("The database copy is missing.")
    elif sha256_file(database) != expected.get("sha256"):
        problems.append("The database copy does not match its checksum.")
    else:
        check = sqlite3.connect(f"file:{database}?mode=ro&immutable=1", uri=True)
        try:
            if check.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                problems.append("The database copy failed its integrity check.")
        except sqlite3.DatabaseError:
            problems.append("The database copy cannot be read.")
        finally:
            check.close()

    for entry in manifest.get("blobs", []):
        try:
            folder, name = _check_blob_entry(entry)
        except BackupError as error:
            problems.append(str(error))
            continue
        blob = root / "blobs" / folder / name
        if not blob.is_file():
            problems.append(f"The file {name} is missing.")
        elif sha256_file(blob) != _BLOB_NAME.match(name).group(1):
            problems.append(f"The file {name} is damaged.")
    return problems


def _prune(dest: Path, keep: int, now: datetime) -> list[str]:
    """Delete all but the newest `keep` backups, and old half-finished ones. Return the names."""
    removed = []
    for name in list_generations(dest)[:-keep]:
        shutil.rmtree(_generations_dir(dest) / name)
        removed.append(name)
    directory = _generations_dir(dest)
    if directory.is_dir():
        for entry in directory.glob(".tmp-*"):
            # Under a day old may still be in use by another run, so leave it.
            if now.timestamp() - entry.stat().st_mtime > 86400:
                shutil.rmtree(entry, ignore_errors=True)
    return removed


# --- running a backup -----------------------------------------------------------------


def run_backup(
    data_dir,
    dest,
    keep: int = 10,
    min_interval_hours: float = 6,
    force: bool = False,
    now: datetime | None = None,
    record: bool = True,
) -> dict:
    """Make a backup and write the status file, whether it works or not.
    record=False skips the status file (for the second copy, see BACKUP_COPY_DIR).
    """
    data_dir, dest = Path(data_dir), Path(dest)
    moment = now or _now()
    try:
        result = _run_backup(data_dir, dest, keep, min_interval_hours, force, moment)
    except BackupError as error:
        if record:
            write_status(data_dir, False, str(error), moment, dest)
        raise
    # Record anything unexpected, then raise it as a BackupError.
    except Exception as error:  # a failed backup must always be flagged
        if record:
            write_status(
                data_dir, False, f"Unexpected error: {type(error).__name__}: {error}", moment, dest
            )
        raise BackupError(f"Unexpected error: {type(error).__name__}: {error}") from error
    if record:
        write_status(data_dir, result["problem"] is None, result["message"], moment, dest)
    return result


def _run_backup(data_dir, dest, keep, min_interval_hours, force, moment) -> dict:
    """Do the work of run_backup without the status file. Return the result dict.
    "skipped" is True if a recent backup exists. Raises BackupError for known problems.
    """
    if keep < 1:
        raise BackupError("Keep at least one backup.")
    if not dest.is_dir():
        raise BackupError(f"The backup folder {dest} does not exist.")
    root = dest / ROOT_NAME
    generations = root / "generations"
    generations.mkdir(parents=True, exist_ok=True, mode=0o750)

    existing = list_generations(dest)
    if existing and not force:
        last = datetime.strptime(existing[-1], STAMP).replace(tzinfo=UTC)
        age = moment - last
        if age < timedelta(hours=min_interval_hours):
            hours = max(0, int(age.total_seconds() // 3600))
            return {
                "skipped": True,
                "generation": existing[-1],
                "problem": None,
                "message": f"No new backup needed. The last one was {hours} hours ago.",
            }

    name = moment.strftime(STAMP)
    if name in existing:
        raise BackupError(f"A backup called {name} already exists.")
    # Build under a ".tmp-" name and rename at the end, so a half-made backup looks unfinished.
    building = generations / f".tmp-{name}"
    if building.exists():
        shutil.rmtree(building)
    building.mkdir(mode=0o750)

    try:
        snapshot_db(data_dir / DB_NAME, building / DB_NAME)
        db_entry = {
            "name": DB_NAME,
            "sha256": sha256_file(building / DB_NAME),
            "size": (building / DB_NAME).stat().st_size,
        }

        blobs, skipped, copied = [], [], 0
        for folder, filename in list_blobs(data_dir):
            source = data_dir / "uploads" / folder / filename
            target = root / "blobs" / folder / filename
            sha256 = _BLOB_NAME.match(filename).group(1)
            # Reuse a copy already in the backup folder if its size matches.
            if target.is_file() and target.stat().st_size == source.stat().st_size:
                blobs.append({"folder": folder, "name": filename, "size": target.stat().st_size})
                continue
            try:
                _copy_blob(source, target, sha256)
            except ValueError:
                # Content does not match its hash name: damaged.
                skipped.append({"folder": folder, "name": filename})
                continue
            copied += 1
            blobs.append({"folder": folder, "name": filename, "size": target.stat().st_size})

        _write_json(
            building / "manifest.json",
            {
                "format": FORMAT,
                "created": _iso(moment),
                "db": db_entry,
                "blobs": blobs,
                "skipped": skipped,
            },
        )
        os.rename(building, generations / name)
    except BaseException:
        shutil.rmtree(building, ignore_errors=True)
        raise

    removed = _prune(dest, keep, moment)
    problem = None
    message = f"Backed up as {name}: the database and {len(blobs)} files ({copied} new)."
    if skipped:
        names = ", ".join(entry["name"][:12] for entry in skipped[:3])
        problem = f"{len(skipped)} damaged file(s) were not copied: {names}"
        message = f"Backed up as {name}, but {problem}."
    return {
        "skipped": False,
        "generation": name,
        "copied": copied,
        "total_files": len(blobs),
        "damaged": skipped,
        "pruned": removed,
        "problem": problem,
        "message": message,
    }


# --- restoring ------------------------------------------------------------------------


def restore(data_dir, source_dir, generation: str = "latest", now: datetime | None = None) -> dict:
    """Restore a backup into data_dir from the backup folder source_dir.
    The backup is fully checked first. The old database is moved aside, not deleted.
    Returns the generation, files restored and where the old database was kept.
    """
    data_dir, source_dir = Path(data_dir), Path(source_dir)
    moment = now or _now()
    name = _resolve(source_dir, generation)
    problems = verify_generation(source_dir, name)
    if problems:
        shown = " ".join(problems[:5])
        raise BackupError(f"The backup {name} is damaged, so nothing was restored. {shown}")

    root = source_dir / ROOT_NAME
    manifest = _read_manifest(root / "generations" / name)
    data_dir.mkdir(parents=True, exist_ok=True, mode=0o750)

    aside = None
    live = data_dir / DB_NAME
    # The -wal and -shm files belong to the old database and would corrupt the new one.
    leftovers = [live, Path(str(live) + "-wal"), Path(str(live) + "-shm")]
    if any(path.exists() for path in leftovers):
        aside = data_dir / f"before-restore-{moment.strftime(STAMP)}"
        aside.mkdir(mode=0o750)
        for path in leftovers:
            if path.exists():
                shutil.move(str(path), str(aside / path.name))

    # Copy under a temporary name, then rename, so it is never half written.
    temp = data_dir / (DB_NAME + ".restoring")
    shutil.copyfile(root / "generations" / name / DB_NAME, temp)
    os.chmod(temp, 0o640)
    os.replace(temp, live)

    restored = 0
    for entry in manifest["blobs"]:
        folder, filename = _check_blob_entry(entry)
        source = root / "blobs" / folder / filename
        target = data_dir / "uploads" / folder / filename
        if target.is_file() and target.stat().st_size == source.stat().st_size:
            continue
        _copy_blob(source, target, _BLOB_NAME.match(filename).group(1))
        restored += 1

    # Deliberately a warning: restored data is older than the last backup.
    write_status(
        data_dir,
        False,
        f"Restored from backup {name}. Make a new backup soon.",
        moment,
    )
    return {"generation": name, "files_restored": restored, "kept_aside": aside}


# --- a safety copy before an upgrade --------------------------------------------------


def snapshot(data_dir, keep: int = 3, now: datetime | None = None) -> Path:
    """Copy the database into the data folder before an upgrade. Keeps the newest `keep`."""
    data_dir = Path(data_dir)
    moment = now or _now()
    directory = data_dir / "pre-upgrade"
    directory.mkdir(parents=True, exist_ok=True, mode=0o750)
    target = directory / f"{moment.strftime(STAMP)}.db"
    snapshot_db(data_dir / DB_NAME, target)
    for old_copy in sorted(directory.glob("*.db"))[:-keep]:
        old_copy.unlink()
    return target


# --- the command line -----------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    """Run the backup command line. Return 0 for success, 3 for a known failure."""
    parser = argparse.ArgumentParser(prog="python3 -m repair_tracker.backup")
    commands = parser.add_subparsers(dest="command", required=True)

    run = commands.add_parser("run", help="make a backup")
    run.add_argument("--data", required=True, help="the app's data folder")
    run.add_argument("--dest", required=True, help="the folder that holds the backups")
    run.add_argument("--keep", type=int, default=10)
    run.add_argument("--min-interval-hours", type=float, default=6)
    run.add_argument("--force", action="store_true", help="back up even if one was made recently")
    run.add_argument(
        "--no-status",
        action="store_true",
        help="do not write the status file the app shows (for the second copy)",
    )

    listing = commands.add_parser("list", help="list the backups")
    listing.add_argument("--dest", required=True)

    check = commands.add_parser("verify", help="check a backup against its checksums")
    check.add_argument("--dest", required=True)
    check.add_argument("--generation", default="latest")

    back = commands.add_parser("restore", help="restore a backup")
    back.add_argument("--data", required=True)
    back.add_argument("--src", required=True, help="the folder that holds the backups")
    back.add_argument("--generation", default="latest")

    snap = commands.add_parser("snapshot", help="copy the database before an upgrade")
    snap.add_argument("--data", required=True)
    snap.add_argument("--keep", type=int, default=3)

    status = commands.add_parser("status", help="record that a backup could not be made")
    status.add_argument("--data", required=True)
    status.add_argument("--fail", required=True, metavar="MESSAGE")

    args = parser.parse_args(argv)
    try:
        if args.command == "run":
            result = run_backup(
                args.data,
                args.dest,
                args.keep,
                args.min_interval_hours,
                args.force,
                record=not args.no_status,
            )
            print(result["message"])
        elif args.command == "list":
            for name in list_generations(Path(args.dest)):
                print(name)
        elif args.command == "verify":
            name = _resolve(Path(args.dest), args.generation)
            problems = verify_generation(Path(args.dest), name)
            if problems:
                print("\n".join(problems), file=sys.stderr)
                return EXIT_HANDLED_FAILURE
            print(f"Backup {name} is intact.")
        elif args.command == "restore":
            result = restore(args.data, args.src, args.generation)
            print(f"Restored backup {result['generation']} and {result['files_restored']} files.")
            if result["kept_aside"]:
                print(f"The database it replaced was kept in {result['kept_aside']}.")
        elif args.command == "snapshot":
            print(f"Saved {snapshot(args.data, args.keep)}")
        elif args.command == "status":
            write_status(Path(args.data), False, args.fail)
    except BackupError as error:
        print(f"Error: {error}", file=sys.stderr)
        return EXIT_HANDLED_FAILURE
    return 0


if __name__ == "__main__":
    sys.exit(main())
