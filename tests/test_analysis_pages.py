"""Tests for clicks, drill-down and exports: cards, charts, tables and files must agree."""

import base64
import json
import unittest

import numpy as np
import pandas as pd
from ui_base import UiTestCase

from dashboard.cards import format_delta, format_exact
from dashboard.charts import make_tick_names, shorten
from dashboard.kpi_view import Display, format_value
from src import kpis

# 24 months. Each month of 2025: Lamp 100 in UAE and Jam 50 in Oman; half of it in 2024.
LINES = ["Order ID,Order Date,Customer ID,Quantity,Sales,Total Cost,Product,Country"]
for year, factor in [(2024, 1), (2025, 2)]:
    for month in range(1, 13):
        LINES += [
            f"L{year}{month},{year}-{month:02}-01,X,1,{50 * factor},20,Lamp,UAE",
            f"J{year}{month},{year}-{month:02}-28,Y,1,{25 * factor},10,Jam,Oman",
        ]
LINES.append("E,2025-12-31,X,1,0,0,Jam,Oman")  # Makes December complete.
SALES = "\n".join(LINES).encode()


class SampleTests(UiTestCase):
    def test_a_click_on_a_segment_lists_its_customers(self):
        self.click("Try the sample data")
        self.go_to("Customers")
        self.select_in_chart("segments", curve_number=0, y="At risk")
        self.assertEqual(self.widget("selectbox", "Segment").value, "At risk")
        listed = self.app.dataframe[-1].value
        self.assertEqual(set(listed["Segment"]), {"At risk"})
        self.assertEqual(len(listed), 53)  # The number in the chart


class AnalysisPageTests(UiTestCase):
    def setUp(self):
        super().setUp()
        self.upload(SALES, "sales.csv")
        self.convert("Order Date")

    def bars(self, key):
        """Return {label: value} of a bar chart."""
        chart = next(c for c in self.app.get("plotly_chart") if key in c.proto.id)
        data = json.loads(chart.proto.spec)["data"][0]
        values = data["x"]
        if isinstance(values, dict):
            values = np.frombuffer(base64.b64decode(values["bdata"]), values["dtype"]).tolist()
        return dict(zip(data["y"], values))

    def colors(self, key):
        chart = next(c for c in self.app.get("plotly_chart") if key in c.proto.id)
        return json.loads(chart.proto.spec)["data"][0]["marker"]["color"]

    def click_bar(self, key, item):
        self.select_in_chart(key, curve_number=0, y=item, customdata=["", item])

    def table(self, column):
        return next(d.value for d in self.app.dataframe if column in d.value)

    def test_long_lists_show_the_strongest_and_the_chosen_groups(self):
        # C01 sells 1, C02 sells 2 and so on.
        rows = "".join(f"\n{number},C{number:02},Lamp" for number in range(1, 13))
        self.upload(f"Sales,Country,Product{rows}".encode(), "countries.csv")
        self.go_to("Sales")
        strongest = [(f"C{number:02}", number) for number in range(12, 0, -1)]
        self.assertEqual(list(self.bars("sales-bars").items()), strongest[:10])
        self.assertIn("Showing the top 10 of 12.", self.text())
        self.go_to("Products")
        # This smaller chart has room for 8 bars.
        self.assertEqual(list(self.bars("product_split").items()), strongest[:8])
        self.set("multiselect", "Country", ["C01"])
        self.assertEqual(
            list(self.bars("product_split").items()), [*strongest[:8], ("C01", 1)]
        )

    def test_starts_with_the_last_12_months_and_the_year_before(self):
        self.go_to("Overview")
        self.assertEqual(self.widget("selectbox", "Period").value, "last_12_months")
        self.assertEqual(self.cards()["Revenue"], "1,800.00")
        revenue = self.widget("metric", "Revenue")
        self.assertEqual(revenue.delta, "+100.0%")
        for line in ["| Exact value | 1800 |", "| Earlier value | 900.00 |",
                     "| Period | 1 Jan 2025 to 31 Dec 2025 |",
                     "| Compared with | 1 Jan 2024 to 31 Dec 2024 |",
                     "| This period | Sum of 25 amounts |", "| Source | Sales, sales.csv |"]:  # fmt: skip
            self.assertIn(line, revenue.help)

    def test_a_click_on_a_bar_changes_everything_and_a_second_click_undoes_it(self):
        self.go_to("Sales")
        self.assertEqual(self.bars("sales-bars"), {"UAE": 1200, "Oman": 600})
        self.click_bar("sales-bars", "UAE")
        self.assertEqual(self.cards()["Net revenue"], "1,200.00")
        # The next step of the path: the products of this market.
        self.assertEqual(self.bars("sales-bars"), {"Lamp": 1200})
        self.assertEqual(self.table("Revenue")["Revenue"].sum(), 1200)
        self.assertIn("Country\\: UAE", self.labels("button"))
        self.go_to("Overview")  # The filter follows to other pages.
        self.assertEqual(self.cards()["Revenue"], "1,200.00")
        self.assertEqual(self.table("Country")["Revenue"].tolist(), [1200])
        self.go_to("Products")
        # The clicked column keeps all bars; the others are only faded.
        self.assertEqual(self.bars("product_split"), {"UAE": 1200, "Oman": 600})
        self.assertEqual(len(set(self.colors("product_split"))), 2)
        self.click_bar("product_split", "UAE")
        self.assertEqual(self.bars("product_bars"), {"Lamp": 1200, "Jam": 600})

    def test_path_leads_back_step_by_step(self):
        self.go_to("Sales")
        self.click_bar("sales-bars", "UAE")
        self.click_bar("sales-bars", "Lamp")
        # At the end of the path, the table shows the order lines.
        lines = self.table("Order ID")
        self.assertEqual((len(lines), lines["Sales"].sum()), (12, 1200))
        self.click("UAE")
        self.assertNotIn("Product\\: Lamp", self.labels("button"))
        self.assertIn("Country\\: UAE", self.labels("button"))
        self.click("All")
        self.assertEqual(self.cards()["Net revenue"], "1,800.00")

    def test_a_click_on_a_month_zooms_in_and_the_chip_leads_back(self):
        self.go_to("Sales")
        self.select_in_chart("sales-trend", curve_number=0, x="2025-03-01")
        self.assertEqual(self.cards()["Net revenue"], "150.00")
        revenue = self.widget("metric", "Net revenue")
        self.assertIn("| Compared with | 1 Mar 2024 to 31 Mar 2024 |", revenue.help)
        self.assertEqual(self.widget("selectbox", "Step").value, "day")
        self.go_to("Forecasting")  # Still learns from the whole past.
        self.assertIn("1 Jan 2024 to 31 Mar 2025", self.text())
        self.go_to("Sales")
        self.click("Mar 2025")
        self.assertEqual(self.cards()["Net revenue"], "1,800.00")
        self.assertEqual(self.widget("selectbox", "Period").value, "last_12_months")

    def test_a_click_on_the_earlier_line_does_nothing(self):
        self.go_to("Sales")
        self.select_in_chart("sales-trend", curve_number=1, x="2025-03-01")
        self.assertEqual(self.cards()["Net revenue"], "1,800.00")

    def test_customers_are_compared_with_the_year_before(self):
        # 2025: X has 13 orders and 1,200, Y has 12 orders and 600. 2024: 12 each and 900.
        self.go_to("Customers")
        self.assertEqual(self.cards()["Orders per customer"], "12.50")
        self.assertEqual(self.widget("metric", "Orders per customer").delta, "+4.2%")
        self.assertEqual(self.cards()["Revenue per customer"], "900.00")
        self.assertEqual(self.widget("metric", "Revenue per customer").delta, "+100.0%")
        self.assertEqual(self.bars("top-customers"), {"X": 1200, "Y": 600})

    def test_clicks_on_explore(self):
        self.go_to("Explore")
        self.set("selectbox", "Compare by", "Country")
        self.select_in_chart("explore-bars", curve_number=0, y="UAE")
        self.assertEqual(self.cards()["Revenue"], "1,200.00")
        self.set("selectbox", "Trend", "month")
        self.select_in_chart("explore-trend", curve_number=0, x="2025-03-01")
        self.assertEqual(self.cards()["Revenue"], "100.00")
        self.click("Mar 2025")
        self.assertEqual(self.cards()["Revenue"], "1,200.00")

    def test_reset_clears_values_and_zoom(self):
        self.go_to("Sales")
        self.click_bar("sales-bars", "UAE")
        self.select_in_chart("sales-trend", curve_number=0, x="2025-03-01")
        self.assertEqual(self.cards()["Net revenue"], "100.00")
        self.click("Reset")
        self.assertEqual(self.cards()["Net revenue"], "1,800.00")
        self.assertNotIn("Mar 2025", self.labels("button"))

    def test_finance_steps_add_up(self):
        self.go_to("Finance")
        chart = next(c for c in self.app.get("plotly_chart") if "finance-steps" in c.proto.id)
        data = json.loads(chart.proto.spec)["data"][0]
        self.assertEqual(data["x"][-1], "Gross profit")
        self.assertEqual(data["customdata"][-1], self.cards()["Gross profit"])

    def test_ask_ai_opens_the_copilot_with_the_question(self):
        self.go_to("Products")
        self.click("Which products generated the most revenue?")
        self.assertEqual(self.page(), "AI Copilot")
        self.assertIn("Lamp", self.text())

    def test_old_results_are_dropped_with_the_data(self):
        self.go_to("Overview")
        self.assertTrue(self.app.session_state["page_results"])
        self.go_to("Upload")
        self.click("Close this dataset")
        for key in ("page_results", "prepared_data", "upload", "open_file"):
            self.assertNotIn(key, self.app.session_state)


class FormatTests(unittest.TestCase):
    def test_changes(self):
        money, share = Display("Revenue", "AED", 2), Display("Margin", is_percentage=True)
        for now, before, display, text in [
            (150, 100, money, "+50.0%"), (100, 100, money, "No change"),
            (50, 0, money, "+AED 50.00"), (-50, -20, money, "-AED 30.00"),
            (0.25, 0.2, share, "+5.0 points"),
        ]:  # fmt: skip
            self.assertEqual(format_delta(kpis.compare(now, before), display), text)

    def test_values(self):
        self.assertEqual(format_exact(858872.3200000001), "858872.32")
        self.assertEqual(format_exact(100.0), "100")
        self.assertEqual(format_value(-0.0, Display("", is_percentage=True)), "0.00%")

    def test_names_next_to_charts(self):
        days = pd.Series(pd.to_datetime(["2025-11-01", "2025-12-01", "2026-01-01"]))
        self.assertEqual(make_tick_names(days, "month"), ["Nov<br>2025", "Dec", "Jan<br>2026"])
        self.assertEqual(len(shorten("x" * 50)), 26)


if __name__ == "__main__":
    unittest.main()
