"""Tests for the Dashboard tab, using Streamlit's own test tool (no browser)."""

import base64
import json
import logging
import unittest
from datetime import date
from io import BytesIO
from pathlib import Path

import numpy as np
import pandas as pd
from streamlit.testing.v1 import AppTest

APP = Path(__file__).resolve().parent.parent / "dashboard" / "app.py"

# January: orders 1 and 2 (300). February: order 3 (100 + 50) and return 4 (-50).
SALES = b"""Order ID,Order Date,Customer ID,Quantity,Sales,Category,Country
A1,2026-01-10,C1,1,100,Toys,UAE
A2,2026-01-31,C2,2,200,Books,Oman
A3,2026-02-01,C1,3,100,Toys,UAE
A3,2026-02-01,C1,1,50,Books,UAE
A4,2026-02-28,C2,-1,-50,Toys,Oman
"""

# Three AED orders, one USD order and one amount that cannot be converted.
CURRENCIES = b"""Order ID,Customer ID,Quantity,Sales,Category
A1,C1,1,AED 100,Toys
A2,C2,1,AED 200,Toys
A3,C3,1,AED 300,Books
A4,C4,1,$50,Books
A5,C5,1,tbc,Books
"""


class DashboardTests(unittest.TestCase):
    def setUp(self):
        logging.disable(logging.WARNING)
        self.addCleanup(logging.disable, logging.NOTSET)
        self.app = AppTest.from_file(str(APP), default_timeout=30).run()

    def check_no_crash(self):
        self.assertEqual([e.value for e in self.app.exception], [])

    def upload(self, content, name="data.csv"):
        self.app.file_uploader[0].set_value((name, content, "text/csv")).run()
        self.check_no_crash()

    def open_tab(self, name="Dashboard"):
        self.app.session_state["open_tab"] = name
        self.app.run()
        self.check_no_crash()

    def widget(self, kind, label):
        return next(w for w in getattr(self.app, kind) if w.label == label)

    def set(self, kind, label, value):
        self.widget(kind, label).set_value(value).run()
        self.check_no_crash()

    def click(self, label):
        self.widget("button", label).click().run()
        self.check_no_crash()

    def convert(self, column):
        self.set("selectbox", "Column", column)
        self.click("Preview")
        self.click("Apply conversion")

    def open_sales(self):
        self.upload(SALES)
        self.convert("Order Date")
        self.open_tab()

    def cards(self):
        """Return {label: value} for the KPI cards."""
        technical = {"Rows", "Columns", "Missing cells", "Duplicate rows"}
        return {m.label: m.value for m in self.app.metric if m.label not in technical}

    def delta(self, label):
        return self.widget("metric", label).delta

    def text(self):
        """Return all messages and captions as one text."""
        parts = [*self.app.caption, *self.app.info, *self.app.warning]
        return "\n".join(part.value for part in parts)

    def chart(self, position):
        """Return {"x": [...], "y": [...]} of the first or second Dashboard chart."""
        # The Analytics tab always draws two charts before this tab.
        spec = json.loads(self.app.get("plotly_chart")[1 + position].proto.spec)
        return {axis: self.decode(spec["data"][0][axis]) for axis in "xy"}

    def decode(self, values):
        """Plotly sends numbers in a compact binary form."""
        if isinstance(values, dict):
            data = base64.b64decode(values["bdata"])
            return np.frombuffer(data, dtype=values["dtype"]).tolist()
        return values

    def test_cards_match_hand_calculated_values(self):
        self.open_sales()
        expected = {
            "Revenue": "400.00",
            "Orders": "3",  # The return A4 is not an order.
            "Average order value": "133.33",
            "Customers": "2",
            "Units sold": "6",
        }
        self.assertEqual(self.cards(), expected)
        self.assertIn("do not include 1 return ", self.text())
        self.assertIn("Source: Sales", self.text())

    def test_excel_file_with_real_dates_needs_no_conversion(self):
        sales = pd.read_csv(BytesIO(SALES), parse_dates=["Order Date"])
        # Excel often mixes numeric and text IDs in one column.
        sales["Order ID"] = [1, 2, 3, 3, "R4"]
        buffer = BytesIO()
        sales.to_excel(buffer, index=False)
        self.upload(buffer.getvalue(), "sales.xlsx")
        self.open_tab()
        self.assertEqual(self.cards()["Revenue"], "400.00")
        self.assertEqual(self.cards()["Orders"], "3")
        self.assertEqual(self.widget("selectbox", "Trend").value, "day")

    def test_dashboard_is_only_calculated_while_open(self):
        self.upload(SALES)
        self.assertEqual(self.cards(), {})
        self.assertEqual(len(self.app.get("plotly_chart")), 2)

    def test_filters_change_cards_and_charts_but_not_other_tabs(self):
        self.open_sales()
        self.set("multiselect", "Category", ["Books"])
        self.assertEqual(self.cards()["Revenue"], "250.00")
        self.assertEqual(self.cards()["Orders"], "2")
        self.assertIn("2 of 5 rows selected", self.text())
        self.assertIn("only the order lines that match", self.text())
        # 10 January to 28 February has 50 days, two of them with a Books line.
        trend = self.chart(1)
        self.assertEqual(len(trend["y"]), 50)
        self.assertEqual([v for v in trend["y"] if v], [200, 50])
        breakdown = self.chart(2)
        self.assertEqual((breakdown["y"], breakdown["x"]), (["Books"], [250]))
        rows = next(m.value for m in self.app.metric if m.label == "Rows")
        self.assertEqual(rows, "5")

        self.set("multiselect", "Country", ["Oman"])
        self.assertEqual(self.cards()["Revenue"], "200.00")
        self.click("Reset filters")
        self.assertEqual(self.cards()["Revenue"], "400.00")

    def test_filters_never_turn_a_return_into_an_order(self):
        # R1 is a return in total (-90), although its Books line is positive.
        content = b"Order ID,Sales,Category\nA1,50,Books\nR1,10,Books\nR1,-100,Toys\n"
        self.upload(content)
        self.open_tab()
        self.assertEqual(self.cards()["Orders"], "1")
        self.set("multiselect", "Category", ["Books"])
        self.assertEqual(self.cards()["Orders"], "1")
        self.assertEqual(self.cards()["Revenue"], "60.00")

    def test_filters_without_results(self):
        self.open_sales()
        self.set("multiselect", "Category", ["Books"])
        self.set("multiselect", "Country", ["UAE"])
        self.set("selectbox", "Period", "custom")
        self.set("date_input", "Dates", (date(2026, 1, 1), date(2026, 1, 31)))
        self.assertIn("No rows match", self.text())
        self.assertEqual(self.cards(), {})

    def test_comparison_with_previous_month(self):
        self.open_sales()
        self.assertEqual(self.delta("Revenue"), "")  # Nothing to compare with yet.
        self.set("selectbox", "Period", "custom")
        self.set("date_input", "Dates", (date(2026, 2, 1), date(2026, 2, 28)))
        # January would be compared from the 1st, but the data starts on the 10th.
        self.assertEqual(self.cards()["Revenue"], "100.00")
        self.assertIn("the data starts on 10 Jan 2026", self.text())

        first_day = SALES + b"A5,2026-01-01,C3,1,100,Toys,UAE\n"
        self.upload(first_day)
        self.open_tab("Preview")
        self.convert("Order Date")
        self.open_tab()
        self.set("selectbox", "Period", "last_month")
        self.assertEqual(self.cards()["Revenue"], "100.00")
        self.assertEqual(self.delta("Revenue"), "-300.00 (-75.0%)")
        self.assertEqual(self.delta("Orders"), "-2 (-66.7%)")
        self.assertIn("compared with 1 Jan 2026 to 31 Jan 2026", self.text())
        self.set("multiselect", "Category", ["Books"])
        self.assertEqual(self.delta("Orders"), "No change")
        self.set("selectbox", "Compare with", "none")
        self.assertEqual(self.delta("Revenue"), "")

    def test_only_one_date_chosen_asks_for_the_other(self):
        self.open_sales()
        self.set("selectbox", "Period", "custom")
        self.set("date_input", "Dates", (date(2026, 1, 1),))
        self.assertIn("Choose an end date", self.text())

    def test_currency_only_changes_money(self):
        self.upload(CURRENCIES)
        self.convert("Sales")
        self.open_tab()
        label = "Currency for revenue and average order value"
        self.assertEqual(self.widget("radio", label).value, "AED")
        aed = self.cards()
        self.assertEqual(aed["Revenue"], "AED 600.00")
        self.assertEqual(aed["Average order value"], "AED 200.00")
        self.assertIn("the 3 of 5 rows that have AED amounts", self.text())
        self.assertIn("1 only in another currency, 1 without any amount", self.text())

        self.set("radio", label, "USD")
        usd = self.cards()
        self.assertEqual(usd["Revenue"], "USD 50.00")
        self.assertEqual(usd["Average order value"], "USD 50.00")
        for name in ["Orders", "Customers", "Units sold"]:
            self.assertEqual((aed[name], usd[name]), ("5", "5"))

    def test_text_columns_point_to_the_conversion(self):
        self.upload(CURRENCIES.replace(b"Category", b"Order Date"))
        self.open_tab()
        self.assertNotIn("Revenue", self.cards())
        self.assertIn("Sales is stored as text. Convert it", self.text())
        self.assertIn("Revenue: Needs a revenue column", self.text())
        self.assertIn("to see trends", self.text())

    def test_columns_can_be_corrected_and_cleared(self):
        self.upload(b"Betrag,Kosten,Land\n10.5,1,DE\n20.5,2,AT\n")
        self.open_tab()
        self.assertNotIn("Revenue", self.cards())
        self.set("selectbox", "Revenue", ("Betrag",))
        self.assertEqual(self.cards()["Revenue"], "31.00")
        self.open_tab("Preview")  # The choice survives leaving the tab.
        self.open_tab()
        self.assertEqual(self.cards()["Revenue"], "31.00")
        self.set("selectbox", "Revenue", ())
        self.assertNotIn("Revenue", self.cards())

    def test_filters_survive_other_tabs_but_not_new_data(self):
        self.open_sales()
        self.set("multiselect", "Category", ["Books"])
        self.open_tab("Preview")
        self.assertEqual(self.cards(), {})
        self.open_tab()
        self.assertEqual(self.cards()["Revenue"], "250.00")

        self.click("Clean data")
        self.assertEqual(self.cards()["Revenue"], "400.00")
        self.assertIn("filters were reset", self.text())
        self.set("multiselect", "category", ["Toys"])
        self.assertNotIn("filters were reset", self.text())
        self.click("Back to original")
        self.assertIn("filters were reset", self.text())

    def test_filled_ids_are_not_customers(self):
        self.upload(SALES + b",,,1,5,Toys,UAE\n")
        self.open_tab()
        fill = "Fill (numbers: median, text: 'Unknown')"
        # Inside a form, a value is lost if the app runs before the submit click.
        self.widget("radio", "Missing values").set_value(fill)
        self.click("Clean data")
        self.assertEqual(self.cards()["Customers"], "2")
        self.assertEqual(self.cards()["Orders"], "3")
        self.assertIn("Cleaning filled missing values", self.text())

    def test_repeated_order_totals_are_flagged(self):
        rows = "".join(f"A{n},{n * 10}\nA{n},{n * 10}\n" for n in range(1, 5))
        self.upload(f"Order ID,Order Total\n{rows}".encode())
        self.open_tab()
        self.assertIn("same revenue on every line", self.text())

    def test_non_sales_data(self):
        self.upload(b"Employee ID,Department,Age,Score\n1,HR,30,50%\n2,IT,50,70%\n")
        self.open_tab()
        self.assertEqual(self.cards(), {"Average of Age": "40.00"})
        self.assertIn("Orders: Needs an order ID column", self.text())
        # Without dates there is no trend, so the first chart is the breakdown.
        self.assertEqual(self.chart(1), {"x": [50, 30], "y": ["IT", "HR"]})

        self.convert("Score")
        self.set("selectbox", "Other metric", "Score")
        self.assertEqual(self.cards(), {"Average of Score": "60.00%"})

    def test_large_amounts_fit_on_a_card(self):
        for amount, shown in [
            ("99999.55", "99,999.55"),
            ("4670798.83", "4,670,799"),
            ("-1234567890.12", "-1,234.57M"),
        ]:
            self.upload(f"Region,Revenue\nN,{amount}\n".encode())
            self.open_tab()
            self.assertEqual(self.cards()["Revenue"], shown)

    def test_data_without_numbers(self):
        self.upload(b"Name,City\nAnn,Dubai\n")
        self.open_tab()
        self.assertEqual(self.cards(), {})

    def test_uploaded_data_is_not_changed(self):
        self.upload(SALES)
        before = self.app.dataframe[0].value.copy()
        self.open_tab()
        self.set("multiselect", "Category", ["Books"])
        pd.testing.assert_frame_equal(self.app.dataframe[0].value, before)


if __name__ == "__main__":
    unittest.main()
