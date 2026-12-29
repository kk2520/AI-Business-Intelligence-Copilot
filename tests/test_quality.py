"""Tests for the data quality report."""

import unittest
from io import BytesIO

import pandas as pd
from openpyxl import load_workbook

from src.quality import build_quality_report, find_issues
from src.report_excel import make_excel


class QualityTests(unittest.TestCase):
    def setUp(self):
        self.df = pd.DataFrame(
            {
                "Code": [85123, "85123A", "x ", "x ", None],
                "Amount": [1.0, -2.0, 3.0, 3.0, None],
                "Day": pd.to_datetime(["2020-01-01", "2999-01-01", "2020-01-02", "2020-01-02", None]),
                "Shop": ["A", "A", "A", "A", None],
            }
        )

    def test_every_problem_is_counted(self):
        before = self.df.copy()
        found = {(r.Column, r.Problem): r.Rows for r in find_issues(self.df).itertuples()}
        expected = {
            ("(all)", "Repeated rows"): 1, ("(all)", "Completely empty rows"): 1,
            ("Code", "Missing values"): 1, ("Code", "Text and numbers mixed"): 1,
            ("Code", "Spaces around text"): 2, ("Amount", "Missing values"): 1,
            ("Amount", "Negative numbers"): 1, ("Day", "Missing values"): 1,
            ("Day", "Dates in the future"): 1, ("Shop", "Missing values"): 1,
            ("Shop", "The same value in every filled row"): 4,
        }  # fmt: skip
        self.assertEqual(found, expected)
        pd.testing.assert_frame_equal(self.df, before)

    def test_unusual_tables(self):
        for df in (pd.DataFrame(), pd.DataFrame({"a": []}), pd.DataFrame([[1, 2]], columns=["a", "a"]),
                   pd.DataFrame({"t": pd.to_datetime(["2020-01-01"]).tz_localize("UTC")}),
                   pd.DataFrame({"b": [True, False]})):  # fmt: skip
            self.assertTrue(find_issues(df).empty)

    def test_file(self):
        report = build_quality_report(self.df, "shop.csv", ("Amount converted", "1 row removed"))
        book = load_workbook(BytesIO(make_excel(report)))
        self.assertEqual(book.sheetnames, ["Summary", "Problems", "Columns", "History"])
        cells = [c.value for row in book["History"].iter_rows() for c in row]
        self.assertIn("1 row removed", cells)


if __name__ == "__main__":
    unittest.main()
