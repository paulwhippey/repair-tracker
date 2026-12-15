"""Bar charts drawn as SVG by the server.

There is no charting library and no JavaScript. The app's security policy blocks inline
style attributes, so nothing here sets a colour directly. Every shape carries a CSS class, and
the colours are in the stylesheet.

A chart is a picture of numbers that are also shown in a table beside it, which is what
someone who cannot see the picture should read. The picture has a title and a description for
screen readers, and each bar has a tooltip with its exact value.

Money is whole pence, as everywhere else, and is only turned into pounds for display.
"""

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from markupsafe import Markup

from .money import format_pence

WIDTH, HEIGHT = 960, 300
LEFT, RIGHT, TOP, BOTTOM = 64, 12, 36, 34
GROUP_FILL = 0.8  # how much of each month's width the bars use. The rest is space between months


@dataclass(frozen=True)
class Series:
    name: str
    css: str  # the class that colours its bars, such as "bar-in"
    values: Sequence[int]


def nice_scale(low: int, high: int, min_step: int = 1, target: int = 5) -> tuple[int, int, int]:
    """A tidy range for an axis, as (low, high, step).

    The range always includes zero. The step is 1, 2 or 5 times a power of ten, and never below
    min_step, so a money axis does not count in single pence.
    """
    low, high = min(low, 0), max(high, 0)
    span = high - low
    if span == 0:
        return 0, min_step * 4, min_step
    raw = span / target
    magnitude = 10 ** math.floor(math.log10(raw))
    step = next(m * magnitude for m in (1, 2, 5, 10) if m * magnitude >= raw)
    step = max(int(step), min_step)
    floor_low = (low // step) * step
    ceil_high = -(-high // step) * step
    return floor_low, ceil_high, step


def axis_money(value: int, step: int) -> str:
    """A label on a money axis: whole pounds when the steps are whole pounds."""
    sign = "-" if value < 0 else ""
    pounds, pence = divmod(abs(value), 100)
    if step % 100 == 0:
        return f"{sign}\u00a3{pounds:,}"
    return f"{sign}\u00a3{pounds:,}.{pence:02d}"


def axis_count(value: int, step: int) -> str:
    return f"{value:,}"


def _n(value: float) -> str:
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
    """Draw bars grouped by label, one bar per series. Negative values hang below zero.

    chart_id must be different for each chart on a page, as it ties the title to the picture.
    With signed=True there is one series, and each bar is coloured by whether it is above or
    below zero.
    """
    if not series or any(len(s.values) != len(labels) for s in series):
        raise ValueError("Every series needs one value for each label.")
    if signed and len(series) != 1:
        raise ValueError("A signed chart has exactly one series.")

    fmt_axis: Callable[[int, int], str] = axis_money if money else axis_count
    fmt_value: Callable[[int], str] = format_pence if money else (lambda v: f"{v:,}")
    every = [v for s in series for v in s.values]
    low, high, step = nice_scale(min(every), max(every), min_step=100 if money else 1)

    plot_l, plot_r = LEFT, WIDTH - RIGHT
    plot_t, plot_b = TOP, HEIGHT - BOTTOM

    def y(value: float) -> float:
        return plot_t + (high - value) / (high - low) * (plot_b - plot_t)

    parts: list[Markup] = []
    safe_id = "".join(ch for ch in chart_id if ch.isalnum() or ch in "-_")
    # Each piece is built from a fixed template, and Markup.format escapes every value put into
    # it, so a title or a label with markup in it cannot become markup in the picture.
    parts.append(
        Markup(
            '<svg class="chart" viewBox="0 0 {w} {h}" role="img" '
            'aria-labelledby="{i}-title {i}-desc">'
            '<title id="{i}-title">{title}</title><desc id="{i}-desc">{desc}</desc>'
        ).format(w=WIDTH, h=HEIGHT, i=safe_id, title=title, desc=description)
    )

    # Grid lines and the numbers down the left.
    for tick in range(low, high + 1, step):
        yy = y(tick)
        parts.append(
            Markup('<line class="{c}" x1="{l}" x2="{r}" y1="{y}" y2="{y}"/>').format(
                c="axis" if tick == 0 else "grid", l=plot_l, r=plot_r, y=_n(yy)
            )
        )
        parts.append(
            Markup('<text class="tick" x="{x}" y="{y}" text-anchor="end">{t}</text>').format(
                x=plot_l - 6, y=_n(yy + 4), t=fmt_axis(tick, step)
            )
        )

    # The bars.
    count = len(labels)
    group_w = (plot_r - plot_l) / count
    inner = group_w * GROUP_FILL
    bar_w = inner / len(series)
    zero_y = y(0)
    for index, label in enumerate(labels):
        left = plot_l + index * group_w + (group_w - inner) / 2
        for position, one in enumerate(series):
            value = one.values[index]
            if value == 0:
                continue
            top = min(y(value), zero_y)
            height = abs(y(value) - zero_y)
            if signed:
                css = "bar-gain" if value > 0 else "bar-loss"
                what = "Profit" if value > 0 else "Loss"
                tip = f"{label}: {what} {fmt_value(abs(value))}"
            else:
                css = one.css
                tip = f"{label}, {one.name}: {fmt_value(value)}"
            parts.append(
                Markup(
                    '<rect class="{c}" x="{x}" y="{y}" width="{w}" height="{h}">'
                    "<title>{tip}</title></rect>"
                ).format(
                    c=css,
                    x=_n(left + position * bar_w),
                    y=_n(top),
                    w=_n(bar_w - 1),
                    h=_n(height),
                    tip=tip,
                )
            )
        centre = plot_l + index * group_w + group_w / 2
        parts.append(
            Markup('<text class="label" x="{x}" y="{y}" text-anchor="middle">{t}</text>').format(
                x=_n(centre), y=plot_b + 20, t=label
            )
        )

    # The key, along the top.
    if signed:
        key = [("Profit", "bar-gain"), ("Loss", "bar-loss")]
    else:
        key = [(one.name, one.css) for one in series]
    x = plot_l
    for name, css in key:
        parts.append(
            Markup(
                '<rect class="{c}" x="{x}" y="10" width="12" height="12"/>'
                '<text class="key" x="{tx}" y="21">{n}</text>'
            ).format(c=css, x=x, tx=x + 18, n=name)
        )
        x += 18 + 8 * len(name) + 24

    parts.append(Markup("</svg>"))
    return Markup("").join(parts)
