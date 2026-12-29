"""Tests for src/periods.py and the 12-month preset. All results are worked out by hand."""

import unittest
from datetime import date

import pandas as pd

from src import kpis, periods
from src.column_roles import ColumnRoles

ROLES = ColumnRoles(date="Date", amount=("Sales",), order="ID", customer="Who",
                    quantity="Qty", cost=("Cost",))  # fmt: skip


def prepare(rows):
    df = pd.DataFrame(rows, columns=["ID", "Date", "Who", "Qty", "Sales", "Cost"])
    df["Date"] = pd.to_datetime(df["Date"], format="%Y-%m-%d")
    return kpis.prepare_data(df, ROLES)


class PeriodTests(unittest.TestCase):
    def test_last_12_full_months(self):
        get = lambda first, last: kpis.get_preset_range("last_12_months", first, last)  # noqa: E731
        whole = (date(2025, 1, 1), date(2025, 12, 31))
        self.assertEqual(get(date(2025, 1, 1), date(2025, 12, 31)), whole)
        self.assertEqual(get(date(2024, 6, 9), date(2026, 1, 30)), whole)
        self.assertIsNone(get(date(2025, 1, 2), date(2025, 12, 31)))

    def test_default_needs_an_earlier_year(self):
        end = date(2025, 12, 31)
        expected = (date(2025, 1, 1), end)
        self.assertEqual(periods.get_default_period(date(2024, 1, 1), end), expected)
        self.assertIsNone(periods.get_default_period(date(2024, 1, 2), end))

    def test_step_grows_with_the_range(self):
        start = date(2025, 1, 1)
        for end, step in [(date(2025, 2, 28), "day"), (date(2025, 4, 30), "week"),
                          (date(2025, 12, 31), "month"), (date(2035, 1, 1), "year")]:  # fmt: skip
            self.assertEqual(periods.choose_step(start, end), step)


class SeriesTests(unittest.TestCase):
    def setUp(self):
        self.data = prepare(
            [("A", f"2025-{month:02}-15", "X", 1, 10 * month, 5) for month in range(1, 9)]
        )

    def test_incomplete_months_are_left_out(self):
        values, step = periods.calculate_series(
            self.data, "revenue", date(2025, 1, 10), date(2025, 8, 31)
        )
        self.assertEqual((values, step), ([20, 30, 40, 50, 60, 70, 80], "month"))

    def test_too_few_points_give_no_chart(self):
        few = self.data.head(1)
        values, _ = periods.calculate_series(few, "revenue", date(2025, 1, 1), date(2025, 1, 2))
        self.assertEqual(values, [])

    def test_custom_figures_use_the_same_periods(self):
        dates = (date(2025, 1, 10), date(2025, 8, 31))
        total = lambda rows: rows["amount"].sum()  # noqa: E731
        self.assertEqual(
            periods.calculate_custom_series(self.data, total, *dates),
            periods.calculate_series(self.data, "revenue", *dates),
        )


class ExplanationTests(unittest.TestCase):
    def test_figures_match_the_kpis(self):
        data = prepare([
            ("A", "2025-01-01", "X", 1, 100, 60),
            ("B", "2025-01-02", "Y", 3, 300, None),
            ("R", "2025-01-03", "Y", -1, -50, -20),
            (None, "2025-01-04", None, 1, 10, 5),
        ])  # fmt: skip
        for kpi, text in [
            ("revenue", "Sum of 4 amounts"),
            ("gross_revenue", "Sum of 3 positive amounts"),
            ("returns_value", "Sum of 1 negative amounts"),
            ("orders", "3 different order IDs - 1 returns"),
            ("customers", "2 different IDs in 4 rows"),
            ("units_sold", "Sum of 4 quantities"),
            ("average_order_value", "AED 350.00 ÷ 2 orders"),
            ("cost", "Sum of 3 values"),
            ("gross_profit", "AED 60.00 - AED 45.00"),
            ("gross_margin", "AED 15.00 ÷ AED 60.00"),
        ]:
            with self.subTest(kpi):
                self.assertEqual(periods.explain_value(data, kpi, "AED"), text)
        self.assertEqual(kpis.calculate_value(data, "average_order_value"), 175)
        self.assertEqual(kpis.calculate_value(data, "gross_margin"), 0.25)


if __name__ == "__main__":
    unittest.main()
