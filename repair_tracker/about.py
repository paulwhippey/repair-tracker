"""What the Config page says about the app: its licence, its copyright and what it runs on.

The licence text is a copy of the LICENSE file at the top of the project, kept inside the
package because the installer copies only the package to the host. A test checks the two are
the same.
"""

import platform
import re
import sqlite3
from importlib import metadata
from pathlib import Path

LICENCE_FILE = Path(__file__).with_name("LICENSE.txt")

# What the app is built with, and under which licence each is released. Each keeps its own.
BUILT_WITH = (
    ("Flask", "BSD 3-Clause", "The web framework"),
    ("Jinja and Werkzeug", "BSD 3-Clause", "Page templates, and the toolkit under Flask"),
    ("Pillow", "MIT-CMU (HPND)", "Drawing the labels, thumbnails and logo"),
    ("gunicorn", "MIT", "Runs the app on the host"),
    ("SQLite", "Public domain", "The database"),
)  # fmt: skip


def licence_text() -> str:
    try:
        return LICENCE_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def licence_name(text: str) -> str:
    """The first line of the licence, such as 'MIT License'."""
    return text.splitlines()[0].strip() if text.strip() else "Not available"


def copyright_line(text: str) -> str | None:
    """The 'Copyright (c) 2026 Name' line of the licence."""
    match = re.search(r"^Copyright\b.*$", text, re.MULTILINE)
    return match.group(0).strip() if match else None


def _version(package: str) -> str:
    try:
        return metadata.version(package)
    except metadata.PackageNotFoundError:
        return "Not available"


def software_facts(db: sqlite3.Connection) -> list[tuple[str, str]]:
    """What this copy is running on, as (label, value) pairs."""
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
