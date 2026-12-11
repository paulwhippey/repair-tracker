import io

import pytest
from PIL import Image, ImageChops

from repair_tracker import labels

URL = "http://nuc.local:5000/go/R-0001"
LINES = [("202612010001", 34), ("R-0001", 24), ("Marantz 2270", 22)]


def pixels(image):
    return image.load()


# --- the drawing ----------------------------------------------------------------------


def test_label_is_the_size_of_a_14_by_40_mm_label_in_pure_black_and_white():
    image = labels.render(URL, LINES)
    assert image.size == (320, 96)
    assert image.mode == "1"
    colours = set(image.convert("L").tobytes())
    assert colours == {0, 255}  # only black and white, and both used, so it is not blank


def test_rotated_labels_are_the_shape_the_printer_takes():
    cw = labels.render(URL, LINES, rotate="cw")
    ccw = labels.render(URL, LINES, rotate="ccw")
    assert cw.size == ccw.size == (96, 320)
    assert ImageChops.difference(cw, ccw).getbbox() is not None  # they are opposite turns


def test_turning_one_way_and_back_gives_the_original():
    flat = labels.render(URL, LINES)
    cw = labels.render(URL, LINES, rotate="cw")
    assert ImageChops.difference(cw.rotate(90, expand=True), flat).getbbox() is None


def test_the_same_input_always_gives_the_same_image():
    first = labels.to_png(labels.render(URL, LINES))
    assert first == labels.to_png(labels.render(URL, LINES))


def test_different_text_gives_a_different_image():
    one = labels.render(URL, LINES)
    two = labels.render(URL, [("202612010002", 34), ("R-0002", 24), ("Sony", 22)])
    assert ImageChops.difference(one, two).getbbox() is not None


def test_qr_squares_are_drawn_exactly_where_the_code_says():
    # Every dot of every square is checked, so a code drawn even one dot out of place fails.
    # What is read back is what a scanner sees.
    matrix = labels.qr_matrix(URL)
    module = labels.module_size(URL, 96)
    count = len(matrix) + 2 * labels.QUIET_MODULES
    image = labels.render(URL, LINES)
    top = (96 - count * module) // 2
    left = labels.PAD
    black_dots = 0
    for row, cells in enumerate(matrix):
        for column, cell in enumerate(cells):
            x0 = left + (column + labels.QUIET_MODULES) * module
            y0 = top + (row + labels.QUIET_MODULES) * module
            expected = 0 if cell else 255
            for dx in range(module):
                for dy in range(module):
                    assert image.getpixel((x0 + dx, y0 + dy)) == expected, (row, column)
            black_dots += module * module if cell else 0
    # No black dots anywhere else in the code's area, including its blank border.
    area_black = sum(
        1
        for x in range(left, left + count * module)
        for y in range(top, top + count * module)
        if image.getpixel((x, y)) == 0
    )
    assert area_black == black_dots


def test_cutting_to_black_and_white_is_a_plain_halfway_cut():
    grey = Image.new("L", (256, 1))
    grey.putdata(list(range(256)))
    result = labels.to_black_and_white(grey)
    assert result.mode == "1"
    assert [result.getpixel((value, 0)) for value in range(256)] == [
        255 if value > 127 else 0 for value in range(256)
    ]


def test_the_blank_border_round_the_code_is_clear():
    module = labels.module_size(URL, 96)
    count = len(labels.qr_matrix(URL)) + 2 * labels.QUIET_MODULES
    image = labels.render(URL, LINES)
    top = (96 - count * module) // 2
    border = labels.QUIET_MODULES * module
    for x in range(labels.PAD, labels.PAD + border):  # the strip on the left
        for y in range(top, top + count * module):
            assert image.getpixel((x, y)) == 255


def test_a_typical_address_gets_squares_big_enough_to_scan():
    assert labels.module_size(URL, 96) >= labels.MIN_MODULE_DOTS
    assert labels.module_size("https://repairs.home/go/C-0001", 96) >= labels.MIN_MODULE_DOTS


def test_an_address_too_long_for_the_label_is_refused_with_advice():
    long_url = "http://" + "a" * 90 + ".example/go/R-0001"
    with pytest.raises(labels.LabelError, match="too long"):
        labels.module_size(long_url, 96)
    with pytest.raises(labels.LabelError):
        labels.render(long_url, LINES)


@pytest.mark.parametrize(("length", "height"), [(10, 96), (320, 10), (5000, 96), (320, 5000)])
def test_silly_label_sizes_are_refused(length, height):
    with pytest.raises(labels.LabelError, match="outside"):
        labels.render(URL, LINES, length=length, height=height)


def test_a_longer_label_has_room_for_more():
    assert labels.render(URL, LINES, length=400, height=96).size == (400, 96)


def test_long_text_is_cut_short_and_stays_inside_the_label():
    long_part = "A very long part number that cannot possibly fit on a label"
    image = labels.render(URL, [(long_part, 34), ("C-0001", 24), (long_part, 22)])
    width, height = image.size
    rightmost = max(x for x in range(width) for y in range(height) if image.getpixel((x, y)) == 0)
    assert rightmost <= width - labels.PAD


def test_empty_lines_are_skipped_without_trouble():
    image = labels.render(URL, [("202612010001", 34), ("R-0001", 24), ("", 22)])
    assert image.size == (320, 96)
    labels.render(URL, [])  # a label with just a QR code


def test_png_carries_the_printer_resolution():
    data = labels.to_png(labels.render(URL, LINES))
    image = Image.open(io.BytesIO(data))
    assert image.format == "PNG"
    assert round(image.info["dpi"][0]) == 203


def test_item_and_component_labels_use_their_own_text():
    item = {"item_ref": "202612010001", "make": "Marantz", "model": "2270"}
    component = {"part_number": "2N3904", "location": "Drawer B3", "description": "NPN"}
    a = labels.item_label(URL, item, "R-0001")
    b = labels.component_label(URL, component, "C-0001")
    assert a.size == b.size == (320, 96)
    assert ImageChops.difference(a, b).getbbox() is not None
    # With no location, the description is used instead.
    c = labels.component_label(URL, {**component, "location": ""}, "C-0001")
    assert ImageChops.difference(b, c).getbbox() is not None
