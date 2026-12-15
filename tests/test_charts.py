import re
import xml.etree.ElementTree as ET

import pytest

from repair_tracker import charts
from repair_tracker.charts import Series

MONTHS = ["Jan", "Feb", "Mar", "Apr"]


def parse(svg):
    return ET.fromstring(str(svg))


def rects(root, css=None):
    found = [e for e in root.iter("rect") if e.get("height") != "12"]  # not the key swatches
    return [e for e in found if css is None or e.get("class") == css]


def tip(rect):
    return rect.find("title").text


def draw(values_a, values_b=None, **kw):
    series = [Series("Money in", "bar-in", values_a)]
    if values_b is not None:
        series.append(Series("Money out", "bar-out", values_b))
    return charts.bar_chart("c1", "A title", "A description", MONTHS, series, **kw)


# --- the scale ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("low", "high", "min_step", "expected"),
    [
        (0, 0, 1, (0, 4, 1)),  # nothing at all still gets an axis
        (0, 0, 100, (0, 400, 100)),
        (0, 10, 1, (0, 10, 2)),
        (0, 9, 1, (0, 10, 2)),
        (0, 100, 1, (0, 100, 20)),
        (0, 23456, 100, (0, 25000, 5000)),
        (0, 1234, 100, (0, 1500, 500)),
        (-5000, 20000, 100, (-5000, 20000, 5000)),
        (-100, 0, 100, (-100, 0, 100)),
        (3, 17, 1, (0, 20, 5)),  # a range that does not include zero is stretched to include it
    ],
)
def test_nice_scale(low, high, min_step, expected):
    assert charts.nice_scale(low, high, min_step) == expected


@pytest.mark.parametrize("high", [1, 7, 99, 100, 101, 999, 12345, 250000, 10**7])
@pytest.mark.parametrize("low", [0, -1, -450, -99999])
def test_the_scale_always_covers_the_data_with_a_tidy_step(low, high):
    lo, hi, step = charts.nice_scale(low, high, min_step=1)
    assert lo <= low and hi >= high and lo <= 0 <= hi
    assert lo % step == 0 and hi % step == 0
    assert re.fullmatch(r"[125]0*", str(step)), step  # 1, 2 or 5 times a power of ten
    assert 1 <= (hi - lo) // step <= 12  # a sensible number of lines


def test_a_money_axis_never_steps_in_pennies():
    assert charts.nice_scale(0, 30, min_step=100)[2] == 100


@pytest.mark.parametrize(
    ("value", "step", "text"),
    [
        (0, 100, "\u00a30"),
        (150000, 50000, "\u00a31,500"),
        (-250000, 50000, "-\u00a32,500"),
        (1250, 50, "\u00a312.50"),
        (-5, 5, "-\u00a30.05"),
    ],
)
def test_axis_money(value, step, text):
    assert charts.axis_money(value, step) == text


# --- the drawing ----------------------------------------------------------------------


def test_the_picture_is_well_formed_and_has_a_title_and_description_for_screen_readers():
    root = parse(draw([100, 200, 300, 400]))
    assert root.tag == "svg" and root.get("role") == "img"
    assert root.get("viewBox") == "0 0 960 300"
    labelled = root.get("aria-labelledby").split()
    ids = {e.get("id"): e.text for e in root.iter() if e.get("id")}
    assert [ids[i] for i in labelled] == ["A title", "A description"]


def test_every_bar_has_a_tooltip_with_its_exact_value():
    root = parse(draw([123456, 0, 5, 0], [250000, 0, 0, 100]))
    tips = [tip(r) for r in rects(root)]
    assert "Jan, Money in: \u00a31,234.56" in tips
    assert "Jan, Money out: \u00a32,500.00" in tips
    assert "Mar, Money in: \u00a30.05" in tips
    assert "Apr, Money out: \u00a31.00" in tips
    assert len(tips) == 4  # the zero values are not drawn


def test_a_longer_bar_is_taller_and_it_stands_on_the_zero_line():
    root = parse(draw([1000, 2000, 4000, 0]))
    bars = rects(root, "bar-in")
    heights = [float(b.get("height")) for b in bars]
    assert heights[0] < heights[1] < heights[2]
    assert heights[1] == pytest.approx(heights[0] * 2, rel=0.01)
    zero = next(float(e.get("y1")) for e in root.iter("line") if e.get("class") == "axis")
    for bar in bars:
        assert float(bar.get("y")) + float(bar.get("height")) == pytest.approx(zero, abs=0.2)


def test_a_negative_value_hangs_below_the_zero_line():
    root = parse(draw([5000, -3000, 0, 2000]))
    zero = next(float(e.get("y1")) for e in root.iter("line") if e.get("class") == "axis")
    up, down = rects(root)[0], rects(root)[1]
    assert float(up.get("y")) < zero  # above it
    assert float(down.get("y")) == pytest.approx(zero, abs=0.2)  # starts at it and goes down
    assert float(down.get("y")) + float(down.get("height")) > zero


def test_bars_stay_inside_the_picture():
    root = parse(draw([-90000, 10**6, 5, 0], [10**6, -(10**6), 0, 3]))
    for bar in rects(root):
        x, y = float(bar.get("x")), float(bar.get("y"))
        w, h = float(bar.get("width")), float(bar.get("height"))
        assert 0 <= x and x + w <= charts.WIDTH
        assert 0 <= y and y + h <= charts.HEIGHT - charts.BOTTOM + 0.5


def test_each_series_has_its_own_colour_class_and_there_is_a_key():
    root = parse(draw([100, 100, 100, 100], [200, 200, 200, 200]))
    assert len(rects(root, "bar-in")) == 4 and len(rects(root, "bar-out")) == 4
    key = [e.text for e in root.iter("text") if e.get("class") == "key"]
    assert key == ["Money in", "Money out"]


def test_months_are_labelled_along_the_bottom_in_order():
    root = parse(draw([1, 2, 3, 4]))
    labels = [e.text for e in root.iter("text") if e.get("class") == "label"]
    assert labels == MONTHS
    xs = [float(e.get("x")) for e in root.iter("text") if e.get("class") == "label"]
    assert xs == sorted(xs)


def test_a_chart_of_nothing_still_draws_an_axis():
    root = parse(draw([0, 0, 0, 0]))
    assert rects(root) == []
    assert [e.text for e in root.iter("text") if e.get("class") == "tick"][0] == "\u00a30"


def test_a_signed_chart_colours_bars_by_gain_or_loss_and_says_which_in_the_tooltip():
    series = [Series("Profit", "ignored", [5000, -2000, 0, 100])]
    root = parse(charts.bar_chart("p", "T", "D", MONTHS, series, signed=True))
    assert len(rects(root, "bar-gain")) == 2 and len(rects(root, "bar-loss")) == 1
    assert "Feb: Loss \u00a320.00" in [tip(r) for r in rects(root)]
    assert "Jan: Profit \u00a350.00" in [tip(r) for r in rects(root)]
    assert [e.text for e in root.iter("text") if e.get("class") == "key"] == ["Profit", "Loss"]


def test_a_count_chart_uses_plain_numbers_not_pounds():
    series = [Series("Acquired", "bar-in", [3, 12, 0, 7])]
    root = parse(charts.bar_chart("n", "T", "D", MONTHS, series, money=False))
    assert "\u00a3" not in str(charts.bar_chart("n", "T", "D", MONTHS, series, money=False))
    assert "Feb, Acquired: 12" in [tip(r) for r in rects(root)]


# --- safety ---------------------------------------------------------------------------


def test_markup_in_a_title_label_or_series_name_is_escaped_not_drawn():
    evil = "<script>alert(1)</script>"
    series = [Series(evil, "bar-in", [1, 2, 3, 4])]
    svg = str(charts.bar_chart("x", evil, evil, [evil, "b", "c", "d"], series))
    assert "<script" not in svg
    assert svg.count("&lt;script&gt;") >= 4
    ET.fromstring(svg)  # and it is still well formed


def test_no_inline_styles_or_scripts_because_the_security_policy_blocks_them():
    svg = str(draw([100, -50, 20, 0], [10, 20, 30, 40]))
    assert (
        " style=" not in svg
        and "<style" not in svg
        and "<script" not in svg
        and "onclick" not in svg
    )


def test_the_chart_id_cannot_break_out_of_its_attribute():
    svg = str(charts.bar_chart('a" onload="x', "T", "D", MONTHS, [Series("s", "c", [1, 2, 3, 4])]))
    assert 'onload="x' not in svg
    ET.fromstring(svg)


@pytest.mark.parametrize(
    "bad",
    [
        {"series": []},
        {"series": [Series("s", "c", [1, 2, 3])]},  # one value too few
    ],
)
def test_wrong_shaped_data_is_refused(bad):
    with pytest.raises(ValueError):
        charts.bar_chart("x", "T", "D", MONTHS, bad["series"])


def test_a_signed_chart_needs_exactly_one_series():
    two = [Series("a", "c", [1, 2, 3, 4]), Series("b", "c", [1, 2, 3, 4])]
    with pytest.raises(ValueError):
        charts.bar_chart("x", "T", "D", MONTHS, two, signed=True)
