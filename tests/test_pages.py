"""Tests for the analysis pages, using Streamlit's own test tool (no browser)."""

import logging
import unittest
from pathlib import Path

import pandas as pd
from streamlit.testing.v1 import AppTest

from dashboard.selection import fit_on_card, money, to_csv_bytes
from src import sample_data

APP = Path(__file__).resolve().parent.parent / "dashboard" / "app.py"

# 2025: A1 (100, cost 60) by X, A2 (300, cost 150) by Y. 2026: A3 (200, cost 90) by X
# and return R1 (-100, cost -60) by Y.
SALES = b"""Order ID,Order Date,Customer ID,Quantity,Sales,Total Cost,Product,Country
A1,2025-01-01,X,1,100,60,Lamp,UAE
A2,2025-12-31,Y,3,300,150,Jam,Oman
A3,2026-01-01,X,2,200,90,Jam,UAE
R1,2026-12-31,Y,-1,-100,-60,Lamp,Oman
"""


class PageTests(unittest.TestCase):
    def setUp(self):
        logging.disable(logging.WARNING)
        self.addCleanup(logging.disable, logging.NOTSET)
        self.app = AppTest.from_file(str(APP), default_timeout=60).run()

    def check_no_crash(self):
        self.assertEqual([e.value for e in self.app.exception], [])

    def widget(self, kind, label):
        return next(w for w in getattr(self.app, kind) if w.label == label)

    def set(self, kind, label, value):
        self.widget(kind, label).set_value(value).run()
        self.check_no_crash()

    def open(self, page, content=SALES, tab=None):
        """Upload the data, convert the dates and open a page."""
        self.app.file_uploader[0].set_value(("sales.csv", content, "text/csv")).run()
        self.set("selectbox", "Column", "Order Date")
        for label in ["Preview", "Apply conversion"]:
            self.widget("button", label).click().run()
        self.go_to(page, tab)

    def go_to(self, page, tab=None):
        if tab:
            key = {"Business analytics": "business_tab", "Customer analytics": "customer_tab"}
            self.app.session_state[key[page]] = tab
        self.set("radio", "Go to", page)

    def cards(self):
        return {m.label: m.value for m in self.app.metric}

    def text(self):
        parts = [*self.app.caption, *self.app.info, *self.app.warning, *self.app.markdown]
        return "\n".join(part.value for part in parts)

    def test_sales(self):
        self.open("Business analytics")
        cards = self.cards()
        self.assertEqual(cards["Net revenue"], "500.00")
        self.assertEqual(cards["Gross revenue"], "600.00")
        self.assertEqual(cards["Returned value"], "-100.00")
        self.assertEqual(cards["Share returned"], "16.67%")
        self.assertEqual(cards["Returned orders"], "1")

    def test_period_comparison_and_drivers(self):
        self.open("Business analytics")
        self.set("selectbox", "Period", "last_year")
        self.assertEqual(self.widget("metric", "Net revenue").delta, "-300.00 (-75.0%)")
        # 2025: 2 orders of 200. 2026: 1 order of 100 (200 - 100).
        self.assertIn("orders accounts for -200.00", self.text())
        self.assertIn("order value for -100.00", self.text())

    def test_finance_and_missing_metrics(self):
        self.open("Business analytics", tab="Finance")
        self.assertEqual(self.cards()["Cost"], "240.00")
        self.assertEqual(self.cards()["Gross profit"], "260.00")
        self.assertEqual(self.cards()["Gross margin"], "52.00%")
        self.assertIn("Cash flow** (Not available)", self.text())
        self.assertIn("Needs a budget column", self.text())

    def test_finance_without_costs_shows_no_profit(self):
        self.open("Business analytics", SALES.replace(b"Total Cost", b"Weight"), "Finance")
        self.assertEqual(self.cards()["Gross profit"], "Not available")
        self.assertIn("Gross profit** (Not available)", self.text())

    def test_products_and_findings(self):
        self.open("Business analytics", tab="Products")
        self.assertEqual(self.cards()["Items with revenue"], "1")  # Lamp: 100 - 100.
        self.app.session_state["business_tab"] = "Findings"
        self.app.run()
        self.check_no_crash()
        self.assertIn("How it was calculated", self.text())

    def test_filters_are_shared_between_pages(self):
        self.open("Business analytics")
        self.set("multiselect", "Country", ["UAE"])
        self.assertEqual(self.cards()["Net revenue"], "300.00")
        self.go_to("Customer analytics")
        self.assertEqual(self.cards()["Customers"], "1")
        self.assertIn("Country\\: UAE", self.text())

    def test_customer_tabs(self):
        self.open("Customer analytics")
        self.assertEqual(self.cards()["Customers"], "2")
        self.assertEqual(self.cards()["Revenue per customer"], "250.00")
        for tab in ["Segments (RFM)", "Retention", "Churn and value"]:
            self.app.session_state["customer_tab"] = tab
            self.app.run()
            self.check_no_crash()
        self.assertIn("Estimate:", self.text())

    def test_pages_explain_what_is_missing(self):
        self.app.file_uploader[0].set_value(("x.csv", b"Name,Age\nA,3\n", "text/csv")).run()
        for page, needed in [
            ("Business analytics", "needs a revenue column"),
            ("Customer analytics", "needs a customer column"),
        ]:
            self.go_to(page)
            self.assertIn(needed, self.text())

    def test_sample_data_works_on_every_page_and_can_be_closed(self):
        self.widget("button", "Try the sample data").click().run()
        self.check_no_crash()
        for page, tabs in [
            ("Business analytics", ["Sales", "Products", "Finance", "Findings"]),
            ("Customer analytics",
             ["Overview", "Segments (RFM)", "Retention", "Churn and value"]),
        ]:  # fmt: skip
            for tab in tabs:
                self.go_to(page, tab)
                self.assertEqual([e.value for e in self.app.error], [])
        self.widget("button", "Close this dataset").click().run()
        self.check_no_crash()
        self.assertIn("Upload a CSV", self.text())


class CardTests(unittest.TestCase):
    def test_amounts_with_a_currency_are_shortened(self):
        for value, shown in [
            (275.12, "AED 275.12"), (-41497.4, "-AED 41,497"), (1649631, "AED 1.65M")
        ]:  # fmt: skip
            self.assertEqual(fit_on_card(value, money("AED")), shown)


class CsvTests(unittest.TestCase):
    def test_text_that_looks_like_a_formula_is_not_run_by_excel(self):
        table = pd.DataFrame({"Item": ["=1+1", "Lamp", None], "Change": [-5, 1, 2]})
        lines = to_csv_bytes(table).decode("utf-8-sig").split()
        self.assertEqual(lines[1:3], ["'=1+1,-5", "Lamp,1"])


class SampleDataTests(unittest.TestCase):
    def test_is_reproducible_and_has_returns(self):
        data = sample_data.make_sample_data()
        self.assertTrue(data.equals(sample_data.make_sample_data()))
        self.assertGreater((data["Quantity"] < 0).sum(), 50)
        self.assertGreater(data["Customer ID"].isna().sum(), 50)
        self.assertTrue(data["Order Date"].is_monotonic_increasing)


if __name__ == "__main__":
    unittest.main()
