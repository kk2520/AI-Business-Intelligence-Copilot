"""Tests for dashboard/app.py, using Streamlit's own test tool (no browser)."""

import base64
import json
import unittest
from io import BytesIO
from unittest import mock

import numpy as np
import pandas as pd
from ui_base import UiTestCase

CSV = """Order ID,When,Price,Region
00001,03/04/2026,"$1,200.50",North
00002,05/04/2026,AED 300.00,South
00003,06/04/2026,call us,North
00004,07/04/2026,tbc,North
00005,08/04/2026,$20.00,South
00006,08/04/2026,$20.00,South
00007,08/04/2026,$20.00,South
00008,08/04/2026,$20.00,South
00009,08/04/2026,$20.00,South
00010,08/04/2026,$20.00,South
""".encode()


class AppTests(UiTestCase):
    def choose(self, label, value):
        next(s for s in self.app.selectbox if s.label == label).select(value).run()

    def open_statistics(self):
        self.go_to("Explore", explore_tab="Distribution and statistics")

    def metric(self, label):
        return next(m.value for m in self.app.metric if m.label == label)

    def data(self):
        """Return the full data shown on the Upload page."""
        page = self.page()
        self.go_to("Upload")
        data = self.app.dataframe[0].value
        self.go_to(page)
        return data

    def banner(self):
        return [message.value for message in self.app.success]

    def test_upload_clean_and_restore(self):
        self.upload(CSV + b"00010,08/04/2026,$20.00,South\n", "sales.csv")
        self.assertEqual(self.metric("Rows"), "11")
        self.assertEqual(self.metric("Duplicate rows"), "1")
        self.go_to("Cleaning")
        self.click("Clean data")
        self.assertEqual(self.metric("Rows"), "10")
        self.click("Back to original")
        self.assertEqual(self.metric("Rows"), "11")
        self.assertEqual(self.banner(), [])

    def test_shows_error_for_damaged_file(self):
        self.upload(b"junk", "bad.xlsx")
        self.assertIn("could not be opened", self.app.error[0].value)

    def test_preview_changes_nothing_until_applied(self):
        self.upload(CSV, "sales.csv")
        self.go_to("Cleaning")
        self.choose("Column", "Price")
        self.click("Preview")
        self.assertEqual(self.metric("Will be converted"), "8")
        self.assertEqual(self.metric("Cannot be converted"), "2")
        self.click("Cancel")
        self.assertIn("Price", self.data().columns)
        self.assertEqual(self.banner(), [])
        self.assertNotIn("Apply conversion", [b.label for b in self.app.button])

        self.convert("Price")
        columns = ["Price_AED", "Price_USD", "Price_original"]
        self.assertEqual(list(self.data().columns)[2:5], columns)

    def test_ambiguous_date_needs_a_choice(self):
        self.upload(CSV, "sales.csv")
        self.go_to("Cleaning")
        self.choose("Column", "When")
        preview = next(b for b in self.app.button if b.label == "Preview")
        self.assertTrue(preview.disabled)

        order = next(r for r in self.app.radio if r.label == "Date order")
        self.assertIsNone(order.value)
        order.set_value("day_first").run()
        self.click("Preview")
        self.click("Apply conversion")
        self.assertEqual(self.data()["When"].iloc[0], pd.Timestamp("2026-04-03"))

    def test_changing_a_setting_hides_the_preview(self):
        self.upload(CSV, "sales.csv")
        self.go_to("Cleaning")
        self.choose("Column", "Price")
        self.click("Preview")
        self.choose("Amounts without a currency", "AED")
        self.assertNotIn("Apply conversion", [b.label for b in self.app.button])

    def test_cleaning_is_repeated_after_a_conversion_and_undo(self):
        self.upload(CSV, "sales.csv")
        self.go_to("Cleaning")
        self.click("Clean data")
        self.convert("Price")
        self.assertIn("price_aed", self.data().columns)
        self.assertIn("converted and cleaned", self.banner()[0])
        self.click("Undo")
        self.assertIn("price", self.data().columns)
        self.assertIn("**cleaned**", self.banner()[0])
        self.click("Back to original")
        self.assertEqual(list(self.data().columns)[2], "Price")
        self.assertEqual(self.data()["Price"].iloc[0], "$1,200.50")

    def test_cleaning_never_invents_or_loses_amounts(self):
        self.upload(CSV, "sales.csv")
        self.convert("Price")
        fill = "Fill (numbers: median, text: 'Unknown')"
        next(r for r in self.app.radio if r.label == "Missing values").set_value(fill)
        self.click("Clean data")
        # Gaps left by the currency split stay empty, and failed text is kept.
        self.assertEqual(self.metric("Rows"), "10")
        self.assertEqual(self.data()["price_aed"].sum(), 300)
        self.assertEqual(self.data()["price_original"].iloc[2], "call us")

    def test_changing_the_sheet_clears_conversions(self):
        buffer = BytesIO()
        with pd.ExcelWriter(buffer) as writer:
            for sheet in ["One", "Two"]:
                pd.DataFrame({"Rate": ["5%", "6%"]}).to_excel(
                    writer, sheet_name=sheet, index=False
                )
        self.upload(buffer.getvalue(), "rates.xlsx")
        self.convert("Rate")
        self.assertEqual(self.data()["Rate"].tolist(), [0.05, 0.06])
        self.go_to("Upload")
        self.choose("Sheet", "Two")
        self.assertEqual(self.data()["Rate"].tolist(), ["5%", "6%"])
        self.assertEqual(self.banner(), [])

    def bar_labels(self):
        """Return the label formats and axis format of the category chart."""
        chart = json.loads(self.app.get("plotly_chart")[-1].proto.spec)
        tick_format = chart["layout"]["xaxis"].get("tickformat")
        return chart["data"][0]["texttemplate"], tick_format

    def test_percentages_are_shown_as_percentages(self):
        self.upload(b"Region,Net Margin\nN,10%\nN,50%\nS,20%\nS,20%\n", "m.csv")
        self.convert("Net Margin")
        for name in ["Net Margin", "net_margin"]:  # Before and after cleaning.
            with self.subTest(name):
                self.open_statistics()
                self.choose("Calculation", "Average")
                percent = "%{x:,.4~p}"
                self.assertEqual(self.bar_labels(), ([percent, percent], ",.4~p"))
                histogram = json.loads(self.app.get("plotly_chart")[0].proto.spec)
                self.assertEqual(histogram["layout"]["xaxis"]["tickformat"], ",.4~p")
                self.choose("Calculation", "Count of values")
                number = "%{x:,.4~s}"
                self.assertEqual(self.bar_labels(), ([number, number], None))

                self.go_to("Upload")
                config = json.loads(self.app.dataframe[0].proto.columns)
                self.assertEqual(config[name]["type_config"]["format"], "percent")
                # Only the display changes; the data stays a fraction.
                self.assertEqual(self.data()[name].tolist(), [0.1, 0.5, 0.2, 0.2])
            self.go_to("Cleaning")
            next(c for c in self.app.checkbox if "duplicate" in c.label).uncheck()
            self.click("Clean data")

    def test_number_labels_never_use_milli(self):
        self.upload(b"Region,Score\nA,1500\nB,1\nC,0.3\nD,0\nE,-0.2\nF,-20\n", "n.csv")
        self.open_statistics()
        short, plain = "%{x:,.4~s}", "%{x:.4~r}"
        expected = [short, short, plain, short, plain, short]
        self.assertEqual(self.bar_labels(), (expected, None))

    def warnings(self):
        self.open_statistics()
        return [w.value for w in self.app.warning if "stored as text" in w.value]

    def test_warns_about_numeric_text(self):
        content = b"Customer ID,Quantity,Sales\n01,05,1\n02,10,2\n03,12,3\n04,5,4\n"
        self.upload(content, "q.csv")
        self.assertEqual(len(self.warnings()), 1)
        self.assertIn("`Quantity`", self.warnings()[0])
        self.assertNotIn("Customer ID", self.warnings()[0])
        # Warned about, but never converted automatically.
        self.assertEqual(self.data()["Quantity"].tolist(), ["05", "10", "12", "5"])

        self.go_to("Cleaning")
        self.click("Clean data")
        self.assertEqual(len(self.warnings()), 1)
        self.convert("Quantity")
        self.assertEqual(self.warnings(), [])
        self.assertEqual(self.data()["quantity"].sum(), 32)
        self.go_to("Cleaning")
        self.click("Back to original")
        self.assertEqual(len(self.warnings()), 1)
        self.assertEqual(self.data()["Quantity"].tolist(), ["05", "10", "12", "5"])

    def test_warning_without_any_numeric_column_can_be_dismissed(self):
        self.upload(b"Region,Quantity\nN,05\nS,07\n", "q.csv")
        self.assertEqual(len(self.warnings()), 1)
        self.go_to("Cleaning")
        self.choose("Column", "Quantity")
        self.choose("Convert to", "text")
        self.click("Preview")
        self.click("Apply conversion")
        self.assertEqual(self.warnings(), [])
        self.assertEqual(self.data()["Quantity"].tolist(), ["05", "07"])


    def test_old_streamlit_shows_the_right_command(self):
        with mock.patch("streamlit.__version__", "1.58.0"):
            self.app.run()
        self.check_no_crash()
        self.assertIn("needs Streamlit 1.69 or newer", self.app.error[0].value)
        self.assertIn("conda activate bi-copilot", self.app.code[0].value)
        self.assertEqual(len(self.app.file_uploader), 0)

    def test_retail_data_with_ids_returns_and_outliers(self):
        rows = [f"{489434 + n},{n % 10 + 1},{12346 + n},UK" for n in range(400)]
        rows += ["C489434,-9600,12346,UK", "489434,19152,12346,UK"]
        content = "Invoice,Quantity,Customer ID,Country\n" + "\n".join(rows)
        self.upload(content.encode(), "retail.csv")

        self.assertEqual(self.warnings(), [])  # Invoice is not a quantity.
        notes = [c.value for c in self.app.caption]
        self.assertIn("Left out because they look like identifiers: `Customer ID`.", notes)
        options = next(s for s in self.app.selectbox if s.label == "Numeric column")
        self.assertEqual(options.options, ["Quantity"])

        def bars():
            chart = json.loads(self.app.get("plotly_chart")[0].proto.spec)
            data = chart["data"][0]["x"]
            raw = base64.b64decode(data["bdata"])
            return np.frombuffer(raw, dtype=data["dtype"])

        self.assertEqual((len(bars()), bars().max()), (400, 10))
        self.assertTrue(any("2 of 402 values are outside" in n for n in notes))
        switch = next(t for t in self.app.toggle if "extreme" in t.label)
        switch.set_value(True).run()
        self.assertEqual((len(bars()), bars().max()), (402, 19152))


    def numeric_options(self):
        return next(s for s in self.app.selectbox if s.label == "Metric").options

    def statistics(self):
        table = next(d.value for d in self.app.dataframe if "Median" in d.value)
        return dict(zip(table["Column"], table["Sum"]))

    def test_columns_that_look_like_ids_can_be_included(self):
        content = b"Region,Customer ID,Mobile,Phone,Desktop\nN,1,10,5,7\nS,2,30,6,8\n"
        self.upload(content, "visits.csv")
        self.open_statistics()
        self.assertEqual(self.numeric_options(), ["Desktop"])
        self.assertEqual(self.statistics(), {"Desktop": 15})

        include = next(m for m in self.app.multiselect if "identifiers" in m.label)
        self.assertEqual(include.value, [])  # Left out unless the user decides.
        include.set_value(["Mobile", "Phone"]).run()
        self.check_no_crash()
        self.assertEqual(self.numeric_options(), ["Mobile", "Phone", "Desktop"])
        self.assertEqual(self.statistics(), {"Mobile": 40, "Phone": 11, "Desktop": 15})
        notes = [c.value for c in self.app.caption]
        self.assertIn("Left out because they look like identifiers: `Customer ID`.", notes)

        self.upload(content, "next.csv")  # A new file starts with the default again.
        self.open_statistics()
        self.assertEqual(self.numeric_options(), ["Desktop"])

    def test_only_id_columns_can_still_be_analysed(self):
        self.upload(b"Region,Mobile\nN,10\nS,30\n", "m.csv")
        self.open_statistics()
        self.assertIn("no numeric columns", self.app.info[0].value)
        next(m for m in self.app.multiselect).set_value(["Mobile"]).run()
        self.check_no_crash()
        self.assertEqual(self.statistics(), {"Mobile": 40})


if __name__ == "__main__":
    unittest.main()
