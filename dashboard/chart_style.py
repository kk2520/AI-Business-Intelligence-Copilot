"""Colours and number formats shared by all charts."""

import pandas as pd

CHART_COLOR = "#257de0"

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
