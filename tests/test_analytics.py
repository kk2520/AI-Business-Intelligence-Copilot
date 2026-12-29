"""Tests for src/analytics.py."""

import unittest

import pandas as pd

from src import analytics


class AnalyticsTests(unittest.TestCase):
    def setUp(self):
        self.df = pd.DataFrame(
            {
                "region": ["North", "North", "South", None],
                "sales": [10.0, 10.0, 50.0, None],
            }
        )

    def test_overview(self):
        overview = analytics.get_overview(self.df)
        self.assertEqual((overview.rows, overview.columns), (4, 2))
        self.assertEqual(overview.missing_cells, 2)
        self.assertEqual(overview.missing_percent, 25)
        self.assertEqual(overview.duplicate_rows, 1)

    def test_column_profile(self):
        profile = analytics.get_column_profile(self.df).set_index("Column")
        self.assertEqual(profile.loc["region", "Missing"], 1)
        self.assertEqual(profile.loc["sales", "Unique values"], 2)

    def test_numeric_summary(self):
        row = analytics.get_numeric_summary(self.df).iloc[0]
        self.assertEqual((row["Count"], row["Sum"], row["Median"]), (3, 70, 10))

    def test_aggregate_by_category(self):
        result = analytics.aggregate_by_category(self.df, "region", "sales", "sum")
        self.assertEqual(result["category"].tolist(), ["South", "North"])
        self.assertEqual(result["value"].tolist(), [50, 20])

    def test_missing_categories_are_kept_in_totals(self):
        df = pd.DataFrame({"region": ["North", None], "sales": [1, 2]})
        result = analytics.aggregate_by_category(df, "region", "sales", "sum")
        self.assertEqual(result["category"].tolist(), [analytics.MISSING_LABEL, "North"])

    def test_data_without_numbers_or_rows(self):
        text_only = pd.DataFrame({"region": ["North"]})
        self.assertTrue(analytics.get_numeric_summary(text_only).empty)
        self.assertEqual(analytics.get_overview(text_only.head(0)).missing_percent, 0)


class TypicalRangeTests(unittest.TestCase):
    def test_finds_the_range_that_outliers_hide(self):
        values = pd.Series([*range(1, 1001), -9600, 19152])
        # Sorted positions 0 to 1001: 0.5% is 5.005 (down to 5), 99.5% is 995.995
        # (up to 996). Position 0 holds -9600, so position n holds the value n.
        self.assertEqual(analytics.get_typical_range(values), (5, 996))

    def test_readable_columns_are_left_alone(self):
        for values in [range(1000), [5] * 999 + [900], [1, 2, 900], [None, None], []]:
            series = pd.Series(values, dtype="float64")
            self.assertIsNone(analytics.get_typical_range(series))


if __name__ == "__main__":
    unittest.main()
