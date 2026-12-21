"""The colour schemes that can be chosen on the Config page.

A scheme changes four colours: the accent (header, buttons and the current stage), a pale tint
of it, a chip colour for tags and badges, and the page background. Colours that mean something,
such as green for done, red for a loss and amber for a warning, are not part of a scheme.

The same values are written in static/style.css, because the page's content security policy
does not allow styles written into the page. A test checks that the two agree. Every accent
has been checked to give white text at least 4.5 to 1 contrast (the WCAG AA level), and the
tests check that again.
"""

DEFAULT = "slate"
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
    return isinstance(name, str) and name in SCHEMES


def choose(name) -> str:
    """The scheme to use for a stored value: the value if it is a scheme, otherwise the default.
    A value that is missing or not one of the names is never used in a page."""
    return name if valid(name) else DEFAULT


def _luminance(colour: str) -> float:
    channels = [int(colour[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = (c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(first: str, second: str) -> float:
    """The WCAG contrast ratio of two #rrggbb colours, from 1 to 21."""
    high, low = sorted((_luminance(first), _luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)
