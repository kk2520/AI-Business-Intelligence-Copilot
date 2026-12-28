"""Tests for src/data_cleaner.py."""

import unittest

import pandas as pd

from src.data_cleaner import CleaningOptions, clean_data


class CleanDataTests(unittest.TestCase):
    def setUp(self):
        self.df = pd.DataFrame(
            {
                "Region Name": ["North", " North ", "South", None, "  "],
                "Total Sales ($)": [10.0, 10.0, None, None, 40.0],
                "Notes": [None] * 5,
            }
        )

    def test_default_cleaning(self):
        before = self.df.copy()
        cleaned, report = clean_data(self.df, CleaningOptions())

        self.assertEqual(list(cleaned.columns), ["region_name", "total_sales"])
        self.assertEqual(len(cleaned), 3)
        self.assertIn("Trimmed spaces in 2 text cell(s).", report)
        self.assertIn("Removed 1 completely empty row(s).", report)
        self.assertIn("Removed 1 duplicate row(s).", report)
        pd.testing.assert_frame_equal(self.df, before)  # The input is untouched.

    def test_fill_missing(self):
        cleaned, _ = clean_data(self.df, CleaningOptions(missing_values="fill"))
        self.assertEqual(cleaned["total_sales"].tolist(), [10.0, 25.0, 40.0])
        self.assertEqual(cleaned["region_name"].tolist(), ["North", "South", "Unknown"])

    def test_drop_rows_with_missing_values(self):
        cleaned, _ = clean_data(self.df, CleaningOptions(missing_values="drop_rows"))
        self.assertEqual(len(cleaned), 1)

    def test_colliding_column_names_stay_unique(self):
        df = pd.DataFrame([[1, 2, 3]], columns=["Sales", "sales ", "$"])
        cleaned, _ = clean_data(df, CleaningOptions())
        self.assertEqual(list(cleaned.columns), ["sales", "sales_2", "column"])

    def test_mixed_and_date_columns_are_not_corrupted(self):
        df = pd.DataFrame(
            {
                "code": [1, " A ", None],
                "date": [pd.Timestamp("2026-01-01"), None, pd.Timestamp("2026-01-03")],
            }
        )
        cleaned, report = clean_data(df, CleaningOptions(missing_values="fill"))
        self.assertEqual(cleaned["code"].tolist()[:2], [1, "A"])
        self.assertEqual(cleaned["date"].isna().sum(), 1)
        self.assertIn("Left 1 missing value(s) in 'date' unfilled.", report)

    def test_expected_gaps_are_not_filled_or_dropped(self):
        df = pd.DataFrame(
            {"Price AED": [5.0, None], "Price USD": [None, 7.0], "Qty": [1.0, None]}
        )
        gaps = ("Price AED", "Price USD")
        filled, report = clean_data(
            df, CleaningOptions(missing_values="fill", expected_gaps=gaps)
        )
        self.assertEqual(filled["price_aed"].isna().sum(), 1)
        self.assertEqual(filled["qty"].tolist(), [1, 1])
        self.assertIn("Kept the expected gaps in price_aed, price_usd.", report)

        kept, _ = clean_data(
            df, CleaningOptions(missing_values="drop_rows", expected_gaps=gaps)
        )
        self.assertEqual(len(kept), 1)


if __name__ == "__main__":
    unittest.main()
