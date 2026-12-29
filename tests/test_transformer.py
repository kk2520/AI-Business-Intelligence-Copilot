"""Tests for src/transformer.py."""

import unittest
from datetime import datetime

import pandas as pd

from src.transformer import (
    ColumnConversion,
    TransformError,
    apply_conversions,
    detect_column_types,
    find_format,
    parse_currency,
    parse_date,
    parse_number,
    parse_percentage,
)


class ParserTestCase(unittest.TestCase):
    """Shared helpers: tables of (text, expected) keep the cases readable."""

    def check_values(self, parse, cases):
        for text, expected in cases.items():
            with self.subTest(text):
                self.assertEqual(parse(text), expected)

    def check_refused(self, parse, texts):
        for text in texts:
            with self.subTest(text), self.assertRaises(ValueError):
                parse(text)


class ParseDateTests(ParserTestCase):
    def test_clear_dates(self):
        april_3 = datetime(2026, 4, 3)
        self.check_values(
            parse_date,
            {
                "2026-04-03": april_3,
                "2026/4/3": april_3,
                "3 April 2026": april_3,
                "03-Apr-26": april_3,
                "April 3, 2026": april_3,
                "Apr 3rd 2026": april_3,
                "13/04/2026": datetime(2026, 4, 13),
                "04/13/2026": datetime(2026, 4, 13),
                "05/05/2026": datetime(2026, 5, 5),
                "29/02/2024": datetime(2024, 2, 29),
                "2026-04-03 14:30": datetime(2026, 4, 3, 14, 30),
                "2026-04-03 12:05 AM": datetime(2026, 4, 3, 0, 5),
            },
        )

    def test_order_decides_ambiguous_dates(self):
        self.assertEqual(parse_date("03/04/2026", "day_first"), datetime(2026, 4, 3))
        self.assertEqual(parse_date("03/04/2026", "month_first"), datetime(2026, 3, 4))
        with self.assertRaisesRegex(ValueError, "Ambiguous"):
            parse_date("03/04/2026")

    def test_invalid_dates(self):
        self.check_refused(
            parse_date,
            ["31/02/2026", "29/02/2026", "2026-13-01", "3 Foo 2026", "April 2026",
             "20260403", "2026-04-03T10:00:00Z", "2026-04-03 25:00", "soon", 46000],
        )  # fmt: skip

    def test_wrong_order_is_refused_not_swapped(self):
        with self.assertRaises(ValueError):
            parse_date("13/04/2026", "month_first")


class ParseNumberTests(ParserTestCase):
    def test_numbers(self):
        self.check_values(
            parse_number,
            {
                "0": 0,
                " 42 ": 42,
                "12.50": 12.5,
                "1,234.5": 1234.5,
                "1.234,5": 1234.5,
                "1,234,567": 1234567,
                "-0.5": -0.5,
                "\u22125": -5,
                "(500)": -500,
                7: 7,
            },
        )

    def test_style_decides_ambiguous_numbers(self):
        self.assertEqual(parse_number("1,234", "comma_thousands"), 1234)
        self.assertEqual(parse_number("1,234", "dot_thousands"), 1.234)
        self.check_refused(parse_number, ["1,234", "1.234"])

    def test_invalid_numbers(self):
        self.check_refused(
            parse_number,
            ["n/k", "-", "1e5", "inf", "1_000", "1 234", "12.5.1", "(-5)", "--5",
             "1,23,456.00", "2K", "1.5M", True, "1234567890123456"],
        )  # fmt: skip

    def test_percentages_are_exact_fractions(self):
        self.check_values(
            parse_percentage,
            {"12.5%": 0.125, "12.3%": 0.123, "7 %": 0.07, "-5%": -0.05, "(5%)": -0.05,
             "150%": 1.5},
        )  # fmt: skip
        self.check_refused(parse_percentage, ["0.5", 0.5, "%", "5%%", "five%"])


class ParseCurrencyTests(ParserTestCase):
    def test_aed(self):
        for text in ["AED 1,200.50", "1200.50 aed", "AED1200.50", "Dhs 1,200.50",
                     "Dhs.1,200.50", "Dh. 1200.50", "د.إ 1,200.50", "1,200.50 د.إ.",
                     "\u200fد.إ.\u200f\u00a01,200.50"]:  # fmt: skip
            with self.subTest(text):
                self.assertEqual(parse_currency(text), (1200.5, "AED"))

    def test_usd(self):
        for text in ["$1,200.50", "$ 1200.50", "US$1,200.50", "USD 1,200.50",
                     "1200.50 usd", "$1,200.50 USD"]:  # fmt: skip
            with self.subTest(text):
                self.assertEqual(parse_currency(text), (1200.5, "USD"))

    def test_abbreviation_dot_is_not_a_decimal_point(self):
        self.assertEqual(parse_currency("Dhs.50"), (50, "AED"))

    def test_negative_amounts(self):
        for text in ["($500.5)", "$(500.5)", "-$500.5", "$-500.5", "( USD 500.5 )"]:
            with self.subTest(text):
                self.assertEqual(parse_currency(text), (-500.5, "USD"))

    def test_decimal_comma(self):
        self.assertEqual(parse_currency("AED 1.234,56"), (1234.56, "AED"))

    def test_missing_currency_is_never_assumed(self):
        for value in ["500", 500, "(500)"]:
            with self.subTest(value), self.assertRaisesRegex(ValueError, "No currency"):
                parse_currency(value)
        self.assertEqual(parse_currency("500", default_currency="USD"), (500, "USD"))

    def test_invalid_amounts(self):
        self.check_refused(
            parse_currency,
            ["€5", "₹5", "A$5", "SAR 5", "$5 AED", "$", "$1.5M", "AED 2K", "-(5)",
             "$1,200", "price: $5"],
        )  # fmt: skip


class DetectionTests(unittest.TestCase):
    def detect(self, values, name="Column"):
        return detect_column_types(pd.DataFrame({name: values}))[0]

    def test_detects_each_type(self):
        cases = {
            "Number": ["1,200.5", "15", "3.5"],
            "Date": ["2026-04-03", "3 May 2026"],
            "Currency": ["AED 5", "AED 6.50"],
            "Percentage": ["5%", "7.5%"],
            "Text": ["Dubai", "Abu Dhabi"],
            "Identifier": ["A-1001", "B-1002"],
            "Empty": [None, " "],
        }
        for expected, values in cases.items():
            with self.subTest(expected):
                self.assertEqual(self.detect(values).detected, expected)

    def test_existing_types_need_no_conversion(self):
        cases = {
            "Number": [1.5, 2.0],
            "Date": [pd.Timestamp("2026-01-01")],
            "True/False": [True, False],
        }
        for expected, values in cases.items():
            with self.subTest(expected):
                detection = self.detect(values)
                self.assertEqual(detection.detected, expected)
                self.assertIsNone(detection.suggested_target)

    def test_identifiers_are_not_metrics(self):
        for name in ["customer_id", "CustomerID", "Postal Code", "SKU", "Order No"]:
            with self.subTest(name):
                detection = self.detect([1001, 1002], name)
                self.assertEqual(detection.detected, "Identifier")
                self.assertEqual(detection.suggested_target, "text")
        for name in ["Paid", "Number of orders", "Quantity", "Mobile sales"]:
            with self.subTest(name):
                self.assertEqual(self.detect([1001, 1002], name).detected, "Number")
        self.assertEqual(self.detect(["00123", "00456"]).detected, "Identifier")

    def test_mixed_columns_need_80_percent(self):
        self.assertEqual(self.detect(["1.5"] * 4 + ["n/k"]).detected, "Number")
        self.assertEqual(self.detect(["1.5"] * 3 + ["n/k"]).detected, "Text")

    def test_reports_currencies_found(self):
        detection = self.detect(["$5", "$6", "AED 7", "8"])
        self.assertEqual(detection.note, "2 USD, 1 AED, 1 no currency shown")

    def test_date_order(self):
        cases = [
            (["03/04/2026", "13/04/2026"], "day_first"),
            (["03/04/2026", "04/13/2026"], "month_first"),
            (["03/04/2026", "05/06/2026"], None),  # Ambiguous.
            (["13/04/2026", "04/13/2026"], None),  # Contradictory.
        ]
        for values, expected in cases:
            with self.subTest(values):
                check = find_format(pd.Series(values), "date")
                self.assertEqual(check.choice, expected)
                self.assertEqual(check.needs_choice, expected is None)

    def test_one_revealing_value_in_a_large_column_is_found(self):
        dates = [f"{d:02}/{m:02}/{y}" for y in range(1990, 2026) for m in range(1, 13)
                 for d in range(1, 13)]  # fmt: skip
        dates[4321] = "25/12/2025"
        self.assertEqual(find_format(pd.Series(dates), "date").choice, "day_first")

    def test_number_style(self):
        cases = [
            (["1,234", "2,500.50"], "comma_thousands"),
            (["1.234", "2.500,50"], "dot_thousands"),
            (["1,234", "5,678"], None),
        ]
        for values, expected in cases:
            with self.subTest(values):
                check = find_format(pd.Series(values), "number")
                self.assertEqual(check.choice, expected)

    def test_flags_numeric_text(self):
        cases = {
            "Quantity": ["05", "10", "12", "5"],
            "Units": ["05", "07", "0150"],  # Zero-padded only.
            "Sales": ["1,200.50", "15"],
            "Price": ["$5", "AED 6"],
            "Rate": ["5%", "6%"],
            "Stock": ["1.5", "2", "3", "4", "n/k"],
        }
        for name, values in cases.items():
            with self.subTest(name):
                self.assertTrue(self.detect(values, name).is_numeric_text)

    def test_does_not_flag_identifiers_or_other_columns(self):
        cases = {
            "Customer ID": ["05", "10", "12"],
            "product_id": ["0001", "0002"],
            "ProductID": ["7", "05"],
            "Postal": ["0123", "0456"],
            "Area": ["00123", "45678", "99999"],  # 00123 can only be a code.
            "Contact": ["+971501234567", "+971507654321"],
            "Region": ["North", "South"],
            "When": ["2026-04-03", "2026-04-04"],
            "Sales": [5, 10],
            "Blank": [None, None],
        }
        for name, values in cases.items():
            with self.subTest(name):
                self.assertFalse(self.detect(values, name).is_numeric_text)

    def test_one_clear_code_makes_the_column_an_identifier(self):
        detection = self.detect(["00123", "45678", "99999"], "Area")
        self.assertEqual(detection.detected, "Identifier")
        self.assertIsNone(detection.suggested_target)

    def test_numbers_mixed_with_codes_are_identifiers(self):
        # Excel keeps the plain numbers as numbers, and CSV files as text.
        for values in [[489434] * 9 + ["C489434"], ["489434"] * 9 + ["C489434"]]:
            found = self.detect(values, "Invoice")
            self.assertEqual(found.detected, "Identifier")
            self.assertIsNone(found.suggested_target)
            self.assertFalse(found.is_numeric_text)
            self.assertIn("C489434", found.note)

    def test_quantities_with_other_text_are_still_flagged(self):
        for odd in ["10kg", "tbc", "Q4", "AED 5000", "USD5000", "1500.5"]:
            found = self.detect(["5"] * 9 + [odd], "Amount")
            self.assertTrue(found.is_numeric_text, odd)

    def test_unsupported_currencies_are_not_identifiers(self):
        # The same length as the other amounts is the hardest case.
        for odd in ["GBP1500", "EUR1500", "Rs1500", "QR1500", "R1500", "GBP 1500"]:
            for number in ["1200", 1200]:
                found = self.detect([number] * 9 + [odd], "Total")
                self.assertEqual(found.detected, "Number", odd)
                self.assertTrue(found.is_numeric_text, odd)

    def test_numbers_of_different_length_are_not_identifiers(self):
        for values in [["500"] * 9 + ["Q1234"], ["900", "1200"] * 5 + ["C1500"]]:
            self.assertTrue(self.detect(values, "Visits").is_numeric_text)

    def test_empty_dataset(self):
        self.assertEqual(detect_column_types(pd.DataFrame()), [])
        self.assertEqual(self.detect([]).detected, "Empty")


class ApplyConversionsTests(unittest.TestCase):
    def setUp(self):
        self.df = pd.DataFrame(
            {
                "When": ["03/04/2026", "31/02/2026", None, "13/04/2026"],
                "Price": ["$1,200.50", "AED 300", " ", "500"],
                "Qty": ["1", "2", "3", "4"],
                "Rate": ["5%", "10%", None, "0.5"],
                "Name": ["a", "b", "c", "d"],
            },
            index=[10, 11, 12, 13],  # Rows must be matched by position and index.
        )
        self.conversions = [
            ColumnConversion("When", "date", date_order="day_first"),
            ColumnConversion("Price", "currency"),
            ColumnConversion("Qty", "number"),
            ColumnConversion("Rate", "percentage"),
        ]

    def test_converts_columns(self):
        data = apply_conversions(self.df, self.conversions).data
        self.assertEqual(
            list(data.columns),
            ["When", "When_original", "Price_AED", "Price_USD", "Price_original",
             "Qty", "Rate", "Rate_original", "Name"],
        )  # fmt: skip
        self.assertEqual(data["When"].iloc[0], pd.Timestamp("2026-04-03"))
        self.assertTrue(pd.api.types.is_datetime64_any_dtype(data["When"]))
        self.assertEqual(str(data["Qty"].dtype), "int64")
        self.assertEqual(data["Rate"].iloc[1], 0.1)
        self.assertEqual(list(data.index), [10, 11, 12, 13])

    def test_currencies_are_never_combined(self):
        result = apply_conversions(self.df, self.conversions)
        self.assertEqual(result.data["Price_USD"].sum(), 1200.5)
        self.assertEqual(result.data["Price_AED"].sum(), 300)
        self.assertEqual(result.split_columns, ("Price_AED", "Price_USD"))

    def test_every_value_is_accounted_for(self):
        result = apply_conversions(self.df, self.conversions)
        for report in result.reports:
            with self.subTest(report.column):
                total = report.converted + report.blank + report.failed
                self.assertEqual(total, len(self.df))
        rows = result.failures[["Data row", "Column", "Original value"]].to_numpy()
        self.assertEqual(
            rows.tolist(),
            [[2, "When", "31/02/2026"], [4, "Price", "500"], [4, "Rate", "0.5"]],
        )
        self.assertTrue(result.failures["Reason"].str.len().gt(0).all())

    def test_original_data_is_unchanged(self):
        before = self.df.copy(deep=True)
        result = apply_conversions(self.df, self.conversions)
        result.data.loc[10, "Name"] = "changed"
        pd.testing.assert_frame_equal(self.df, before)

    def test_reversible(self):
        # Failed columns keep the exact original, and no conversions means no change.
        data = apply_conversions(self.df, self.conversions).data
        for name in ["When", "Price", "Rate"]:
            pd.testing.assert_series_equal(
                data[f"{name}_original"], self.df[name], check_names=False
            )
        pd.testing.assert_frame_equal(apply_conversions(self.df, []).data, self.df)

    def test_missing_answers_are_reported_not_guessed(self):
        result = apply_conversions(self.df, [ColumnConversion("When", "date")])
        self.assertIn("Ambiguous", result.failures["Reason"].iloc[0])
        self.assertTrue(pd.isna(result.data["When"].iloc[0]))

    def test_existing_columns_are_not_overwritten(self):
        df = pd.DataFrame({"P": ["$5", "x"], "P_USD": [1, 2], "P_original": [3, 4]})
        data = apply_conversions(df, [ColumnConversion("P", "currency")]).data
        self.assertEqual(
            list(data.columns), ["P_USD_2", "P_original_2", "P_USD", "P_original"]
        )
        self.assertEqual(data["P_USD"].tolist(), [1, 2])

    def test_numbers_to_identifier_text(self):
        df = pd.DataFrame({"id": [123.0, None, 456.0]})
        data = apply_conversions(df, [ColumnConversion("id", "text")]).data
        self.assertEqual(data["id"].dropna().tolist(), ["123", "456"])
        self.assertTrue(pd.isna(data["id"].iloc[1]))

    def test_mixed_excel_cells(self):
        df = pd.DataFrame({"d": [datetime(2026, 1, 2), "3 Jan 2026", 5]}, dtype=object)
        result = apply_conversions(df, [ColumnConversion("d", "date")])
        self.assertEqual(result.data["d"].iloc[0], pd.Timestamp("2026-01-02"))
        self.assertEqual(result.failures["Original value"].tolist(), ["5"])

    def test_errors_and_empty_data(self):
        with self.assertRaisesRegex(TransformError, "No value"):
            apply_conversions(self.df, [ColumnConversion("Name", "number")])
        with self.assertRaisesRegex(TransformError, "Unknown column"):
            apply_conversions(self.df, [ColumnConversion("Nope", "number")])
        for target in ["date", "currency", "number", "percentage", "text"]:
            for df in [self.df.head(0), pd.DataFrame({"When": [None, None]})]:
                with self.subTest(target, rows=len(df)):
                    result = apply_conversions(df, [ColumnConversion("When", target)])
                    self.assertEqual(len(result.data), len(df))
                    self.assertTrue(result.failures.empty)


if __name__ == "__main__":
    unittest.main()
