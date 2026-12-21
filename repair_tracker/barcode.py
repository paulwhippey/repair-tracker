"""Code 128 barcodes, for the labels and the USB scanner.
Digit-only codes of even length use subset C, anything else uses subset B.
The result is a string of modules ("1" bar, "0" space), without the quiet zone.
"""

# Bar and space widths of each symbol, starting with a bar. Index is the symbol value.
# 103 to 105 are start symbols and 106 is stop.
_PATTERNS = (
    "212222 222122 222221 121223 121322 131222 122213 122312 132212 221213"
    " 221312 231212 112232 122132 122231 113222 123122 123221 223211 221132"
    " 221231 213212 223112 312131 311222 321122 321221 312212 322112 322211"
    " 212123 212321 232121 111323 131123 131321 112313 132113 132311 211313"
    " 231113 231311 112133 112331 132131 113123 113321 133121 313121 211331"
    " 231131 213113 213311 213131 311123 311321 331121 312113 312311 332111"
    " 314111 221411 431111 111224 111422 121124 121421 141122 141221 112214"
    " 112412 122114 122411 142112 142211 241211 221114 413111 241112 134111"
    " 111242 121142 121241 114212 124112 124211 411212 421112 421211 212141"
    " 214121 412121 111143 111341 131141 114113 114311 411113 411311 113141"
    " 114131 311141 411131 211412 211214 211232 2331112"
).split()

START_B = 104
START_C = 105
STOP = 106
SWITCH_TO_C = 99  # not used: a code stays in one subset
MODULES_PER_SYMBOL = 11
STOP_MODULES = 13
MAX_LENGTH = 40  # longer than any code the app makes


class BarcodeError(ValueError):
    """The text cannot be made into a barcode."""


def _modules(symbol: int) -> str:
    """Return the modules of one symbol ("1" bar, "0" space): 11, or 13 for stop."""
    pieces = []
    bar = True
    for width in _PATTERNS[symbol]:
        pieces.append(("1" if bar else "0") * int(width))
        bar = not bar
    return "".join(pieces)


def symbols(text: str) -> list[int]:
    """Return the symbol values for the text, from start to check symbol (no stop).

    Raises BarcodeError if the text is empty, too long, or not plain printable characters.
    """
    if not text or len(text) > MAX_LENGTH:
        raise BarcodeError(f"A barcode needs 1 to {MAX_LENGTH} characters.")
    if any(not 32 <= ord(character) <= 126 for character in text):
        raise BarcodeError("A barcode can hold only plain letters, digits and punctuation.")
    # Subset C packs two digits per symbol. Subset B is one symbol per character, code less 32.
    if text.isdigit() and len(text) % 2 == 0:
        values = [START_C] + [int(text[start : start + 2]) for start in range(0, len(text), 2)]
    else:
        values = [START_B] + [ord(character) - 32 for character in text]
    # Check symbol: start value plus each symbol times its position, modulo 103.
    check = (
        values[0] + sum(position * value for position, value in enumerate(values[1:], 1))
    ) % 103
    return [*values, check]


def encode(text: str) -> str:
    """Return the barcode as a string of modules, "1" for a bar and "0" for a space."""
    return "".join(_modules(value) for value in symbols(text)) + _modules(STOP)


def width_in_modules(text: str) -> int:
    """Return the barcode width in modules, without the quiet zones."""
    return len(symbols(text)) * MODULES_PER_SYMBOL + STOP_MODULES
