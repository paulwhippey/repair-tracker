"""Label images for the Nelko P21 printer: large text and a Code 128 barcode beneath it.

The P21 prints at 203 dots per inch with a print head 96 dots (12 mm) wide, and a 14 x 40 mm
label is 320 dots long. A label is drawn the way it reads on the item, 320 wide and 96 high,
as pure black and white, because the printer has no grey. It can also be turned on its side,
96 wide and 320 high, which is the shape the printer is sent.

An item's label has its 12 digit Item ID in large type and as the barcode. A component's has
the part number in large type and its C- code as the barcode. The USB scanner types what it
reads into the search box, and the search box opens the matching record (see search.py).
"""

import io

from PIL import Image, ImageDraw, ImageFont

from . import barcode

DPI = 203
QUIET_MODULES = 10  # the blank space scanners need on each side of a Code 128 barcode
MIN_MODULE_DOTS = 2  # a bar one dot wide is too fine to print and scan reliably
MAX_MODULE_DOTS = 3
BAR_HEIGHT = 44  # about 5.4 mm
PAD = 3
GAP = 4  # between the text and the barcode


class LabelError(ValueError):
    """The label cannot be made, for example because the code is too long to fit."""


def module_dots(code: str, length: int) -> int:
    """How many dots each barcode module gets on a label this long. Raises LabelError.

    It is the largest size that fits with the quiet zones, up to 3. A 12 digit code is 101
    modules, so with 20 for the quiet zones it gets 2 dots (242 of the 320).
    """
    try:
        wide = barcode.width_in_modules(code) + 2 * QUIET_MODULES
    except barcode.BarcodeError as problem:
        raise LabelError(str(problem)) from None
    size = min(MAX_MODULE_DOTS, (length - 2 * PAD) // wide)
    if size < MIN_MODULE_DOTS:
        raise LabelError(f"The code {code} is too long to make a barcode that scans on this label.")
    return size


def _font(size: int):
    # Pillow 10.1 and later carry a built-in scalable font, so no font file is needed.
    return ImageFont.load_default(size=size)


def _fit(draw, text: str, max_width: int, max_height: int, start_size: int, min_size: int):
    """The largest font that fits the text in the box, or the text cut short if none does."""

    def size_of(value, font):
        left, top, right, bottom = draw.textbbox((0, 0), value, font=font)
        return right - left, bottom - top

    for size in range(start_size, min_size - 1, -1):
        font = _font(size)
        width, height = size_of(text, font)
        if width <= max_width and height <= max_height:
            return text, font
    font = _font(min_size)
    while text and size_of(text + "...", font)[0] > max_width:
        text = text[:-1]
    return text + "...", font


def to_black_and_white(image: Image.Image) -> Image.Image:
    """Cut each dot to black or white at the halfway point.

    Converting with Pillow's default would scatter dots to imitate grey, which prints as
    speckle around the text. A plain cut keeps the edges clean.
    """
    return image.point(lambda value: 255 if value > 127 else 0).convert("1")


def render(
    code: str,
    text: str,
    length: int = 320,
    height: int = 96,
    rotate: str | None = None,
) -> Image.Image:
    """Draw a label: text in large type, with the barcode of code beneath it.

    rotate is None for the label as it reads, or "cw" or "ccw" to turn it a quarter turn
    into the shape the printer is sent.
    """
    if not (64 <= height <= 400 and 128 <= length <= 1200):
        raise LabelError("The label size is outside what the printer can print.")
    module = module_dots(code, length)
    modules = barcode.encode(code)
    image = Image.new("L", (length, height), 255)
    draw = ImageDraw.Draw(image)

    # The barcode, centred, along the bottom.
    wide = (len(modules) + 2 * QUIET_MODULES) * module
    left = (length - wide) // 2 + QUIET_MODULES * module
    bottom = height - PAD
    top = bottom - BAR_HEIGHT
    index = 0
    while index < len(modules):
        if modules[index] == "1":
            end = index
            while end < len(modules) and modules[end] == "1":
                end += 1
            draw.rectangle(
                [left + index * module, top, left + end * module - 1, bottom - 1], fill=0
            )
            index = end
        else:
            index += 1

    # The text, centred above it, as large as the room allows.
    room = top - GAP - PAD
    shown, font = _fit(draw, text, length - 2 * PAD, room, start_size=80, min_size=14)
    left_edge, t, right_edge, b = draw.textbbox((0, 0), shown, font=font)
    x = (length - (right_edge - left_edge)) // 2 - left_edge
    y = PAD + (room - (b - t)) // 2 - t
    draw.text((x, y), shown, font=font, fill=0)

    image = to_black_and_white(image)
    if rotate == "cw":
        image = image.rotate(-90, expand=True)
    elif rotate == "ccw":
        image = image.rotate(90, expand=True)
    return image


def to_png(image: Image.Image) -> bytes:
    out = io.BytesIO()
    # The resolution is stored in the file so apps size the label correctly.
    image.save(out, format="PNG", dpi=(DPI, DPI))
    return out.getvalue()


def item_label(item, **size) -> Image.Image:
    return render(item["item_ref"], item["item_ref"], **size)


def component_label(component, code: str, **size) -> Image.Image:
    return render(code, component["part_number"], **size)
