"""Tests for the analysis pages, using Streamlit's own test tool (no browser)."""

import logging
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pandas as pd
import streamlit as st
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool
from streamlit.testing.v1 import AppTest

from dashboard.selection import fit_on_card, money, to_csv_bytes
from src import accounts, sample_data
from src.ai_claude import Usage
from src.database import DatabaseError

APP = Path(__file__).resolve().parent.parent / "dashboard" / "app.py"

# 2025: A1 (100, cost 60) by X, A2 (300, cost 150) by Y. 2026: A3 (200, cost 90) by X
# and return R1 (-100, cost -60) by Y.
SALES = b"""Order ID,Order Date,Customer ID,Quantity,Sales,Total Cost,Product,Country
A1,2025-01-01,X,1,100,60,Lamp,UAE
A2,2025-12-31,Y,3,300,150,Jam,Oman
A3,2026-01-01,X,2,200,90,Jam,UAE
R1,2026-12-31,Y,-1,-100,-60,Lamp,Oman
"""


class PageTestCase(unittest.TestCase):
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


class PageTests(PageTestCase):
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


class CopilotTests(PageTestCase):
    """Runs without a key, whatever this computer has configured."""

    def setUp(self):
        patcher = mock.patch("src.ai_analyst.is_ai_configured", return_value=False)
        patcher.start()
        self.addCleanup(patcher.stop)
        super().setUp()

    def ask(self, question):
        self.app.chat_input[0].set_value(question).run()
        self.check_no_crash()

    def test_offline_question_and_new_data(self):
        self.open("AI Copilot")
        self.assertIn("Offline mode", self.text())
        self.ask("What is our total revenue?")
        self.assertIn("**Net revenue** is **500.00**", self.text())
        self.assertIn("Answered by: Offline rules", self.text())
        self.ask("How is the weather?")
        self.assertIn("will not guess", self.text())
        self.go_to("Data and dashboard")
        self.open("Data and dashboard", SALES.replace(b"300", b"400"))
        self.go_to("AI Copilot")
        self.assertNotIn("500.00", self.text())  # Old answers are gone.

    def test_example_buttons(self):
        self.widget("button", "Try the sample data").click().run()
        self.go_to("AI Copilot")
        self.widget("button", "Which products generated the most revenue?").click().run()
        self.check_no_crash()
        self.assertIn("Backpack", self.text())

    def test_claude_is_only_used_after_the_user_agrees(self):
        with (
            mock.patch("src.ai_analyst.is_ai_configured", return_value=True),
            mock.patch("src.ai_claude.create_client") as create,
        ):
            self.open("AI Copilot")
            self.ask("total revenue")
            create.assert_not_called()
            self.assertIn("Nothing leaves this computer", self.text())
            with mock.patch("src.ai_claude.answer_with_claude") as answer:
                usage = Usage("claude-opus-5-6", 2, 1_000_000)
                answer.return_value = ("Revenue is 777,777.", [], usage)
                self.widget("toggle", "Use Claude for answers").set_value(True).run()
                self.assertIn("are sent to Anthropic", self.text())
                self.ask("total revenue")
                self.assertIn("do not rely on them: 777,777", self.text())
                # That question cost $4, which is over the limit of $1.
                self.assertIn("session limit is reached", self.text())
                self.ask("total revenue again")
                self.assertEqual(answer.call_count, 1)


class DatabasePageTests(PageTestCase):
    """A temporary SQLite file stands in for MySQL."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        # Without a pool, no open connection keeps the file from being deleted.
        path = Path(folder.name) / "shop.db"
        self.engine = create_engine(f"sqlite:///{path}", poolclass=NullPool)
        for name, stand_in in [
            ("create_mysql_engine", lambda settings, read_only=True: self.engine),
            ("check_connection", lambda engine: "8.0"),
            ("read_settings_from_environment", lambda: {
                "host": "db", "port": 3306, "user": "me", "password": "secret-pw",
                "database": "shop", "use_tls": True}),
        ]:  # fmt: skip
            patcher = mock.patch(f"src.database.{name}", stand_in)
            patcher.start()
            self.addCleanup(patcher.stop)
        super().setUp()

    def test_import_browse_and_open(self):
        self.open("Database")
        self.assertNotIn("secret-pw", str(self.app))
        self.widget("button", "Connect").click().run()
        self.assertIn("no tables yet", self.text())
        self.app.session_state["database_tab"] = "Import current dataset"
        self.app.run()
        self.check_no_crash()
        self.assertEqual(self.widget("text_input", "Table name").value, "sales")
        self.widget("button", "Import into MySQL").click().run()
        self.check_no_crash()
        self.assertIn("4 rows are stored in 'sales'", self.app.success[-1].value)
        self.app.session_state["database_tab"] = "Import history"
        self.app.run()
        self.check_no_crash()
        self.assertIn("Order Date converted to date", self.app.json[0].value)
        self.app.session_state["database_tab"] = "Browse tables"
        self.app.run()
        self.widget("button", "Open for analysis").click().run()
        self.check_no_crash()
        # The table replaces the uploaded file on every page.
        self.go_to("Business analytics")
        self.assertIn("MySQL table sales", self.text())
        self.assertEqual(self.cards()["Net revenue"], "500.00")

    def test_connection_error_is_shown(self):
        self.go_to("Database")  # Works without a dataset.
        error = DatabaseError("The server could not be reached.")
        with mock.patch("src.database.check_connection", side_effect=error):
            self.widget("button", "Connect").click().run()
        self.check_no_crash()
        self.assertIn("could not be reached", self.app.error[0].value)


class ForecastingTests(PageTestCase):
    def test_all_tabs_with_the_sample(self):
        self.widget("button", "Try the sample data").click().run()
        self.go_to("Forecasting")
        self.assertIn("an estimate, not a promise", self.text())
        self.assertIn("Estimate, next 3 months", self.cards())
        self.set("selectbox", "Measure", "orders")
        self.set("selectbox", "Step", "quarter")
        self.app.session_state["forecast_tab"] = "Unusual values"
        self.app.run()
        self.set("selectbox", "Step", "day")
        # The sample contains a promotion on 12 to 14 May 2025.
        starts = self.app.dataframe[0].value["Start"].astype("str").tolist()
        self.assertIn("2025-05-12", starts)
        self.app.session_state["forecast_tab"] = "Statistics"
        self.app.run()
        self.check_no_crash()
        self.assertIn("do not prove", self.text())

    def test_little_data_is_explained(self):
        self.open("Forecasting")
        self.assertIn("needs at least", self.text())
        self.app.session_state["forecast_tab"] = "Unusual values"
        self.app.run()
        self.check_no_crash()


class ReportPageTests(PageTestCase):
    def test_create_and_change(self):
        self.widget("button", "Try the sample data").click().run()
        self.go_to("Executive reports")
        self.assertFalse(self.app.get("download_button"))
        self.widget("button", "Create report").click().run()
        self.check_no_crash()
        self.assertEqual(len(self.app.get("download_button")), 2)
        self.assertIn("Net revenue was AED 1,649,631", self.text())
        # A report never stays on the page with settings it was not made for.
        self.widget("text_input", "Title").set_value("Other").run()
        self.assertFalse(self.app.get("download_button"))
        self.assertIn("Create the report again", self.text())

    def test_small_file(self):
        self.open("Executive reports")
        self.widget("button", "Create report").click().run()
        self.check_no_crash()
        self.assertIn("A forecast needs at least 6 months with activity", self.text())


class SqlCopilotTests(PageTestCase):
    def setUp(self):
        patcher = mock.patch("src.ai_analyst.is_ai_configured", return_value=False)
        patcher.start()
        self.addCleanup(patcher.stop)
        super().setUp()

    def ask(self, question):
        self.widget("text_input", "Your question").set_value(question)
        self.widget("button", "Write SQL").click().run()
        self.check_no_crash()

    def test_write_review_and_run(self):
        self.go_to("SQL Copilot")
        self.assertIn("Open a dataset, or connect", self.text())
        self.go_to("Data and dashboard")
        self.open("SQL Copilot")
        self.ask("yearly revenue")
        self.assertIn("GROUP BY", self.app.text_area[0].value)
        self.assertFalse(self.app.dataframe[1:])  # Nothing ran yet, only the schema is shown.
        self.widget("button", "Run").click().run()
        self.check_no_crash()
        self.assertEqual(self.app.dataframe[-1].value["revenue"].tolist(), [400, 100])
        self.assertIn("highest revenue is 400", self.text())

    def test_unsafe_sql_has_no_run_button(self):
        self.open("SQL Copilot")
        self.app.text_area[0].set_value("DROP TABLE dataset").run()
        self.check_no_crash()
        self.assertIn("cannot run", self.app.error[0].value)
        self.assertNotIn("Run", [b.label for b in self.app.button])
        self.app.text_area[0].set_value("SELECT nope FROM dataset").run()
        self.widget("button", "Run").click().run()
        self.check_no_crash()
        self.assertIn("no such column", self.app.error[0].value)

    def test_result_becomes_a_dataset(self):
        self.open("SQL Copilot")
        self.app.text_area[0].set_value("SELECT product, sales FROM dataset").run()
        self.widget("button", "Run").click().run()
        self.widget("button", "Analyse this result as a dataset").click().run()
        self.check_no_crash()
        self.assertIn("Using: SQL result", self.text())


class AccountPageTests(PageTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        url = f"sqlite:///{(Path(folder.name) / 'app.db').as_posix()}"
        self.engine = accounts.create_app_engine(url)
        self.addCleanup(self.engine.dispose)
        for patcher in (
            mock.patch.dict(accounts.SCRYPT, {"n": 16, "r": 1, "p": 1}),
            mock.patch("src.accounts.is_enabled", return_value=True),
            mock.patch("src.accounts.create_app_engine", return_value=self.engine),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        st.cache_resource.clear()
        self.addCleanup(st.cache_resource.clear)
        accounts.create_user(self.engine, "boss", self.PASSWORD, "admin")
        accounts.create_user(self.engine, "ann", self.PASSWORD)
        super().setUp()

    PASSWORD = "correct horse battery"

    def sign_in(self, name, password=PASSWORD):
        self.widget("text_input", "User name").set_value(name)
        self.widget("text_input", "Password").set_value(password)
        self.widget("button", "Sign in").click().run()
        self.check_no_crash()

    def open_tab(self, name):
        self.app.session_state["settings_tab"] = name
        self.app.run()
        self.check_no_crash()

    def test_nothing_is_visible_before_signing_in(self):
        self.assertFalse(self.app.file_uploader)
        self.assertFalse(self.app.radio)
        self.sign_in("ann", "wrong password")
        self.assertIn("wrong", self.app.error[0].value)
        self.assertFalse(self.app.radio)

    def test_save_open_and_sign_out(self):
        self.sign_in("ann")
        self.open("Settings")
        self.assertNotIn("Users", [t.label for t in self.app.tabs])
        self.open_tab("My datasets")
        self.widget("button", "Save").click().run()
        self.check_no_crash()
        self.widget("button", "Open").click().run()
        self.check_no_crash()
        self.assertIn("Using: sales.csv", self.text())
        self.go_to("Database")
        self.assertIn("Only administrators", self.text())
        self.widget("button", "Sign out").click().run()
        self.assertFalse(self.app.radio)
        self.assertNotIn("stored_dataset", self.app.session_state)
        # The next person in the same browser tab sees nothing of it.
        self.sign_in("boss")
        self.go_to("Settings")
        self.open_tab("My datasets")
        self.assertIn("no saved datasets", self.text())
        self.open_tab("Audit log")
        self.assertIn("dataset saved", self.app.dataframe[0].value["action"].tolist())

    def test_deactivated_user_is_signed_out(self):
        self.sign_in("ann")
        boss = accounts.sign_in(self.engine, "boss", self.PASSWORD)
        ann = self.app.session_state["user"]
        accounts.set_access(self.engine, boss, ann.id, "user", False)
        self.app.run()
        self.check_no_crash()
        self.assertFalse(self.app.radio)
        self.assertIn("signed out", self.text())

    def test_admin_adds_a_user_who_must_change_the_password(self):
        self.sign_in("boss")
        self.go_to("Settings")
        self.open_tab("Users")
        self.widget("text_input", "User name").set_value("zoe")
        self.widget("text_input", "First password").set_value(self.PASSWORD)
        self.widget("button", "Add user").click().run()
        self.check_no_crash()
        self.widget("button", "Sign out").click().run()
        self.sign_in("zoe")
        self.assertIn("Choose your own password", self.text())
        self.assertFalse(self.app.radio)
        new = "quite different words"
        for label, value in [("Current password", self.PASSWORD), ("New password", new),
                             ("Repeat the new password", new)]:  # fmt: skip
            self.widget("text_input", label).set_value(value)
        self.widget("button", "Change password").click().run()
        self.check_no_crash()
        self.assertTrue(self.app.radio)


class QualityReportTests(PageTestCase):
    def test_problems_and_history(self):
        self.widget("button", "Try the sample data").click().run()
        self.app.session_state["open_tab"] = "Data quality"
        self.app.run()
        self.check_no_crash()
        self.assertIn("None. This is the data as it was loaded", self.text())
        self.widget("button", "Clean data").click().run()
        self.check_no_crash()
        self.assertIn("1. ", " ".join(t.value for t in self.app.get("text")))
        names = [b.proto.label for b in self.app.get("download_button")]
        self.assertIn("Download quality report", names)


class SettingsTests(PageTestCase):
    def test_status_shows_no_secrets(self):
        with mock.patch.dict("os.environ", {"ANTHROPIC_API_KEY": "sk-very-secret"}):
            self.go_to("Settings")
            self.check_no_crash()
        self.assertIn("Key found", self.text())
        self.assertNotIn("very-secret", self.text())
        self.assertEqual([t.label for t in self.app.tabs], ["Status"])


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
