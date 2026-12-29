"""Tests for the executive report and its PDF and Excel files."""

import re
import unittest
import zlib
from datetime import date
from io import BytesIO

import pandas as pd
from openpyxl import load_workbook

from src import kpis
from src.column_roles import ColumnRoles, build_roles, suggest_roles
from src.pdf_writer import PdfDocument, fit_text, get_text_width, wrap_text
from src.report import SECTIONS, ReportInput, build_report, format_value
from src.report_excel import make_excel
from src.report_pdf import make_pdf
from src.sample_data import make_sample_data


def read_pdf(content: bytes) -> str:
    """Return the text of all pages; checks the position table on the way."""
    start = int(re.search(rb"startxref\n(\d+)", content)[1])
    assert content[start : start + 4] == b"xref"
    for number, place in enumerate(re.findall(rb"(\d{10}) 00000 n", content), 1):
        assert content[int(place) :].startswith(f"{number} 0 obj".encode())
    streams = re.findall(rb"stream\n(.*?)\nendstream", content, re.DOTALL)
    commands = b"\n".join(zlib.decompress(s) for s in streams).decode("ascii")
    return "\n".join(re.findall(r"Td \((.*)\) Tj", commands))


class ReportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.df = make_sample_data()
        cls.roles = build_roles({r: s.columns for r, s in suggest_roles(cls.df).items()})
        cls.data = kpis.prepare_data(cls.df, cls.roles, "AED")
        cls.year = (date(2025, 1, 1), date(2025, 12, 31))
        cls.before = (date(2024, 1, 1), date(2024, 12, 31))
        cls.source = ReportInput(
            "sample", cls.df, cls.select(cls.year), cls.roles, "AED", cls.year,
            cls.select(cls.before), cls.before, cls.data, changes=("Duplicates kept",),
        )  # fmt: skip
        cls.report = build_report(cls.source, "Test (2025)", created=date(2026, 1, 1))

    @classmethod
    def select(cls, dates):
        filters = kpis.Filters(*dates)
        return cls.data[kpis.get_filter_mask(cls.df, filters, cls.roles.date)]

    def section(self, key, report=None):
        return next(s for s in (report or self.report).sections if s.key == key)

    def test_figures_match_an_independent_calculation(self):
        rows = self.df[self.df["Order Date"].dt.year == 2025]
        revenue = (rows["Quantity"] * rows["Unit Price_AED"]).sum()
        cost = (rows["Quantity"] * rows["Unit Cost_AED"]).sum()
        figures = {m.name: m.value for s in self.report.sections for m in s.metrics}
        self.assertAlmostEqual(figures["Net revenue"], revenue)
        self.assertAlmostEqual(figures["Gross profit"], revenue - cost)
        months = self.section("sales").tables[0].data
        self.assertEqual(len(months), 12)
        self.assertAlmostEqual(months["Net revenue"].sum(), revenue)
        self.assertAlmostEqual(self.section("products").tables[0].data["Net revenue"].sum(), revenue)
        self.assertIn(f"AED {revenue:,.0f}", self.report.summary[0])

    def test_every_block_is_traceable_and_estimates_are_marked(self):
        self.assertEqual([s.key for s in self.report.sections], list(SECTIONS))
        for section in self.report.sections:
            for item in [*section.metrics, *section.tables]:
                self.assertTrue(item.calculation)
        statuses = {t.status for s in self.report.sections for t in s.tables if s.key != "forecast"}
        self.assertEqual(statuses, {"Actual"})
        self.assertEqual(self.section("forecast").tables[0].status, "Estimated")
        self.assertIn(("Changes to the data", "Duplicates kept"), self.report.facts)

    def test_forecast_learns_from_earlier_years(self):
        self.assertIn("1 Jan 2024 to 31 Dec 2025", self.section("forecast").paragraphs[0])

    def test_customer_ids_need_permission(self):
        known = str(self.df["Customer ID"].dropna().iloc[0])[:2]
        self.assertNotRegex(read_pdf(make_pdf(self.report)), rf"\b{known}\d+\b")
        shown = build_report(self.source, "T", ["customers"], show_customer_ids=True)
        self.assertRegex(read_pdf(make_pdf(shown)), rf"\b{known}\d+\b")

    def test_missing_data_is_explained(self):
        df = pd.DataFrame({"Order": ["1", "2"], "Sales": [5.0, 7.0]})
        roles = ColumnRoles(order="Order", amount=("Sales",))
        report = build_report(ReportInput("x", df, kpis.prepare_data(df, roles), roles), "T")
        self.assertEqual([s.key for s in report.sections][:1], ["kpis"])
        reasons = " ".join(report.left_out)
        for name in ("Sales over time", "Finance", "Products", "Customers", "Forecast"):
            self.assertIn(name, reasons)
        self.assertTrue(make_pdf(report).startswith(b"%PDF"))
        load_workbook(BytesIO(make_excel(report)))

    def test_partial_month_is_not_drawn_as_a_drop(self):
        dates = (date(2025, 1, 1), date(2025, 12, 10))
        source = ReportInput("s", self.df, self.select(dates), self.roles, "AED", dates)
        sales = self.section("sales", build_report(source, "T", ["sales"]))
        self.assertEqual((len(sales.charts[0].data), len(sales.tables[0].data)), (11, 12))
        self.assertEqual(sales.tables[0].data["Complete"].iloc[-1], "Partly")

    def test_pdf_content(self):
        text = read_pdf(make_pdf(self.report))
        self.assertIn("Test \\(2025\\)", text)
        self.assertIn("Executive summary", text)
        self.assertIn("\\(ESTIMATED\\)", text)
        pages = re.findall(r"Page (\d+) of (\d+)", text)
        self.assertEqual([int(p) for p, _ in pages], list(range(1, int(pages[0][1]) + 1)))

    def test_excel_content(self):
        book = load_workbook(BytesIO(make_excel(self.report)))
        self.assertEqual(len(book.sheetnames), 1 + len(SECTIONS))
        sheet = book["Key figures"]
        cells = {row[0].value: row[1] for row in sheet.iter_rows()}
        self.assertAlmostEqual(cells["Net revenue"].value, self.section("kpis").metrics[0].value)
        self.assertEqual(len(book["Sales over time"]._charts), 1)

    def test_names_cannot_become_formulas(self):
        df = self.df.head(50).assign(Product='=HYPERLINK("http://x")')
        data = kpis.prepare_data(df, self.roles, "AED")
        report = build_report(ReportInput("=1+1", df, data, self.roles, "AED"), "=2+2", ["products"])
        book = load_workbook(BytesIO(make_excel(report)))
        kinds = {c.data_type for s in book for row in s.iter_rows() for c in row}
        self.assertNotIn("f", kinds)

    def test_values_as_text(self):
        cases = [(None, "money", "-"), (0.125, "percent", "12.5%"), (-0.0001, "percent", "0.0%"),
                 (1234.4, "number", "1,234"), (pd.Timestamp("2025-01-02"), "date", "2 Jan 2025")]  # fmt: skip
        for value, kind, text in cases:
            self.assertEqual(format_value(value, kind), text)


class PdfWriterTests(unittest.TestCase):
    def test_unknown_letters_are_counted(self):
        pdf = PdfDocument("t")
        pdf.add_page()
        pdf.text(0, 10, "Café (قهوة) \\ €")
        self.assertEqual(pdf.replaced, 4)
        text = read_pdf(pdf.to_bytes())
        self.assertEqual(text, "Caf\\351 \\(????\\) \\\\ \\200")

    def test_wrapping(self):
        lines = wrap_text("one two three " + "x" * 200, 60, 10)
        self.assertTrue(all(get_text_width(line, 10) <= 60 for line in lines))
        self.assertTrue(lines[-1].endswith("..."))
        self.assertEqual(wrap_text("", 60, 10), [""])
        self.assertEqual(fit_text("ab", 60, 10), "ab")


if __name__ == "__main__":
    unittest.main()
