"""Bar charts drawn as SVG on the server, with no JavaScript or inline styles.
Colours come from CSS classes. Each chart has a title, a description and a tooltip per bar.
Money is whole pence and is only turned into pounds for display.
"""

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from markupsafe import Markup

from .money import format_pence

# Chart size in SVG units (it scales to the page, so not pixels).
WIDTH, HEIGHT = 960, 300
# Space around the plot: numbers on the left, key on top, labels at the bottom.
LEFT, RIGHT, TOP, BOTTOM = 64, 12, 36, 34
# Share of each label's width used by bars. The rest is a gap.
GROUP_FILL = 0.8


@dataclass(frozen=True)
class Series:
    """One set of bars: a name for the key, a CSS colour class and a value per label."""

    name: str
    css: str  # CSS class, such as "bar-in"
    values: Sequence[int]


def nice_scale(low: int, high: int, min_step: int = 1, target: int = 5) -> tuple[int, int, int]:
    """Pick a tidy axis range, returned as (low, high, step).

    The range includes zero. The step is 1, 2 or 5 times a power of ten, at least min_step.
    """
    low, high = min(low, 0), max(high, 0)
    span = high - low
    if span == 0:
        return 0, min_step * 4, min_step
    # Round the step for about `target` grid lines up to 1, 2, 5 or 10 times a power of ten.
    raw = span / target
    magnitude = 10 ** math.floor(math.log10(raw))
    step = next(multiple * magnitude for multiple in (1, 2, 5, 10) if multiple * magnitude >= raw)
    step = max(int(step), min_step)
    # Round the ends outwards to whole steps. -(-x // n) rounds up.
    floor_low = (low // step) * step
    ceil_high = -(-high // step) * step
    return floor_low, ceil_high, step


def axis_money(value: int, step: int) -> str:
    """Format a money axis label, in whole pounds when the step is whole pounds."""
    sign = "-" if value < 0 else ""
    pounds, pence = divmod(abs(value), 100)
    if step % 100 == 0:
        return f"{sign}\u00a3{pounds:,}"
    return f"{sign}\u00a3{pounds:,}.{pence:02d}"


def axis_count(value: int, step: int) -> str:
    """Format a count axis label with thousands separators. The step is unused."""
    return f"{value:,}"


def _one_decimal(value: float) -> str:
    """Format a coordinate to one decimal place."""
    return f"{value:.1f}"


def bar_chart(
    chart_id: str,
    title: str,
    description: str,
    labels: Sequence[str],
    series: Sequence[Series],
    *,
    money: bool = True,
    signed: bool = False,
) -> Markup:
    """Draw bars grouped by label, one per series. Negative values hang below zero.

    chart_id must be unique on the page. With signed=True, use one series: bars are coloured
    by gain or loss. Raises ValueError if the series do not match the labels.
    """
    if not series or any(len(one.values) != len(labels) for one in series):
        raise ValueError("Every series needs one value for each label.")
    if signed and len(series) != 1:
        raise ValueError("A signed chart has exactly one series.")

    format_axis: Callable[[int, int], str] = axis_money if money else axis_count
    format_value: Callable[[int], str] = format_pence if money else (lambda value: f"{value:,}")
    every = [value for one in series for value in one.values]
    low, high, step = nice_scale(min(every), max(every), min_step=100 if money else 1)

    plot_left, plot_right = LEFT, WIDTH - RIGHT
    plot_top, plot_bottom = TOP, HEIGHT - BOTTOM

    # Vertical position of a value. SVG counts down from the top.
    def y_position(value: float) -> float:
        return plot_top + (high - value) / (high - low) * (plot_bottom - plot_top)

    parts: list[Markup] = []
    # Keep only characters that are safe in an attribute.
    safe_id = "".join(
        character for character in chart_id if character.isalnum() or character in "-_"
    )
    # Markup.format escapes every value, so a title or label cannot inject markup.
    parts.append(
        Markup(
            '<svg class="chart" viewBox="0 0 {w} {h}" role="img" '
            'aria-labelledby="{i}-title {i}-desc">'
            '<title id="{i}-title">{title}</title><desc id="{i}-desc">{desc}</desc>'
        ).format(w=WIDTH, h=HEIGHT, i=safe_id, title=title, desc=description)
    )

    # Grid lines and axis numbers.
    for tick in range(low, high + 1, step):
        tick_y = y_position(tick)
        parts.append(
            Markup('<line class="{c}" x1="{l}" x2="{r}" y1="{y}" y2="{y}"/>').format(
                c="axis" if tick == 0 else "grid",
                l=plot_left,
                r=plot_right,
                y=_one_decimal(tick_y),
            )
        )
        parts.append(
            Markup('<text class="tick" x="{x}" y="{y}" text-anchor="end">{t}</text>').format(
                x=plot_left - 6, y=_one_decimal(tick_y + 4), t=format_axis(tick, step)
            )
        )

    # One group per label, with the series bars side by side. Bars start at the zero line.
    count = len(labels)
    group_width = (plot_right - plot_left) / count
    inner = group_width * GROUP_FILL
    bar_width = inner / len(series)
    zero_y = y_position(0)
    for index, label in enumerate(labels):
        left = plot_left + index * group_width + (group_width - inner) / 2
        for position, one in enumerate(series):
            value = one.values[index]
            if value == 0:
                continue
            # The top edge is whichever end is higher up the page.
            top = min(y_position(value), zero_y)
            height = abs(y_position(value) - zero_y)
            if signed:
                css = "bar-gain" if value > 0 else "bar-loss"
                what = "Profit" if value > 0 else "Loss"
                tip = f"{label}: {what} {format_value(abs(value))}"
            else:
                css = one.css
                tip = f"{label}, {one.name}: {format_value(value)}"
            parts.append(
                Markup(
                    '<rect class="{c}" x="{x}" y="{y}" width="{w}" height="{h}">'
                    "<title>{tip}</title></rect>"
                ).format(
                    c=css,
                    x=_one_decimal(left + position * bar_width),
                    y=_one_decimal(top),
                    w=_one_decimal(bar_width - 1),
                    h=_one_decimal(height),
                    tip=tip,
                )
            )
        centre = plot_left + index * group_width + group_width / 2
        parts.append(
            Markup('<text class="label" x="{x}" y="{y}" text-anchor="middle">{t}</text>').format(
                x=_one_decimal(centre), y=plot_bottom + 20, t=label
            )
        )

    if signed:
        key = [("Profit", "bar-gain"), ("Loss", "bar-loss")]
    else:
        key = [(one.name, one.css) for one in series]
    # Each entry is a coloured square and a name. Name width is estimated at 8 units a character.
    key_x = plot_left
    for name, css in key:
        parts.append(
            Markup(
                '<rect class="{c}" x="{x}" y="10" width="12" height="12"/>'
                '<text class="key" x="{tx}" y="21">{n}</text>'
            ).format(c=css, x=key_x, tx=key_x + 18, n=name)
        )
        key_x += 18 + 8 * len(name) + 24

    parts.append(Markup("</svg>"))
    return Markup("").join(parts)
