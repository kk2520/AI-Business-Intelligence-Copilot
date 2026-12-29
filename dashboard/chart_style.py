"""Colours, number formats and the common look of all charts."""

import pandas as pd
import plotly.graph_objects as go

# The four colours were checked together for colour blindness on white.
CHART_COLOR = "#1d6fd8"  # Blue: the main series
TEAL = "#14a098"  # A second actual series
SECOND_COLOR = "#eb6834"  # Orange: estimates and declines, never without a label
EARLIER_COLOR = "#8391a7"  # Grey and dashed: the earlier period
FADED_COLOR = "#bcd3f2"  # Bars that are not part of the chosen filter
GRID_COLOR = "#e9eef5"
TEXT_COLOR = "#43526b"
# One hue from light to dark, for heatmaps.
BLUE_SCALE = [[0, "#d6e6fb"], [0.5, "#1d6fd8"], [1, "#0b2f63"]]

# Plotly number formats. "s" shortens 1500 to 1.5k, but it also turns 0.3 into
# "300m" (milli), so values below 1 use plain decimals instead.
LARGE_NUMBER_FORMAT = ",.4~s"
SMALL_NUMBER_FORMAT = ".4~r"
PERCENT_FORMAT = ",.4~p"


def get_label_formats(values: pd.Series, is_percentage: bool) -> list[str]:
    """Return a Plotly label template for each bar."""
    if is_percentage:
        return [f"%{{x:{PERCENT_FORMAT}}}"] * len(values)
    return [
        f"%{{x:{SMALL_NUMBER_FORMAT if 0 < abs(v) < 1 else LARGE_NUMBER_FORMAT}}}"
        for v in values
    ]


def style_chart(chart: go.Figure, height: int | None = None) -> go.Figure:
    """Give a chart the common look: no own background, quiet grid, dark text."""
    chart.update_layout(
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        font_color=TEXT_COLOR, margin={"l": 8, "r": 8, "t": 16, "b": 8},
        hoverlabel={"bgcolor": "#ffffff", "font_color": "#152238"},
    )  # fmt: skip
    if height:
        chart.update_layout(height=height)
    chart.update_xaxes(gridcolor=GRID_COLOR, zerolinecolor="#c9d3e0")
    chart.update_yaxes(gridcolor=GRID_COLOR, zerolinecolor="#c9d3e0")
    return chart
