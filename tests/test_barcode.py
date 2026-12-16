# ruff: noqa: E501  (the known encodings are long strings of bars)
import pytest

from repair_tracker import barcode

# These strings were made by an independent Code 128 library (python-barcode) for text that
# does not contain "99", which that library gets wrong, and then confirmed to be the same
# bars. Labels made from this encoder were also read back with macOS's own barcode reader.
KNOWN = {
    "202612010001": "11010011100110010011101110010011010110011100110011011001101100110011001101100100111001101100011101011",
    "123456": "11010011100101100111001000101100011100010110100011011101100011101011",
    "12": "1101001110010110011100100110011101100011101011",
    "0000": "110100111001101100110011011001100110011001101100011101011",
    "A": "1101001000010100011000100010110001100011101011",
    "C-AB": "1101001000010001000110100110111001010001100010001011000111101101101100011101011",
    "Hello": "110100100001100010100010110010000110010100001100101000010001111010110010100001100011101011",
}


@pytest.mark.parametrize(("text", "expected"), KNOWN.items())
def test_known_encodings(text, expected):
    assert barcode.encode(text) == expected


def test_every_symbol_is_11_modules_of_three_bars_and_three_spaces():
    for value, pattern in enumerate(barcode._PATTERNS[:106]):
        assert len(pattern) == 6 and sum(map(int, pattern)) == 11, value
    assert barcode._PATTERNS[106] == "2331112"
    assert len(set(barcode._PATTERNS)) == 107  # no two symbols alike


def test_known_symbol_values_from_the_standard():
    assert barcode._modules(104) == "11010010000"  # start B
    assert barcode._modules(105) == "11010011100"  # start C
    assert barcode._modules(106) == "1100011101011"  # stop
    assert barcode._modules(0) == "11011001100"
    assert barcode._modules(99) == "10111011110"


def test_the_check_symbol_follows_the_standard():
    # Start C 105, then 20 26 12 01 00 01: 105 + 1*20 + 2*26 + 3*12 + 4*1 + 5*0 + 6*1 = 223.
    assert barcode.symbols("202612010001") == [105, 20, 26, 12, 1, 0, 1, 223 % 103]
    # Start B 104, then C=35 and -=13 and 0=16 and 1=17: 104 + 35 + 26 + 48 + 64 + 80 + 102.
    values = [35, 13, 16, 16, 16, 17]
    total = 104 + sum(i * v for i, v in enumerate(values, 1))
    assert barcode.symbols("C-0001") == [104, *values, total % 103]


def test_ninety_nine_pairs_are_data_not_a_switch():
    # "99" is value 99 in subset C. A library that mistakes it for the switch symbol drops it.
    assert barcode.symbols("2026129900") == [
        105,
        20,
        26,
        12,
        99,
        0,
        (105 + 20 + 52 + 36 + 396) % 103,
    ]
    assert barcode.symbols("99") == [105, 99, (105 + 99) % 103]


def test_digits_use_subset_c_and_anything_else_subset_b():
    assert barcode.symbols("202612010001")[0] == barcode.START_C
    assert barcode.symbols("C-0001")[0] == barcode.START_B
    assert barcode.symbols("123")[0] == barcode.START_B  # an odd number of digits


def test_widths_match_the_encoding():
    for text in ("202612010001", "C-0001", "R-42", "A"):
        assert len(barcode.encode(text)) == barcode.width_in_modules(text)
    assert barcode.width_in_modules("202612010001") == 101
    assert barcode.width_in_modules("C-0001") == 101


def test_it_starts_with_a_bar_ends_with_the_stop_pattern_and_has_only_ones_and_zeros():
    out = barcode.encode("C-0001")
    assert out[0] == "1" and out.endswith("1100011101011")
    assert set(out) <= {"0", "1"}


@pytest.mark.parametrize("text", ["", "x" * 41, "caf\u00e9", "tab\there", "line\nbreak"])
def test_text_that_cannot_be_encoded_is_refused(text):
    with pytest.raises(barcode.BarcodeError):
        barcode.encode(text)
