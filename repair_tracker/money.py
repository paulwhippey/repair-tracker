"""Money as whole pence. Floating point numbers cannot hold 0.10 exactly, so they are never used."""

import re

MAX_PENCE = 10_000_000  # 100,000 pounds
_AMOUNT = re.compile(r"^(\d+)(?:\.(\d{1,2}))?$")


def parse_pounds(text: str) -> int:
    """Turn what a person typed, such as '12.50' or '£1,200', into pence. Raises ValueError."""
    cleaned = text.strip().replace("£", "").replace(",", "").strip()
    match = _AMOUNT.match(cleaned)
    if match is None:
        raise ValueError("Enter an amount in pounds, such as 12.50.")
    pounds, fraction = match.group(1), (match.group(2) or "").ljust(2, "0")
    pence = int(pounds) * 100 + int(fraction)
    if pence > MAX_PENCE:
        raise ValueError("That amount is too large.")
    return pence


def format_pence(pence: int) -> str:
    pounds, rest = divmod(abs(pence), 100)
    return f"{'-' if pence < 0 else ''}£{pounds:,}.{rest:02d}"


def pence_to_input(pence: int) -> str:
    """Plain 12.50 text, with no currency sign, for a form field or a spreadsheet."""
    pounds, rest = divmod(abs(pence), 100)
    return f"{'-' if pence < 0 else ''}{pounds}.{rest:02d}"
