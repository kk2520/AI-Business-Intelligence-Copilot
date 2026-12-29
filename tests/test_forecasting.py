"""Tests for forecasts, anomalies and statistics with series whose answer is known."""

import unittest
from datetime import date

import numpy as np
import pandas as pd

from src import anomalies, forecasting, kpis, stats
from src.forecasting import ForecastError, decompose, make_forecast


def make_history(values, start="2020-01-01", freq="MS"):
    periods = pd.date_range(start, periods=len(values), freq=freq)
    return pd.DataFrame({"period": periods, "value": np.array(values, dtype="float64")})


SEASON = [10, 12, 15, 14, 13, 11, 9, 8, 12, 16, 30, 40]


class ForecastTests(unittest.TestCase):
    def test_straight_line_is_continued(self):
        forecast = make_forecast(make_history(range(100, 124)), "month", 3)
        self.assertEqual(forecast.method, "Straight-line growth")
        np.testing.assert_allclose(forecast.future["forecast"], [124, 125, 126])
        self.assertEqual(forecast.future["period"].iloc[0], pd.Timestamp("2022-01-01"))
        self.assertAlmostEqual(forecast.final_test.mae, 0)
        # The baseline repeats 120 for 121, 122 and 123.
        self.assertEqual(forecast.baseline_test.mae, 2)
        self.assertAlmostEqual(forecast.baseline_test.rmse, np.sqrt((1 + 4 + 9) / 3))
        self.assertAlmostEqual(forecast.baseline_test.mape, 100 * (1 / 121 + 2 / 122 + 3 / 123) / 3)

    def test_repeating_year_uses_the_season_baseline(self):
        forecast = make_forecast(make_history(SEASON * 3), "month", 3)
        self.assertEqual(forecast.method, "Same period one season earlier")
        self.assertEqual(forecast.future["forecast"].tolist(), [10, 12, 15])
        self.assertEqual((forecast.future["high"] - forecast.future["low"]).tolist(), [0, 0, 0])

    def test_season_with_growth(self):
        values = [v * 1.2**year for year in range(4) for v in SEASON]
        forecast = make_forecast(make_history(values), "month", 2)
        self.assertEqual(forecast.method, "Last season with recent growth")
        np.testing.assert_allclose(forecast.future["forecast"], [10 * 1.2**4, 12 * 1.2**4], rtol=1e-6)

    def test_the_future_never_leaks_into_a_test(self):
        # Only the hidden last periods differ, so everything decided before must be equal.
        values = np.random.default_rng(1).normal(100, 10, 60)
        changed = values.copy()
        changed[-7:] *= 50
        first = make_forecast(make_history(values, freq="D"), "day", 7)
        second = make_forecast(make_history(changed, freq="D"), "day", 7)
        pd.testing.assert_frame_equal(first.comparison, second.comparison)
        self.assertEqual(first.method, second.method)
        np.testing.assert_array_equal(first.test_values["forecast"], second.test_values["forecast"])

    def test_ranges_cover_about_80_percent(self):
        rng = np.random.default_rng(7)
        inside = total = 0
        for _ in range(60):
            values = rng.normal(100, 10, 67)
            future = make_forecast(make_history(values[:60], freq="D"), "day", 7).future
            inside += ((values[60:] >= future["low"]) & (values[60:] <= future["high"])).sum()
            total += 7
        self.assertGreater(inside / total, 0.70)
        self.assertLess(inside / total, 0.92)

    def test_few_tests_keep_the_baseline(self):
        forecast = make_forecast(make_history(range(100, 113)), "month", 3)
        self.assertIn(forecast.method, forecasting.BASELINES)
        self.assertIn("only enough history", forecast.reason)

    def test_impossible_forecasts(self):
        for values, horizon in [(range(8), 3), ([5] * 30, 3), (range(30), 0), (range(99), 13),
                                ([0] * 30 + [5, 6, 7], 3)]:
            with self.subTest(horizon=horizon), self.assertRaises(ForecastError):
                make_forecast(make_history(values), "month", horizon)

    def test_totals_never_go_below_zero(self):
        future = make_forecast(make_history(range(40, 10, -1)), "month", 12).future
        self.assertGreaterEqual(future[["forecast", "low"]].min().min(), 0)

    def test_percentage_error_is_left_out_near_zero(self):
        values = [0, 5, 9, 6, 7, 8, 5] * 6
        self.assertIsNone(make_forecast(make_history(values, freq="D"), "day", 7).final_test.mape)

    def test_history_leaves_out_incomplete_months(self):
        df = pd.DataFrame({"date": pd.to_datetime(["2025-01-10", "2025-02-05", "2025-03-31"])})
        data = df.assign(amount=[1.0, 2.0, 3.0], amount_is_unknown=False)
        history, notes = forecasting.get_history(
            data, "revenue", "month", date(2025, 1, 10), date(2025, 3, 31)
        )
        self.assertEqual(history["value"].tolist(), [2, 3])
        self.assertIn("1 incomplete period", notes[0])

    def test_weeks_start_on_monday(self):
        dates = pd.Series(pd.to_datetime(["2025-01-05", "2025-01-06", "2025-01-12", None]))
        starts = kpis.get_period_starts(dates, "week").dt.strftime("%Y-%m-%d").tolist()
        self.assertEqual(starts[:3], ["2024-12-30", "2025-01-06", "2025-01-06"])
        self.assertTrue(pd.isna(starts[3]))
        self.assertEqual(kpis.count_periods(date(2025, 1, 5), date(2025, 1, 6), "week"), 2)
        self.assertEqual(kpis.count_periods(date(2025, 1, 6), date(2025, 1, 12), "week"), 1)

    def test_decomposition(self):
        values = [100 + i + s for i, s in enumerate(SEASON * 3)]
        parts = decompose(make_history(values), "month")
        self.assertGreater(parts.seasonal_strength, 0.99)
        self.assertAlmostEqual(parts.table["season"].iloc[:12].sum(), 0)
        middle = parts.table.dropna()
        np.testing.assert_allclose(middle["trend"].diff().dropna(), 1)
        # Two years are not enough: pure noise would look like a perfect pattern.
        with self.assertRaisesRegex(ForecastError, "at least 36"):
            decompose(make_history(SEASON * 2), "month")


class AnomalyTests(unittest.TestCase):
    def test_planted_day_is_found_and_explained(self):
        # Weekends are always low, which is not unusual.
        week = [100, 104, 98, 102, 99, 20, 21]
        values = [v + (i % 5) for i, v in enumerate(week * 8)]
        values[23] = 400  # A Thursday
        values[37] = 5  # Another Thursday
        found = anomalies.find_unusual_periods(make_history(values, "2025-01-06", "D"), "day")
        self.assertEqual(found["period"].dt.strftime("%Y-%m-%d").tolist(), ["2025-01-29", "2025-02-12"])
        self.assertEqual(found["kind"].tolist(), ["Spike", "Drop"])
        self.assertIn("above the Wednesdays around it", found["reason"][0])

    def test_quiet_or_short_series_have_no_anomalies(self):
        for values in ([5.0] * 30, [100, 101, 99] * 10, [1, 2, 99]):
            self.assertTrue(anomalies.find_unusual_periods(make_history(values), "month").empty)

    def test_yearly_peak_is_marked_as_such(self):
        values = [100 + i % 4 for i in range(36)]
        values[11] = values[23] = values[35] = 300
        found = anomalies.find_unusual_periods(make_history(values), "month")
        self.assertEqual(len(found), 3)
        self.assertTrue(found["reason"].str.contains("yearly pattern").all())

    def test_outliers(self):
        values = pd.Series([100.0 + i for i in range(50)] + [90_000, -5], dtype="float64")
        found = anomalies.find_outliers(values, "orders")
        self.assertEqual(found["name"].tolist(), [50])
        self.assertIn("times the median of all orders", found["reason"][0])
        self.assertTrue(anomalies.find_outliers(values.head(10), "orders").empty)

    def test_changed_items(self):
        months = pd.date_range("2025-01-01", periods=7, freq="MS")
        rows = [(m, "Steady", 100 + i) for i, m in enumerate(months)]
        rows += [(m, "Falling", 100 + i % 3) for i, m in enumerate(months[:-1])]
        rows += [(months[-1], "New", 500)]
        data = pd.DataFrame(rows, columns=["date", "item", "amount"])
        found = anomalies.find_changed_items(data, data["item"], months[-1])
        # "Falling" sold nothing in July. "New" has no past to compare with.
        self.assertEqual(found["item"].tolist(), ["Falling"])
        self.assertEqual(found["latest"].tolist(), [0])


class StatisticsTests(unittest.TestCase):
    def test_description(self):
        df = pd.DataFrame({"x": [1.0, 2, 3, 4, 100, None], "Order ID": range(6), "t": list("abcdef")})
        table = stats.describe_numbers(df)
        self.assertEqual(table["column"].tolist(), ["x"])
        row = table.iloc[0]
        self.assertEqual((row["values"], row["mean"], row["median"], row["outliers"]), (5, 22, 3, 1))
        self.assertTrue(stats.describe_numbers(pd.DataFrame()).empty)

    def test_correlation_ignores_the_size_of_outliers(self):
        x = np.arange(20.0)
        df = pd.DataFrame({"a": x, "b": np.exp(x), "c": -x, "few": [1.0] * 5 + [None] * 15})
        table = stats.calculate_correlations(df)
        values = {(r["first"], r["second"]): r["correlation"] for r in table.to_dict("records")}
        self.assertAlmostEqual(values["a", "b"], 1)
        self.assertAlmostEqual(values["a", "c"], -1)
        self.assertEqual(len(values), 3)


if __name__ == "__main__":
    unittest.main()
