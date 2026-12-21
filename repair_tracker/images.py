"""Checks and stores uploaded files: photos, documents, thumbnails, logo and favicon.
Uploads are never trusted: the type comes from the first bytes, and files are stored under
a hash of their contents. Thumbnails can be remade, so they are not backed up.
"""

import hashlib
import io
import os
import re
import tempfile
from pathlib import Path

from PIL import Image, ImageOps

MAX_PHOTO_BYTES = 10 * 1024 * 1024
# A SHA-256 as 64 lower case hex digits. Stops a crafted name reaching the disk.
_SHA = re.compile(r"^[0-9a-f]{64}$")
# Thumbnail box in dots. Shown 128 dots tall, so this is sharp on high resolution screens.
THUMB_SIZE = 400
THUMB_QUALITY = 80
# Pictures with more dots than this are not decoded, to protect memory.
MAX_THUMB_SOURCE_PIXELS = 64_000_000
# Sign-in logo: largest file accepted, and the box the stored copy fits inside (dots).
MAX_LOGO_BYTES = 2 * 1024 * 1024
LOGO_BOX = (600, 300)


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
ALLOWED_EXTENSIONS = {"photos": {"jpg", "png", "webp"}, "documents": {"pdf"}, "thumbs": {"jpg"}}


def path_for(upload_dir: str, sha256: str, ext: str, folder: str = "photos") -> Path:
    """Return where a stored file lives. Raises ValueError if hash, type or folder is invalid."""
    # Only checked values reach the path, so it cannot escape the upload folder.
    if not _SHA.match(sha256) or ext not in ALLOWED_EXTENSIONS.get(folder, set()):
        raise ValueError("Bad file reference.")
    return Path(upload_dir) / folder / f"{sha256}.{ext}"


def store(upload_dir: str, data: bytes, ext: str, folder: str = "photos") -> str:
    """Write the file to disk and return its SHA-256. Storing a file twice is safe."""
    sha = hashlib.sha256(data).hexdigest()
    target = path_for(upload_dir, sha, ext, folder)
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o750)
    if target.exists():
        return sha
    # Write to a temporary file, then rename, so a power cut leaves no half-written file.
    file_descriptor, temp_name = tempfile.mkstemp(dir=target.parent, suffix=".tmp")
    try:
        with os.fdopen(file_descriptor, "wb") as handle:
            handle.write(data)
        os.chmod(temp_name, 0o640)
        os.replace(temp_name, target)
    except BaseException:
        Path(temp_name).unlink(missing_ok=True)
        raise
    return sha


class ThumbnailError(Exception):
    """A thumbnail could not be made, such as when the file is damaged or too big."""


def thumb_path(upload_dir: str, sha256: str) -> Path:
    """Return where the thumbnail of the photo with this hash is kept."""
    return path_for(upload_dir, sha256, "jpg", folder="thumbs")


def make_thumbnail(source: Path, target: Path) -> None:
    """Make a small JPEG of the picture at source and write it to target.

    Fits inside THUMB_SIZE, turned upright, on white, with no photo details (such as location).
    Raises ThumbnailError if it fails. The original is never changed.
    """
    try:
        with Image.open(source) as picture:
            width, height = picture.size
            if width * height > MAX_THUMB_SOURCE_PIXELS:
                raise ThumbnailError("The picture is too large to make a thumbnail of.")
            if picture.format == "JPEG":
                # Lets the JPEG decoder skip work when shrinking a lot.
                picture.draft("RGB", (THUMB_SIZE * 2, THUMB_SIZE * 2))
            picture = ImageOps.exif_transpose(picture)
            # JPEG has no transparency, so clear areas go on white, not black.
            if picture.mode in ("RGBA", "LA", "PA") or "transparency" in picture.info:
                picture = picture.convert("RGBA")
                backdrop = Image.new("RGB", picture.size, (255, 255, 255))
                backdrop.paste(picture, mask=picture.getchannel("A"))
                picture = backdrop
            elif picture.mode != "RGB":
                picture = picture.convert("RGB")
            picture.thumbnail((THUMB_SIZE, THUMB_SIZE), Image.Resampling.LANCZOS)
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o750)
            file_descriptor, temp_name = tempfile.mkstemp(dir=target.parent, suffix=".tmp")
            try:
                with os.fdopen(file_descriptor, "wb") as handle:
                    picture.save(handle, "JPEG", quality=THUMB_QUALITY, optimize=True)
                os.chmod(temp_name, 0o640)
                os.replace(temp_name, target)
            except BaseException:
                Path(temp_name).unlink(missing_ok=True)
                raise
    except ThumbnailError:
        raise
    except Exception as error:  # Pillow raises many kinds of error for a damaged file
        raise ThumbnailError(f"Could not make a thumbnail: {type(error).__name__}") from error


def ensure_thumbnail(upload_dir: str, sha256: str, ext: str) -> Path:
    """Return the thumbnail path for a stored photo, making it if missing."""
    target = thumb_path(upload_dir, sha256)
    if not target.is_file():
        make_thumbnail(path_for(upload_dir, sha256, ext), target)
    return target


class LogoError(ValueError):
    """The logo cannot be used. The message is safe to show to the user."""


def make_logo(data: bytes) -> tuple[bytes, int, int]:
    """Turn an uploaded picture into the logo to store: (PNG bytes, width, height).

    It is redrawn to fit LOGO_BOX, never enlarged, turned upright, with transparency kept and
    other details dropped. Raises LogoError.
    """
    if len(data) > MAX_LOGO_BYTES:
        raise LogoError("That picture is larger than 2 MB.")
    if detect(data) is None:
        raise LogoError("Only JPEG, PNG and WebP pictures can be used.")
    try:
        with Image.open(io.BytesIO(data)) as picture:
            width, height = picture.size
            if width * height > MAX_THUMB_SOURCE_PIXELS:
                raise LogoError("That picture is too large to use.")
            picture = ImageOps.exif_transpose(picture)
            if picture.mode in ("RGBA", "LA", "PA") or "transparency" in picture.info:
                picture = picture.convert("RGBA")
            elif picture.mode != "RGB":
                picture = picture.convert("RGB")
            picture.thumbnail(LOGO_BOX, Image.Resampling.LANCZOS)
            buffer = io.BytesIO()
            picture.save(buffer, "PNG", optimize=True)
            return buffer.getvalue(), picture.width, picture.height
    except LogoError:
        raise
    except Exception as error:  # Pillow raises many kinds of error for a damaged file
        raise LogoError("That picture could not be read. Try another.") from error


# Favicon sizes: the ICO sizes are the ones browsers ask for.
FAVICON_MIN = 48  # smallest allowed longest side of the upload, in dots
FAVICON_PNG_SIZE = 192
FAVICON_ICO_SIZES = [(16, 16), (32, 32), (48, 48)]


def make_favicon(data: bytes) -> tuple[bytes, bytes]:
    """Turn an uploaded PNG into the favicon: (ICO bytes, PNG bytes).

    The picture is redrawn and centred on a clear square. The ICO is 16, 32 and 48 dots, and
    the PNG is 192. Raises LogoError.
    """
    if len(data) > MAX_LOGO_BYTES:
        raise LogoError("That picture is larger than 2 MB.")
    found = detect(data)
    if found is None or found[0] != "png":
        raise LogoError("Only a PNG picture can be used for the favicon.")
    try:
        with Image.open(io.BytesIO(data)) as picture:
            width, height = picture.size
            if width * height > MAX_THUMB_SOURCE_PIXELS:
                raise LogoError("That picture is too large to use.")
            if max(width, height) < FAVICON_MIN:
                raise LogoError(
                    f"That picture is too small. Its longest side must be at least "
                    f"{FAVICON_MIN} dots, and a bigger one looks sharper."
                )
            picture = picture.convert("RGBA")
            side = max(width, height)
            square = Image.new("RGBA", (side, side), (0, 0, 0, 0))
            square.paste(picture, ((side - width) // 2, (side - height) // 2))
            # Draw both from one 256 dot copy so they look the same.
            big = square.resize((256, 256), Image.Resampling.LANCZOS)
            png = io.BytesIO()
            big.resize((FAVICON_PNG_SIZE,) * 2, Image.Resampling.LANCZOS).save(
                png, "PNG", optimize=True
            )
            ico = io.BytesIO()
            big.save(ico, "ICO", sizes=FAVICON_ICO_SIZES)
            return ico.getvalue(), png.getvalue()
    except LogoError:
        raise
    except Exception as error:  # Pillow raises many kinds of error for a damaged file
        raise LogoError("That picture could not be read. Try another.") from error
