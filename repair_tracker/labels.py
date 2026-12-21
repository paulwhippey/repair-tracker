"""Label images for the Nelko P21 printer: large text with a Code 128 barcode beneath.
The P21 prints at 203 dpi with a 96 dot (12 mm) head. A 14 x 40 mm label is 320 x 96 dots,
pure black and white. Items use the Item ID, components the part number and C- code.
"""

import io

from PIL import Image, ImageDraw, ImageFont

from . import barcode

DPI = 203
# Blank modules scanners need on each side of the barcode.
QUIET_MODULES = 10
# Dots per barcode module. One dot is too fine to scan reliably.
MIN_MODULE_DOTS = 2
MAX_MODULE_DOTS = 3
BAR_HEIGHT = 44  # dots, about 5.4 mm
PAD = 3  # blank margin round the label, in dots
GAP = 4  # dots between the text and the barcode


class LabelError(ValueError):
    """The label cannot be made, such as when the code is too long to fit."""


def module_dots(code: str, length: int) -> int:
    """Return the dots per barcode module that fit a label this long. Raises LabelError.

    Example: a 12 digit code is 101 modules, plus 20 quiet, so it gets 2 dots on 320.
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
    """Return Pillow's built-in scalable font at the given height in dots."""
    return ImageFont.load_default(size=size)


def _fit(draw, text: str, max_width: int, max_height: int, start_size: int, min_size: int):
    """Pick the largest font that fits the text in the box, as (text, font).

    If even min_size is too wide, the text is cut short and "..." is added.
    """

    # Width and height in dots of the text in this font.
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
    """Turn each dot black or white at the halfway point.

    Pillow's default dithers to imitate grey, which prints as speckle.
    """
    return image.point(lambda value: 255 if value > 127 else 0).convert("1")


def render(
    code: str,
    text: str,
    length: int = 320,
    height: int = 96,
) -> Image.Image:
    """Draw a black and white label: large text with the barcode of code beneath it.

    length and height are in dots. Raises LabelError if the size or the code does not fit.
    """
    if not (64 <= height <= 400 and 128 <= length <= 1200):
        raise LabelError("The label size is outside what the printer can print.")
    module = module_dots(code, length)
    modules = barcode.encode(code)
    image = Image.new("L", (length, height), 255)
    draw = ImageDraw.Draw(image)

    # Barcode centred along the bottom. `left` is where the first bar starts.
    wide = (len(modules) + 2 * QUIET_MODULES) * module
    left = (length - wide) // 2 + QUIET_MODULES * module
    bottom = height - PAD
    top = bottom - BAR_HEIGHT
    # Draw each run of neighbouring bars as one rectangle.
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

    # Text centred above the barcode, as large as fits.
    room = top - GAP - PAD
    shown, font = _fit(draw, text, length - 2 * PAD, room, start_size=80, min_size=14)
    # Subtract the box offsets so the ink, not the font spacing, is centred.
    left_edge, top_edge, right_edge, bottom_edge = draw.textbbox((0, 0), shown, font=font)
    text_x = (length - (right_edge - left_edge)) // 2 - left_edge
    text_y = PAD + (room - (bottom_edge - top_edge)) // 2 - top_edge
    draw.text((text_x, text_y), shown, font=font, fill=0)

    return to_black_and_white(image)


def to_png(image: Image.Image) -> bytes:
    """Return the label as PNG file bytes."""
    buffer = io.BytesIO()
    # Store the resolution so apps size the label correctly.
    image.save(buffer, format="PNG", dpi=(DPI, DPI))
    return buffer.getvalue()


def item_label(item, **size) -> Image.Image:
    """Make an item label: Item ID as text and barcode. size goes to render."""
    return render(item["item_ref"], item["item_ref"], **size)


def component_label(component, code: str, **size) -> Image.Image:
    """Make a component label: part number as text, code (C-0001) as barcode."""
    return render(code, component["part_number"], **size)
