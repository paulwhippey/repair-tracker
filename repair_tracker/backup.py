"""Backups to a folder on the local disk, and restores from it.

This runs on its own, as `python3 -m repair_tracker.backup <command>`. It does not start the
web app and does not run migrations. The shell scripts in deploy/ make the backup folder
and then call this.

What a backup looks like in the backup folder, inside a folder called repair-tracker:

    blobs/photos/<sha256>.jpg      Every photo and PDF, kept once. They never change, because
    blobs/documents/<sha256>.pdf   each is named by the hash of its contents.
    generations/20261211T130000Z/  One folder per backup:
        repair_tracker.db            a consistent copy of the database
        manifest.json                what the backup holds, with checksums

A backup is built in a temporary folder and renamed when it is complete, so a power cut or a
failed disk write cannot leave something that looks finished but is not.

The status of the latest backup is written to backup-status.json in the data folder. The web
app reads it and shows a warning on every page when the last backup failed, or is long overdue.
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
# The exit code when the tool stopped on a problem it understands and has reported. Anything
# else (1 from a crash, 2 from a typing mistake) means something unexpected went wrong.
EXIT_HANDLED_FAILURE = 3
STAMP = "%Y%m%dT%H%M%SZ"

# The folders under uploads/ and the file types each may hold. This is the same list the web
# app uses, repeated here so that this file can run without it.
BLOB_FOLDERS = {"photos": {"jpg", "png", "webp"}, "documents": {"pdf"}}

_BLOB_NAME = re.compile(r"^([0-9a-f]{64})\.([a-z]{3,4})$")
_GENERATION_NAME = re.compile(r"^\d{8}T\d{6}Z$")


class BackupError(Exception):
    """Something stopped the backup or restore. The message is meant to be read by a person."""


# --- small helpers --------------------------------------------------------------------


def _now() -> datetime:
    return datetime.now(UTC)


def _iso(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_json(path: Path, data: dict) -> None:
    """Write a small file so that it is either all there or not there at all."""
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps(data, indent=2))
    os.chmod(temp, 0o640)
    os.replace(temp, path)


# --- the status the web app shows -----------------------------------------------------


def read_dest(data_dir: Path) -> str | None:
    """The backup folder the last backup was made in, as the status file records it."""
    try:
        value = json.loads((Path(data_dir) / STATUS_NAME).read_text()).get("dest")
    except (OSError, ValueError, AttributeError):
        return None
    return value if isinstance(value, str) and value else None


def write_status(
    data_dir: Path,
    ok: bool,
    message: str,
    now: datetime | None = None,
    dest: Path | None = None,
) -> None:
    """Record how the last backup or restore went, for the web app to show.

    dest is the backup folder, so that the host status page can report on its disk. When it is
    not given (a restore, or a failure before the folder is known) the one already recorded
    is kept.
    """
    moment = now or _now()
    status = {"ok": ok, "when": _iso(moment), "message": message[:300]}
    folder = str(dest) if dest is not None else read_dest(data_dir)
    if folder:
        status["dest"] = folder
    _write_json(Path(data_dir) / STATUS_NAME, status)


def banner_message(path, stale_days: int = 30, now: datetime | None = None) -> str | None:
    """The warning the web app should show, or None if all is well.

    A missing file shows nothing: it means this host has not been set up for backups, and the
    install script writes a "no backup yet" status so that a real install always has one.
    """
    path = Path(path)
    if not path.exists():
        return None
    try:
        status = json.loads(path.read_text())
        ok = bool(status["ok"])
        when = datetime.strptime(status["when"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
        message = str(status.get("message", ""))
    except (OSError, ValueError, KeyError, TypeError):
        return "The backup status file cannot be read. Check that backups are working."
    if not ok:
        return f"The last backup needs attention: {message}"
    age = (now or _now()) - when
    if age > timedelta(days=stale_days):
        return f"No backup has been made for {age.days} days."
    return None


# --- what there is to back up ---------------------------------------------------------


def list_blobs(data_dir: Path) -> list[tuple[str, str]]:
    """The photos and documents on this host, as (folder, file name) pairs."""
    found = []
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
    """Copy the database using SQLite's own backup, which is safe while the app is running.

    Copying the file with cp could catch it half way through a write. The copy is switched out
    of WAL mode so that it is a single self-contained file, then checked.
    """
    source, target = Path(source), Path(target)
    if not source.exists():
        raise BackupError(f"The database was not found at {source}.")
    origin = sqlite3.connect(str(source), timeout=30)
    copy = sqlite3.connect(str(target))
    try:
        origin.backup(copy)
        copy.execute("PRAGMA journal_mode = DELETE")
        result = copy.execute("PRAGMA integrity_check").fetchall()
        if result != [("ok",)]:
            raise BackupError("The copy of the database failed its integrity check.")
    finally:
        copy.close()
        origin.close()
    os.chmod(target, 0o640)


def _copy_blob(source: Path, target: Path, expected_sha: str) -> None:
    """Copy a file, checking its hash on the way. Raises ValueError if it is damaged."""
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o750)
    fd, temp_name = tempfile.mkstemp(dir=target.parent, suffix=".tmp")
    digest = hashlib.sha256()
    try:
        with os.fdopen(fd, "wb") as out, open(source, "rb") as src:
            for chunk in iter(lambda: src.read(1024 * 1024), b""):
                digest.update(chunk)
                out.write(chunk)
        if digest.hexdigest() != expected_sha:
            raise ValueError("damaged")
        os.chmod(temp_name, 0o640)
        os.replace(temp_name, target)
    except BaseException:
        Path(temp_name).unlink(missing_ok=True)
        raise


# --- generations ----------------------------------------------------------------------


def _generations_dir(dest: Path) -> Path:
    return Path(dest) / ROOT_NAME / "generations"


def list_generations(dest: Path) -> list[str]:
    """Complete backups in the backup folder, oldest first."""
    directory = _generations_dir(dest)
    if not directory.is_dir():
        return []
    return sorted(
        entry.name
        for entry in directory.iterdir()
        if entry.is_dir() and _GENERATION_NAME.match(entry.name)
    )


def _resolve(dest: Path, generation: str) -> str:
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
    try:
        manifest = json.loads((generation_dir / "manifest.json").read_text())
    except (OSError, ValueError) as error:
        raise BackupError(f"The backup's manifest cannot be read: {error}") from None
    if manifest.get("format") != FORMAT:
        raise BackupError("The backup was made by a different version and cannot be read.")
    return manifest


def _check_blob_entry(entry) -> tuple[str, str]:
    """Check one entry from a manifest. The manifest is read from disk, so it is not trusted."""
    try:
        folder, name = entry["folder"], entry["name"]
    except (KeyError, TypeError):
        raise BackupError("The manifest has a malformed file entry.") from None
    match = _BLOB_NAME.match(name) if isinstance(name, str) else None
    if folder not in BLOB_FOLDERS or match is None or match.group(2) not in BLOB_FOLDERS[folder]:
        raise BackupError(f"The manifest names a file that is not allowed: {name!r}.")
    return folder, name


def verify_generation(dest: Path, generation: str) -> list[str]:
    """Check a backup against its manifest. Returns the problems found, empty if all is well."""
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
    """Delete all but the newest `keep` backups, and any half-finished ones left by a crash."""
    removed = []
    for name in list_generations(dest)[:-keep]:
        shutil.rmtree(_generations_dir(dest) / name)
        removed.append(name)
    directory = _generations_dir(dest)
    if directory.is_dir():
        for entry in directory.glob(".tmp-*"):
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
    """Make a backup. Writes the status file whatever happens, then returns or raises.

    With record=False the status file is left alone. That is for the second copy of a backup
    (see BACKUP_COPY_DIR), whose result is not the one the app should report.
    """
    data_dir, dest = Path(data_dir), Path(dest)
    moment = now or _now()
    try:
        result = _run_backup(data_dir, dest, keep, min_interval_hours, force, moment)
    except BackupError as error:
        if record:
            write_status(data_dir, False, str(error), moment, dest)
        raise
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
            sha = _BLOB_NAME.match(filename).group(1)
            # A copy already in the backup folder is reused, unless its size is wrong.
            if target.is_file() and target.stat().st_size == source.stat().st_size:
                blobs.append({"folder": folder, "name": filename, "size": target.stat().st_size})
                continue
            try:
                _copy_blob(source, target, sha)
            except ValueError:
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


def restore(data_dir, src, generation: str = "latest", now: datetime | None = None) -> dict:
    """Put a backup back. The existing database is moved aside, never deleted.

    The backup is checked completely before anything on the host is touched, so a damaged
    backup cannot make things worse.
    """
    data_dir, src = Path(data_dir), Path(src)
    moment = now or _now()
    name = _resolve(src, generation)
    problems = verify_generation(src, name)
    if problems:
        shown = " ".join(problems[:5])
        raise BackupError(f"The backup {name} is damaged, so nothing was restored. {shown}")

    root = src / ROOT_NAME
    manifest = _read_manifest(root / "generations" / name)
    data_dir.mkdir(parents=True, exist_ok=True, mode=0o750)

    aside = None
    live = data_dir / DB_NAME
    leftovers = [live, Path(str(live) + "-wal"), Path(str(live) + "-shm")]
    if any(path.exists() for path in leftovers):
        aside = data_dir / f"before-restore-{moment.strftime(STAMP)}"
        aside.mkdir(mode=0o750)
        for path in leftovers:
            if path.exists():
                shutil.move(str(path), str(aside / path.name))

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

    write_status(
        data_dir,
        False,
        f"Restored from backup {name}. Make a new backup soon.",
        moment,
    )
    return {"generation": name, "files_restored": restored, "kept_aside": aside}


# --- a safety copy before an upgrade --------------------------------------------------


def snapshot(data_dir, keep: int = 3, now: datetime | None = None) -> Path:
    """Copy the database into the data folder, before an upgrade changes its structure."""
    data_dir = Path(data_dir)
    moment = now or _now()
    directory = data_dir / "pre-upgrade"
    directory.mkdir(parents=True, exist_ok=True, mode=0o750)
    target = directory / f"{moment.strftime(STAMP)}.db"
    snapshot_db(data_dir / DB_NAME, target)
    for old in sorted(directory.glob("*.db"))[:-keep]:
        old.unlink()
    return target


# --- the command line -----------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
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
