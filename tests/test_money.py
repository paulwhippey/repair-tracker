import pytest

from repair_tracker.money import format_pence, parse_pounds, pence_to_input


@pytest.mark.parametrize(
    ("text", "pence"),
    [
        ("12.50", 1250),
        ("12", 1200),
        ("0", 0),
        ("0.05", 5),
        ("12.5", 1250),
        ("£12.50", 1250),
        ("£1,234.5", 123450),
        ("  7.00  ", 700),
        ("100000", 10_000_000),
    ],
)
def test_parse_valid_amounts(text, pence):
    assert parse_pounds(text) == pence


@pytest.mark.parametrize(
    "text",
    [
        "",
        " ",
        "abc",
        "-1",
        "-0.50",
        "1.234",
        "1e3",
        "NaN",
        "inf",
        "£",
        "12.",
        ".5",
        "1 000",
        "100000.01",
    ],
)
def test_parse_rejects_bad_amounts(text):
    with pytest.raises(ValueError):
        parse_pounds(text)


def test_parsing_is_exact_where_floats_are_not():
    # 0.1 + 0.2 is 0.30000000000000004 as a float. In pence it is exact.
    assert parse_pounds("0.10") + parse_pounds("0.20") == parse_pounds("0.30")


@pytest.mark.parametrize(
    ("pence", "text"),
    [(0, "£0.00"), (5, "£0.05"), (1250, "£12.50"), (123456789, "£1,234,567.89"), (-250, "-£2.50")],
)
def test_format_pence(pence, text):
    assert format_pence(pence) == text


def test_pence_to_input_round_trips():
    for pence in (0, 5, 1250, 99999):
        assert parse_pounds(pence_to_input(pence)) == pence
