"""Checking and storing uploaded files, photos and documents.

An uploaded file is never trusted. Its type comes from its first bytes, not its name or the
type the browser claims. It is stored under a name made from a hash of its contents, so the
name a user gave it can never put it somewhere unexpected.
"""

import hashlib
import os
import re
import tempfile
from pathlib import Path

MAX_PHOTO_BYTES = 10 * 1024 * 1024
_SHA = re.compile(r"^[0-9a-f]{64}$")


def detect(data: bytes) -> tuple[str, str] | None:
    """Return (extension, mime type) for a JPEG, PNG or WebP image, or None for anything else."""
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg", "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png", "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp", "image/webp"
    return None


# Which file types may be stored in which folder.
ALLOWED_EXTENSIONS = {"photos": {"jpg", "png", "webp"}, "documents": {"pdf"}}


def path_for(upload_dir: str, sha256: str, ext: str, folder: str = "photos") -> Path:
    if not _SHA.match(sha256) or ext not in ALLOWED_EXTENSIONS.get(folder, set()):
        raise ValueError("Bad file reference.")
    return Path(upload_dir) / folder / f"{sha256}.{ext}"


def store(upload_dir: str, data: bytes, ext: str, folder: str = "photos") -> str:
    """Write the file to disk and return its SHA-256. Storing the same file twice is safe."""
    sha = hashlib.sha256(data).hexdigest()
    target = path_for(upload_dir, sha, ext, folder)
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o750)
    if target.exists():
        return sha
    # Write to a temporary file first, then rename it. A power cut part way through then leaves
    # no half-written file behind under the final name.
    fd, temp_name = tempfile.mkstemp(dir=target.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.chmod(temp_name, 0o640)
        os.replace(temp_name, target)
    except BaseException:
        Path(temp_name).unlink(missing_ok=True)
        raise
    return sha
