"""Forecast a KPI and show how good such forecasts were in the past.

Several simple methods compete on past data. A method only wins when it clearly beats
the baseline ("the same as last time"), so a complicated forecast needs a reason.

No future data leaks into a test: every test forecast is made with only the values that
were known at that moment, including the choice of the smoothing settings.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from itertools import product

import numpy as np
import pandas as pd

from src import kpis

SEASONS: dict[str, int] = {"day": 7, "week": 52, "month": 12, "quarter": 4, "year": 1}
MAX_HORIZON: dict[str, int] = {"day": 60, "week": 26, "month": 12, "quarter": 8, "year": 3}
MIN_TRAINING = 6  # Periods that every test forecast can learn from.
MAX_TESTS = 10
MIN_TESTS = 3  # With fewer tests, one lucky forecast could decide the choice.
CLEAR_WIN = 0.95  # A method must reduce the baseline's error by at least 5%.
Z_80 = 1.2816  # An 80% range of a normal distribution reaches this many deviations.

Method = Callable[[np.ndarray, int, int], np.ndarray | None]


class ForecastError(Exception):
    """A forecast is not possible. The message is safe to show and says why."""


@dataclass(frozen=True)
class Accuracy:
    """Average errors of test forecasts. Lower is better."""

    mae: float  # Average size of the error, in the unit of the KPI
    rmse: float  # Like MAE, but large errors weigh more
    mape: float | None  # Average error in percent; None when a value is near zero
    tests: int  # Number of compared values


@dataclass(frozen=True)
class Forecast:
    history: pd.DataFrame  # period, value
    future: pd.DataFrame  # period, forecast, low, high
    method: str
    baseline: str
    reason: str
    comparison: pd.DataFrame  # method, mae: the errors that decided the choice
    final_test: Accuracy | None  # On the newest periods, which had no say in the choice
    baseline_test: Accuracy | None
    test_values: pd.DataFrame  # period, actual, forecast, baseline of the final test
    notes: list[str] = field(default_factory=list)


# --------------------------------------------------------------------------
# Methods: (known values, periods ahead, season length) -> forecast or None
# --------------------------------------------------------------------------


def _last_value(y: np.ndarray, horizon: int, season: int) -> np.ndarray:
    return np.full(horizon, y[-1])


def _recent_average(y: np.ndarray, horizon: int, season: int) -> np.ndarray | None:
    window = season if 1 < season <= 12 else 6
    return np.full(horizon, y[-window:].mean()) if len(y) >= window else None


def _drift(y: np.ndarray, horizon: int, season: int) -> np.ndarray | None:
    """Continue the straight line from the first to the last value."""
    if len(y) < MIN_TRAINING:
        return None
    return y[-1] + (y[-1] - y[0]) / (len(y) - 1) * np.arange(1, horizon + 1)


def _same_season(y: np.ndarray, horizon: int, season: int) -> np.ndarray | None:
    if season < 2 or len(y) < season:
        return None
    return np.resize(y[-season:], horizon)


def _same_season_with_growth(y: np.ndarray, horizon: int, season: int) -> np.ndarray | None:
    """Last season, multiplied by the recent growth compared with a season earlier."""
    repeated = _same_season(y, horizon, season)
    window = min(season, len(y) - season)
    if repeated is None or window < max(2, season // 4):
        return None
    before = y[-season - window : -season].sum()
    if before <= 0 or y[-window:].sum() <= 0:
        return None
    # A few unusual periods should not double the forecast.
    return repeated * np.clip(y[-window:].sum() / before, 0.5, 2.0)


def _smoothing(y: np.ndarray, horizon: int, season: int) -> np.ndarray | None:
    """Damped exponential smoothing without seasons."""
    return _exponential_smoothing(y, horizon, 1) if len(y) >= 8 else None


def _seasonal_smoothing(y: np.ndarray, horizon: int, season: int) -> np.ndarray | None:
    """Damped Holt-Winters smoothing with additive seasons."""
    if season < 2 or len(y) < 2 * season + 2:
        return None
    return _exponential_smoothing(y, horizon, season)


def _exponential_smoothing(y: np.ndarray, horizon: int, season: int) -> np.ndarray:
    """Try all settings at once and use the one with the smallest one-step errors."""
    seasonal_rates = (0.05, 0.2, 0.4) if season > 1 else (0.0,)
    grid = product((0.1, 0.3, 0.5, 0.8), (0.02, 0.1, 0.3), seasonal_rates, (0.8, 0.9, 0.98))
    alpha, beta, gamma, phi = np.array(list(grid)).T
    count = len(alpha)
    if season > 1:
        first, second = y[:season].mean(), y[season : 2 * season].mean()
        level, trend = np.full(count, first), np.full(count, (second - first) / season)
        shape = ((y[:season] - first) + (y[season : 2 * season] - second)) / 2
    else:
        level = np.full(count, y[:4].mean())
        trend = np.full(count, (y[4:8].mean() - y[:4].mean()) / 4)
        shape = np.zeros(1)
    seasons = np.tile(shape, (count, 1))
    errors = np.zeros(count)
    for t, value in enumerate(y):
        s = t % season
        expected = level + phi * trend
        error = value - expected - seasons[:, s]
        if t >= season:
            errors += error**2
        level, previous = expected + alpha * error, level
        trend = beta * (level - previous) + (1 - beta) * phi * trend
        seasons[:, s] += gamma * (1 - alpha) * error
    best = int(np.argmin(errors))
    steps = np.arange(1, horizon + 1)
    damping = np.cumsum(phi[best] ** steps)
    return level[best] + damping * trend[best] + seasons[best, (len(y) + steps - 1) % season]


BASELINES: dict[str, Method] = {
    "Same period one season earlier": _same_season,
    "Same as the last period": _last_value,
}
METHODS: dict[str, Method] = {
    **BASELINES,
    "Average of recent periods": _recent_average,
    "Straight-line growth": _drift,
    "Last season with recent growth": _same_season_with_growth,
    "Smoothed trend": _smoothing,
    "Smoothed trend and seasons": _seasonal_smoothing,
}


# --------------------------------------------------------------------------
# Forecast
# --------------------------------------------------------------------------


def get_history(
    data: pd.DataFrame, kpi: kpis.KpiKey, grain: kpis.Grain, start: date, end: date
) -> tuple[pd.DataFrame, list[str]]:
    """Return the complete periods of a KPI, and notes about what was left out."""
    trend = kpis.calculate_trend(data, kpi, grain, start, end)
    notes = []
    partial = int((~trend["is_complete"]).sum())
    if partial:
        notes.append(
            f"{partial} incomplete period{'s' if partial > 1 else ''} at the edge of the data "
            "left out, because part of a period would look like a drop."
        )
    trend = trend[trend["is_complete"]]
    missing = int(trend["value"].isna().sum())
    if missing:
        notes.append(f"{missing} periods without a value were filled in between their neighbours.")
        trend = trend.assign(value=trend["value"].interpolate(limit_direction="both"))
    return trend[["period", "value"]].reset_index(drop=True), notes


def make_forecast(history: pd.DataFrame, grain: kpis.Grain, horizon: int) -> Forecast:
    """Choose a method on past data and forecast the next periods.

    Args:
        history: Complete periods with the columns period and value, without gaps.

    Raises:
        ForecastError: If there is not enough history.
    """
    if not 1 <= horizon <= MAX_HORIZON[grain]:
        raise ForecastError(f"Choose 1 to {MAX_HORIZON[grain]} periods.")
    y = history["value"].to_numpy(dtype="float64")
    season = SEASONS[grain]
    needed = MIN_TRAINING + 2 * horizon
    if len(y) < needed:
        raise ForecastError(
            f"A forecast of {horizon} {grain}{'s' if horizon > 1 else ''} needs at least {needed} "
            f"complete {grain}s of history, but there are {len(y)}. "
            "Choose a shorter step or fewer periods ahead."
        )
    if np.count_nonzero(y) < MIN_TRAINING:
        raise ForecastError(
            f"A forecast needs at least {MIN_TRAINING} {grain}s with activity, but there are "
            f"{np.count_nonzero(y)}."
        )
    if np.ptp(y) == 0:
        raise ForecastError("All values are the same, so there is nothing to forecast.")

    # The newest periods are kept apart for a final test that cannot influence the choice.
    before_test = y[:-horizon]
    comparison, baseline, chosen = _choose_method(before_test, horizon, season)
    notes = []
    expected = METHODS[chosen](before_test, horizon, season)
    simple = METHODS[baseline](before_test, horizon, season)
    actual = y[-horizon:]
    final_test, baseline_test = _measure(actual, expected), _measure(actual, simple)
    if chosen != baseline and final_test.mae > baseline_test.mae:
        notes.append(
            "In the final test the simple baseline was better than the chosen method, so "
            "treat this forecast with extra care."
        )
    if 1 < season and len(y) < 2 * season:
        notes.append(f"With less than two years of {grain}s, seasons cannot be confirmed."
                     if grain != "day" else "With less than two weeks, weekdays cannot be compared.")  # fmt: skip

    values = METHODS[chosen](y, horizon, season)
    spread = _estimate_spread(y, METHODS[chosen], horizon, season)
    can_be_negative = y.min() < 0
    low, high = values - Z_80 * spread, values + Z_80 * spread
    if not can_be_negative:
        values, low, high = (np.maximum(v, 0) for v in (values, low, high))
    code = kpis._GRAIN_CODES[grain]
    first = pd.Period(history["period"].iloc[-1], freq=code) + 1
    periods = pd.period_range(first, periods=horizon, freq=code).start_time
    reason = (
        f"There is only enough history for {comparison['tests'].iloc[0]} test "
        "forecast(s) before the final test, so the simple baseline is used."
        if comparison["tests"].iloc[0] < MIN_TESTS
        else "No other method reduced the error of the baseline by at least 5%."
        if chosen == baseline
        else f"Its average error on earlier periods was "
        f"{1 - comparison['mae'].iloc[0] / _get_mae(comparison, baseline):.0%} smaller than that "
        f"of the baseline ('{baseline.lower()}')."
    )
    return Forecast(
        history,
        pd.DataFrame({"period": periods, "forecast": values, "low": low, "high": high}),
        chosen, baseline, reason, comparison, final_test, baseline_test,
        pd.DataFrame({"period": history["period"].iloc[-horizon:].to_numpy(), "actual": actual,
                      "forecast": expected, "baseline": simple}),
        notes,
    )  # fmt: skip


def _get_mae(comparison: pd.DataFrame, method: str) -> float:
    return comparison.set_index("method").loc[method, "mae"]


def _get_cuts(length: int, horizon: int, smallest: int) -> list[int]:
    """Return how many values each test forecast may know, newest first."""
    last = length - horizon
    step = max(1, (last - smallest) // MAX_TESTS)
    return list(range(last, smallest - 1, -step))[:MAX_TESTS]


def _choose_method(
    y: np.ndarray, horizon: int, season: int
) -> tuple[pd.DataFrame, str, str]:
    """Compare the methods on the same past moments."""
    # A season baseline is only fair when some tests can use it.
    has_season = season > 1 and len(y) >= season + horizon
    cuts = _get_cuts(len(y), horizon, season if has_season else MIN_TRAINING)
    rows = []
    for name, method in METHODS.items():
        errors = []
        for cut in cuts:
            forecast = method(y[:cut], horizon, season)
            if forecast is None:
                break
            errors.append(np.abs(y[cut : cut + horizon] - forecast).mean())
        else:
            rows.append((name, float(np.mean(errors)), len(errors)))
    table = pd.DataFrame(rows, columns=["method", "mae", "tests"])
    table = table.sort_values("mae", kind="stable", ignore_index=True)
    if table["tests"].iloc[0] < MIN_TESTS:
        baseline = next(name for name in BASELINES if name in set(table["method"]))
        return table, baseline, baseline
    # The better of the two simple baselines is the one to beat.
    baseline = next(m for m in table["method"] if m in BASELINES)
    best = table["method"].iloc[0]
    is_clear = table["mae"].iloc[0] < CLEAR_WIN * _get_mae(table, baseline)
    return table, baseline, best if is_clear else baseline


def _estimate_spread(y: np.ndarray, method: Method, horizon: int, season: int) -> np.ndarray:
    """Return the typical error for each step ahead, from test forecasts of the past."""
    errors = []
    for cut in _get_cuts(len(y), horizon, MIN_TRAINING):
        forecast = method(y[:cut], horizon, season)
        if forecast is not None:
            errors.append((y[cut : cut + horizon] - forecast) ** 2)
    per_step = np.sqrt(np.mean(errors, axis=0))
    if len(errors) < 5:
        # Few tests say little about a single step, so all steps are combined.
        per_step = np.full(horizon, np.sqrt(np.mean(errors)))
    # The future is never more certain than the step before it.
    return np.maximum.accumulate(per_step)


def _measure(actual: np.ndarray, expected: np.ndarray) -> Accuracy:
    errors = np.abs(actual - expected)
    # Dividing by values near zero would give huge, meaningless percentages.
    can_divide = actual.min() > 0.05 * np.abs(actual).mean()
    return Accuracy(
        float(errors.mean()), float(np.sqrt((errors**2).mean())),
        float((errors / actual).mean() * 100) if can_divide else None, len(actual),
    )  # fmt: skip


# --------------------------------------------------------------------------
# Trend and seasons of the past
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Decomposition:
    table: pd.DataFrame  # period, value, trend, season, rest
    seasonal_strength: float  # 0: no repeating pattern, 1: the pattern explains everything
    trend_strength: float


def decompose(history: pd.DataFrame, grain: kpis.Grain) -> Decomposition:
    """Split a series into a trend, a repeating pattern and the rest.

    The classical method: the trend is a centred moving average over one season, the
    pattern is the average distance from it for each position in the season.
    """
    season = SEASONS[grain]
    y = history["value"].astype("float64").reset_index(drop=True)
    # The moving average uses up one season. With two seasons, only one value per position
    # would be left, and any noise would look like a perfect pattern.
    if season < 2 or len(y) < 3 * season:
        raise ForecastError(
            f"Seeing a repeating pattern needs at least {max(3 * season, 3)} complete {grain}s, "
            f"but there are {len(y)}."
        )
    trend = y.rolling(season, center=True).mean()
    if season % 2 == 0:
        # With an even season, the middle lies between two periods.
        trend = (trend + trend.shift(-1)) / 2
    position = pd.Series(np.arange(len(y)) % season)
    pattern = (y - trend).groupby(position).mean()
    pattern -= pattern.mean()
    seasonal = position.map(pattern)
    rest = y - trend - seasonal

    def strength(part: pd.Series) -> float:
        total = (part + rest).var()
        return float(max(0.0, 1 - rest.var() / total)) if total > 0 else 0.0

    table = pd.DataFrame({"period": history["period"].to_numpy(), "value": y, "trend": trend,
                          "season": seasonal, "rest": rest})  # fmt: skip
    return Decomposition(table, strength(seasonal), strength(trend))
