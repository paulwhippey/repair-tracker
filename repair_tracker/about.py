"""Licence, copyright and software versions shown on the Config page.
The licence is a copy of the top-level LICENSE, as the installer copies only the package.
"""

import platform
import re
import sqlite3
from importlib import metadata
from pathlib import Path

LICENCE_FILE = Path(__file__).with_name("LICENSE.txt")

# What the app is built with: (name, licence, what it is for).
BUILT_WITH = (
    ("Flask", "BSD 3-Clause", "The web framework"),
    ("Jinja and Werkzeug", "BSD 3-Clause", "Page templates, and the toolkit under Flask"),
    ("Pillow", "MIT-CMU (HPND)", "Drawing the labels, thumbnails and logo"),
    ("gunicorn", "MIT", "Runs the app on the host"),
    ("SQLite", "Public domain", "The database"),
)  # fmt: skip


def licence_text() -> str:
    """Return the licence text, or "" if the copy is unreadable."""
    try:
        return LICENCE_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def licence_name(text: str) -> str:
    """Return the licence title (its first line), e.g. 'MIT License'."""
    return text.splitlines()[0].strip() if text.strip() else "Not available"


def copyright_line(text: str) -> str | None:
    """Return the "Copyright (c) 2026 Name" line, or None."""
    match = re.search(r"^Copyright\b.*$", text, re.MULTILINE)
    return match.group(0).strip() if match else None


def _version(package: str) -> str:
    """Return a package's installed version, or "Not available"."""
    try:
        return metadata.version(package)
    except metadata.PackageNotFoundError:
        return "Not available"


def software_facts(db: sqlite3.Connection) -> list[tuple[str, str]]:
    """Return the software this copy runs on, as (label, value) pairs."""
    try:
        from PIL import __version__ as pillow
    except ImportError:  # not reached while Pillow is a requirement
        pillow = "Not available"
    schema = db.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0]
    return [
        ("Python", platform.python_version()),
        ("Flask", _version("flask")),
        ("Pillow", pillow),
        ("SQLite", sqlite3.sqlite_version),
        ("Database version", schema or "Not available"),
    ]
