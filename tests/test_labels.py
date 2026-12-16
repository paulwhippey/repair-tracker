import io

import pytest
from PIL import Image, ImageChops

from repair_tracker import barcode, labels

ITEM = {"item_ref": "202612010001"}
PART = {"part_number": "CAP-4700u-63"}


def label():
    return labels.render("202612010001", "202612010001")


def bar_rows(image, module):
    """The barcode as modules, read back from the bottom rows of the picture."""
    y = image.height - labels.PAD - 5
    row = [image.getpixel((x, y)) for x in range(image.width)]
    first = row.index(0)
    last = len(row) - 1 - row[::-1].index(0)
    return first, last, row


# --- the drawing ----------------------------------------------------------------------


def test_label_is_the_size_of_a_14_by_40_mm_label_in_pure_black_and_white():
    image = label()
    assert image.size == (320, 96)
    assert image.mode == "1"
    assert set(image.convert("L").tobytes()) == {0, 255}  # both used, so it is not blank


def test_rotated_labels_are_the_shape_the_printer_takes():
    cw = labels.render("202612010001", "202612010001", rotate="cw")
    ccw = labels.render("202612010001", "202612010001", rotate="ccw")
    assert cw.size == ccw.size == (96, 320)
    assert ImageChops.difference(cw, ccw).getbbox() is not None


def test_turning_one_way_and_back_gives_the_original():
    cw = labels.render("202612010001", "202612010001", rotate="cw")
    assert ImageChops.difference(cw.rotate(90, expand=True), label()).getbbox() is None


def test_the_same_input_always_gives_the_same_image():
    assert labels.to_png(label()) == labels.to_png(label())


def test_different_codes_give_different_images():
    other = labels.render("202612010002", "202612010002")
    assert ImageChops.difference(label(), other).getbbox() is not None


def test_a_twelve_digit_code_is_drawn_at_two_dots_a_module():
    assert labels.module_dots("202612010001", 320) == 2
    assert labels.module_dots("C-0001", 320) == 2


def test_every_bar_is_drawn_exactly_where_the_encoding_says():
    # Each module's dots are read back along a row through the bars, so a bar one dot out of
    # place fails. What is read back is what a scanner sees.
    code = "202612010001"
    module = labels.module_dots(code, 320)
    modules = barcode.encode(code)
    image = label()
    _, _, row = bar_rows(image, module)
    wide = (len(modules) + 2 * labels.QUIET_MODULES) * module
    left = (320 - wide) // 2 + labels.QUIET_MODULES * module
    for index, value in enumerate(modules):
        for dot in range(module):
            expected = 0 if value == "1" else 255
            assert row[left + index * module + dot] == expected, index
    # Nothing else on that row: the quiet zones either side are clear.
    assert all(pixel == 255 for pixel in row[:left])
    assert all(pixel == 255 for pixel in row[left + len(modules) * module :])


def test_the_barcode_is_centred_with_the_quiet_zones_the_scanner_needs():
    first, last, _ = bar_rows(label(), 2)
    assert first >= labels.QUIET_MODULES * 2
    assert 320 - 1 - last >= labels.QUIET_MODULES * 2
    assert abs(first - (320 - 1 - last)) <= 1


def test_the_bars_are_tall_enough_and_stay_inside_the_label():
    image = label()
    column = None
    for x in range(image.width):
        if image.getpixel((x, image.height - labels.PAD - 1)) == 0:
            column = x
            break
    assert column is not None
    tall = sum(1 for y in range(image.height) if image.getpixel((column, y)) == 0)
    assert tall >= labels.BAR_HEIGHT
    assert all(image.getpixel((x, image.height - 1)) == 255 for x in range(image.width))


def test_the_text_is_large_and_above_the_barcode():
    image = label()
    bars_top = image.height - labels.PAD - labels.BAR_HEIGHT
    text_rows = [
        y
        for y in range(bars_top - 1)
        if any(image.getpixel((x, y)) == 0 for x in range(image.width))
    ]
    assert text_rows, "no text was drawn"
    assert max(text_rows) < bars_top - 1  # a gap before the bars
    assert max(text_rows) - min(text_rows) + 1 >= 30  # digits about 4 mm tall or more
    # and the gap row between them is blank
    assert all(image.getpixel((x, bars_top - 1)) == 255 for x in range(image.width))


def test_cutting_to_black_and_white_is_a_plain_halfway_cut():
    grey = Image.new("L", (256, 1))
    grey.putdata(list(range(256)))
    result = labels.to_black_and_white(grey)
    assert result.mode == "1"
    assert [result.getpixel((value, 0)) for value in range(256)] == [
        255 if value > 127 else 0 for value in range(256)
    ]


def test_a_code_too_long_for_the_label_is_refused_with_a_message():
    with pytest.raises(labels.LabelError, match="too long"):
        labels.module_dots("C-" + "1" * 12, 320)
    with pytest.raises(labels.LabelError):
        labels.render("C-" + "1" * 12, "x")
    with pytest.raises(labels.LabelError):
        labels.render("caf\u00e9", "x")  # not something a barcode can hold


@pytest.mark.parametrize(("length", "height"), [(10, 96), (320, 10), (5000, 96), (320, 5000)])
def test_silly_label_sizes_are_refused(length, height):
    with pytest.raises(labels.LabelError, match="outside"):
        labels.render("C-0001", "x", length=length, height=height)


def test_a_longer_label_gets_bigger_bars_when_they_fit():
    assert labels.render("C-0001", "x", length=400, height=96).size == (400, 96)
    assert labels.module_dots("C-0001", 400) == 3


def test_long_text_is_cut_short_and_stays_inside_the_label():
    image = labels.render("C-0001", "A very long part number that cannot possibly fit on a label")
    width, height = image.size
    rightmost = max(x for x in range(width) for y in range(height) if image.getpixel((x, y)) == 0)
    leftmost = min(x for x in range(width) for y in range(height) if image.getpixel((x, y)) == 0)
    assert rightmost <= width - labels.PAD
    assert leftmost >= labels.PAD - 1


def test_a_short_part_number_is_drawn_large_not_small():
    short = labels.render("C-0001", "10k")
    rows = [y for y in range(60) if any(short.getpixel((x, y)) == 0 for x in range(320))]
    assert max(rows) - min(rows) + 1 >= 25


def test_png_carries_the_printer_resolution():
    data = labels.to_png(label())
    image = Image.open(io.BytesIO(data))
    assert image.format == "PNG"
    assert round(image.info["dpi"][0]) == 203


def test_item_label_has_the_item_id_as_text_and_barcode():
    assert ImageChops.difference(labels.item_label(ITEM), label()).getbbox() is None


def test_component_label_has_the_part_number_as_text_and_its_code_as_barcode():
    a = labels.component_label(PART, "C-0001")
    assert a.size == (320, 96)
    assert ImageChops.difference(a, labels.render("C-0001", "CAP-4700u-63")).getbbox() is None
    assert ImageChops.difference(a, labels.component_label(PART, "C-0002")).getbbox() is not None
    other = labels.component_label({"part_number": "2N3904"}, "C-0001")
    assert ImageChops.difference(a, other).getbbox() is not None
