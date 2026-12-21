"""Checking and storing uploaded files, photos and documents.

An uploaded file is never trusted. Its type comes from its first bytes, not its name or the
type the browser claims. It is stored under a name made from a hash of its contents, so the
name a user gave it can never put it somewhere unexpected.

Photos are also shown as small thumbnails, so a page of photos does not make the browser fetch
and shrink full size pictures. A thumbnail is made from the original the first time it is
wanted (or when the photo is uploaded) and kept in uploads/thumbs/, named by the original's
hash. It can always be made again, so thumbnails are not part of the backups.
"""

import hashlib
import io
import os
import re
import tempfile
from pathlib import Path

from PIL import Image, ImageOps

MAX_PHOTO_BYTES = 10 * 1024 * 1024
_SHA = re.compile(r"^[0-9a-f]{64}$")
# A thumbnail fits inside this many dots square. The page shows them 8rem (128 dots) tall, so
# this is sharp on a high resolution screen too.
THUMB_SIZE = 400
THUMB_QUALITY = 80
# A picture with more dots than this is not decoded, because it could use all the memory.
# A 48 megapixel phone photo is well inside it.
MAX_THUMB_SOURCE_PIXELS = 64_000_000
# The sign-in page logo: the largest file accepted, and the box the stored copy fits inside.
# The page shows it at most 20rem wide, so this is sharp on a high resolution screen.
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


class ThumbnailError(Exception):
    """A thumbnail could not be made, for example because the file is damaged or too big."""


def thumb_path(upload_dir: str, sha256: str) -> Path:
    """Where the thumbnail of the photo with this hash is kept."""
    return path_for(upload_dir, sha256, "jpg", folder="thumbs")


def make_thumbnail(source: Path, target: Path) -> None:
    """Make a small JPEG of the picture at source and write it to target.

    - It fits inside THUMB_SIZE square and is never made bigger than the original.
    - A photo that a camera saved on its side is turned the right way up, because the thumbnail
      has no orientation tag of its own.
    - Transparency is put on white, and any colour mode is turned into plain RGB.
    - Nothing else from the original is kept, so the location a phone puts in a photo's
      details does not travel to the thumbnail.
    - The file is written to a temporary name and renamed, so a power cut or a second request
      at the same moment never leaves or shows half a file.

    Raises ThumbnailError if it cannot be done. The original is never changed.
    """
    try:
        with Image.open(source) as picture:
            width, height = picture.size
            if width * height > MAX_THUMB_SOURCE_PIXELS:
                raise ThumbnailError("The picture is too large to make a thumbnail of.")
            if picture.format == "JPEG":
                # Lets the JPEG decoder skip most of the work when shrinking a lot.
                picture.draft("RGB", (THUMB_SIZE * 2, THUMB_SIZE * 2))
            picture = ImageOps.exif_transpose(picture)
            if picture.mode in ("RGBA", "LA", "PA") or "transparency" in picture.info:
                picture = picture.convert("RGBA")
                backdrop = Image.new("RGB", picture.size, (255, 255, 255))
                backdrop.paste(picture, mask=picture.getchannel("A"))
                picture = backdrop
            elif picture.mode != "RGB":
                picture = picture.convert("RGB")
            picture.thumbnail((THUMB_SIZE, THUMB_SIZE), Image.Resampling.LANCZOS)
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o750)
            fd, temp_name = tempfile.mkstemp(dir=target.parent, suffix=".tmp")
            try:
                with os.fdopen(fd, "wb") as handle:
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
    """The thumbnail for a stored photo, made now if it does not exist yet."""
    target = thumb_path(upload_dir, sha256)
    if not target.is_file():
        make_thumbnail(path_for(upload_dir, sha256, ext), target)
    return target


class LogoError(ValueError):
    """The logo cannot be used. The message is meant to be shown to the person."""


def make_logo(data: bytes) -> tuple[bytes, int, int]:
    """Turn an uploaded picture into the logo to store: (PNG bytes, width, height).

    The picture is decoded and drawn again, so what is stored is never the uploaded file. It
    fits inside LOGO_BOX and is never enlarged. A picture a camera saved on its side is turned
    upright, a picture with transparency keeps it (a logo often has a clear background), and
    everything else about the file, such as where it was taken, is dropped. Raises LogoError.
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
            out = io.BytesIO()
            picture.save(out, "PNG", optimize=True)
            return out.getvalue(), picture.width, picture.height
    except LogoError:
        raise
    except Exception as error:  # Pillow raises many kinds of error for a damaged file
        raise LogoError("That picture could not be read. Try another.") from error


FAVICON_MIN = 48  # the longest side of the uploaded picture must be at least this
FAVICON_PNG_SIZE = 192
FAVICON_ICO_SIZES = [(16, 16), (32, 32), (48, 48)]


def make_favicon(data: bytes) -> tuple[bytes, bytes]:
    """Turn an uploaded PNG into the site's favicon: (ICO bytes, PNG bytes).

    Only a PNG is accepted. The picture is decoded and drawn again, so what is stored is never
    the uploaded file. A picture that is not square is centred on a clear square, so none of it
    is cut off. The ICO holds 16, 32 and 48 dots square, which is what browsers ask for, and
    the PNG is 192 dots square for browsers that prefer it. Raises LogoError.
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
