"""Label images for the Nelko P21 printer: a QR code and a few lines of text.

The P21 prints at 203 dots per inch with a print head 96 dots (12 mm) wide, and a 14 x 40 mm
label is 320 dots long. A label is drawn the way it reads on the item, 320 wide and 96 high,
as pure black and white, because the printer has no grey. It can also be turned on its side,
96 wide and 320 high, which is the shape the printer is sent.

The QR code holds a short web address that opens the item or component, so the phone's normal
camera can read it. The Item ID and the code are also printed in words, because they are what
a person checks by eye.
"""

import io

import segno
from PIL import Image, ImageDraw, ImageFont

DPI = 203
QUIET_MODULES = 2  # blank squares around the code. The standard says 4, but 2 reads fine
MIN_MODULE_DOTS = 3  # a QR square smaller than this prints too fine to scan reliably
PAD = 3


class LabelError(ValueError):
    """The label cannot be made, for example because the web address is too long."""


def qr_matrix(url: str):
    # error="l" is the lowest error correction, which gives the smallest code. boost_error is
    # off because segno would otherwise spend spare room on more correction and grow the code.
    return segno.make(url, error="l", boost_error=False, micro=False).matrix


def module_size(url: str, height: int) -> int:
    """How many dots each QR square gets on a label of this height. Raises LabelError."""
    count = len(qr_matrix(url)) + 2 * QUIET_MODULES
    size = (height - 2 * PAD) // count
    if size < MIN_MODULE_DOTS:
        raise LabelError(
            f"The web address {url} is too long to make a QR code that can be scanned on a "
            f"label this size. Use a shorter address in the base URL setting."
        )
    return size


def _font(size: int):
    # Pillow 10.1 and later carry a built-in scalable font, so no font file is needed.
    return ImageFont.load_default(size=size)


def _fit(draw, text: str, max_width: int, start_size: int, min_size: int):
    """The largest font that fits the text in the width, or the text cut short if none does."""
    for size in range(start_size, min_size - 1, -1):
        font = _font(size)
        if draw.textlength(text, font=font) <= max_width:
            return text, font
    font = _font(min_size)
    while text and draw.textlength(text + "...", font=font) > max_width:
        text = text[:-1]
    return text + "...", font


def to_black_and_white(image: Image.Image) -> Image.Image:
    """Cut each dot to black or white at the halfway point.

    Converting with Pillow's default would scatter dots to imitate grey, which prints as
    speckle around the text. A plain cut keeps the edges clean.
    """
    return image.point(lambda value: 255 if value > 127 else 0).convert("1")


def render(
    url: str,
    lines: list[tuple[str, int]],
    length: int = 320,
    height: int = 96,
    rotate: str | None = None,
) -> Image.Image:
    """Draw a label. lines is a list of (text, biggest font size), top to bottom.

    rotate is None for the label as it reads, or "cw" or "ccw" to turn it a quarter turn
    into the shape the printer is sent.
    """
    if not (64 <= height <= 400 and 128 <= length <= 1200):
        raise LabelError("The label size is outside what the printer can print.")
    matrix = qr_matrix(url)
    module = module_size(url, height)
    count = len(matrix) + 2 * QUIET_MODULES

    image = Image.new("L", (length, height), 255)
    draw = ImageDraw.Draw(image)

    # The QR code, on the left, centred top to bottom.
    code_size = count * module
    left = PAD
    top = (height - code_size) // 2
    for row, cells in enumerate(matrix):
        for column, cell in enumerate(cells):
            if cell:
                x = left + (column + QUIET_MODULES) * module
                y = top + (row + QUIET_MODULES) * module
                draw.rectangle([x, y, x + module - 1, y + module - 1], fill=0)

    # The text, to its right.
    text_left = left + code_size + 4
    max_width = length - text_left - PAD
    fitted = []
    for text, size in lines:
        if text:
            fitted.append(_fit(draw, text, max_width, size, 14))
    heights = [font.getbbox("Hg")[3] - font.getbbox("Hg")[1] for _, font in fitted]
    gap = max(2, (height - 2 * PAD - sum(heights)) // (len(fitted) + 1)) if fitted else 0
    y = PAD + gap
    for (text, font), line_height in zip(fitted, heights, strict=True):
        top_offset = font.getbbox("Hg")[1]
        draw.text((text_left, y - top_offset), text, font=font, fill=0)
        y += line_height + gap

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


def item_label(url: str, item, code: str, **size) -> Image.Image:
    make_model = " ".join(part for part in (item["make"], item["model"]) if part)
    return render(url, [(item["item_ref"], 34), (code, 24), (make_model, 22)], **size)


def component_label(url: str, component, code: str, **size) -> Image.Image:
    detail = component["location"] or component["description"]
    return render(url, [(component["part_number"], 34), (code, 24), (detail, 22)], **size)
