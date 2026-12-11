import base64
import hashlib
import stat

import pytest

from repair_tracker import images

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
)
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 20
WEBP = b"RIFF\x24\x00\x00\x00WEBPVP8 " + b"\x00" * 20


def test_detects_real_image_types():
    assert images.detect(PNG) == ("png", "image/png")
    assert images.detect(JPEG) == ("jpg", "image/jpeg")
    assert images.detect(WEBP) == ("webp", "image/webp")


@pytest.mark.parametrize(
    "data",
    [b"", b"<html><script>alert(1)</script></html>", b"GIF89a....", b"%PDF-1.7", b"RIFF....WAVE"],
)
def test_rejects_everything_else(data):
    assert images.detect(data) is None


def test_store_names_the_file_by_its_hash(tmp_path):
    sha = images.store(str(tmp_path), PNG, "png")
    assert sha == hashlib.sha256(PNG).hexdigest()
    path = images.path_for(str(tmp_path), sha, "png")
    assert path.read_bytes() == PNG
    assert stat.S_IMODE(path.stat().st_mode) == 0o640


def test_storing_twice_keeps_one_file_and_no_leftovers(tmp_path):
    images.store(str(tmp_path), PNG, "png")
    images.store(str(tmp_path), PNG, "png")
    assert len(list((tmp_path / "photos").iterdir())) == 1


@pytest.mark.parametrize(
    ("sha", "ext"),
    [("../../etc/passwd", "png"), ("a" * 63, "png"), ("A" * 64, "png"), ("a" * 64, "php")],
)
def test_path_for_refuses_unsafe_references(tmp_path, sha, ext):
    with pytest.raises(ValueError):
        images.path_for(str(tmp_path), sha, ext)
