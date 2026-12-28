"""Tests for src/data_loader.py. Run all tests with: python -m unittest discover tests"""

import os
import unittest
from io import BytesIO
from unittest.mock import patch

import pandas as pd

from src.data_loader import (
    DataLoadError,
    create_mysql_engine,
    list_excel_sheets,
    load_file,
)


def make_workbook() -> bytes:
    buffer = BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        pd.DataFrame({"region": ["North"], "sales": [100]}).to_excel(
            writer, sheet_name="Sales", index=False
        )
        pd.DataFrame({"cost": [40, 50]}).to_excel(
            writer, sheet_name="Costs", index=False
        )
    return buffer.getvalue()


class LoadCsvTests(unittest.TestCase):
    def test_loads_csv(self):
        df = load_file(b"region,sales\nNorth,100\nSouth,200\n", "sales.CSV")
        self.assertEqual(df.shape, (2, 2))
        self.assertEqual(df["sales"].sum(), 300)

    def test_detects_other_delimiters(self):
        for delimiter in ";\t|":
            with self.subTest(delimiter=delimiter):
                content = f'"Sales, EUR"{delimiter}region\n1{delimiter}North\n'
                df = load_file(content.encode(), "sales.csv")
                self.assertEqual(list(df.columns), ["Sales, EUR", "region"])

    def test_loads_common_encodings(self):
        for encoding in ("utf-8", "utf-8-sig", "cp1252", "utf-16"):
            with self.subTest(encoding=encoding):
                df = load_file("city,sales\nMálaga,5\n".encode(encoding), "a.csv")
                self.assertEqual(list(df.columns), ["city", "sales"])
                self.assertEqual(df["city"][0], "Málaga")

    def test_rejects_unusable_files(self):
        cases = {
            "empty": (b"", "a.csv"),
            "blank": (b"\n\n", "a.csv"),
            "header only": (b"region,sales\n", "a.csv"),
            "uneven rows": (b"a,b\n1,2\n1,2,3,4\n", "a.csv"),
            "wrong type": (b"hello", "a.pdf"),
            "old Excel": (b"hello", "a.xls"),
        }
        for name, (content, file_name) in cases.items():
            with self.subTest(name), self.assertRaises(DataLoadError):
                load_file(content, file_name)


class LoadExcelTests(unittest.TestCase):
    def test_lists_and_loads_sheets(self):
        workbook = make_workbook()
        self.assertEqual(list_excel_sheets(workbook), ["Sales", "Costs"])
        self.assertEqual(list(load_file(workbook, "a.xlsx").columns), ["region", "sales"])
        self.assertEqual(load_file(workbook, "a.xlsx", "Costs")["cost"].sum(), 90)

    def test_rejects_damaged_file_and_unknown_sheet(self):
        with self.assertRaises(DataLoadError):
            load_file(b"not a workbook", "a.xlsx")
        with self.assertRaises(DataLoadError):
            load_file(make_workbook(), "a.xlsx", "Nope")


@patch("src.data_loader.load_dotenv")  # Keep a real .env file out of the tests.
class MySqlEngineTests(unittest.TestCase):
    def test_reports_missing_settings(self, _):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(DataLoadError, "MYSQL_HOST"):
                create_mysql_engine()

    def test_builds_engine_without_exposing_password(self, _):
        settings = {
            "MYSQL_HOST": "localhost",
            "MYSQL_USER": "analyst",
            "MYSQL_PASSWORD": "p@ss/word",
            "MYSQL_DATABASE": "sales",
        }
        with patch.dict(os.environ, settings, clear=True):
            engine = create_mysql_engine()
        self.assertEqual(engine.url.password, "p@ss/word")
        self.assertEqual(engine.url.port, 3306)
        self.assertNotIn("p@ss", str(engine.url))


if __name__ == "__main__":
    unittest.main()
