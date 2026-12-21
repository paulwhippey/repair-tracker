"""The colour schemes that can be chosen on the Config page.
Each scheme sets four colours: accent, accent tint, chip and page background.
The same values are in static/style.css and must match them (a test checks this).
Every accent must give white text a contrast of at least 4.5 (WCAG AA).
"""

DEFAULT = "slate"
# The name of the stored setting that holds the chosen scheme.
SETTING = "theme"

# name: (label, accent, accent tint, chip, page background)
SCHEMES: dict[str, tuple[str, str, str, str, str]] = {
    "slate": ("Slate (the original)", "#1f3a4d", "#e8eff5", "#dde4ea", "#f6f6f4"),
    "blue": ("Blue", "#1d4f91", "#e6eefa", "#d6e3f5", "#f4f6fa"),
    "teal": ("Teal", "#14606b", "#e3f2f4", "#cfe6e9", "#f3f8f8"),
    "green": ("Green", "#1f5c3a", "#e7f3ec", "#d3e8dc", "#f4f7f4"),
    "purple": ("Purple", "#53357a", "#efe9f7", "#e0d5ee", "#f7f5fa"),
    "burgundy": ("Burgundy", "#7a1f3d", "#f8e9ee", "#efd5dd", "#faf5f6"),
    "charcoal": ("Charcoal", "#2b2b2b", "#ececec", "#dcdcdc", "#f5f5f5"),
}


def valid(name) -> bool:
    """Say whether name is the name of a colour scheme."""
    return isinstance(name, str) and name in SCHEMES


def choose(name) -> str:
    """Return the stored scheme name if it is valid, otherwise the default."""
    return name if valid(name) else DEFAULT


def _luminance(colour: str) -> float:
    """Work out how light a #rrggbb colour is, from 0 (black) to 1 (white), as WCAG defines it."""
    # Skip the "#", then read red, green and blue as two hex digits each.
    channels = [int(colour[start : start + 2], 16) / 255 for start in (1, 3, 5)]
    # Convert screen values to linear light.
    red, green, blue = (
        value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4
        for value in channels
    )
    # Weights reflect how strongly the eye sees each colour.
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def contrast(first: str, second: str) -> float:
    """Work out the WCAG contrast ratio of two #rrggbb colours, from 1 to 21."""
    # The 0.05 is part of the WCAG formula and avoids dividing by zero.
    high, low = sorted((_luminance(first), _luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)
