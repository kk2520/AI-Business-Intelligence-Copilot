"""Tests for the public demo: strangers must not reach databases, accounts or Claude."""

import io
import os
import re
import sys
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import pandas as pd
import ui_base
from openpyxl import Workbook
from packaging.requirements import Requirement
from streamlit.testing.v1 import AppTest
from ui_base import UiTestCase

from src import accounts, ai_claude, data_loader, database, db_import, sql_runner
from src.app_mode import MAX_DEMO_FILE_MB, PUBLIC_DEMO, is_public_demo
from src.database import ConnectionSettings, DatabaseError

ROOT = Path(__file__).resolve().parent.parent
SETTINGS = ConnectionSettings("db.internal", "me", "pw", "shop")
# Everything a careless owner could have configured on the server.
SECRETS = {
    "MYSQL_HOST": "db.internal", "MYSQL_USER": "me", "MYSQL_PASSWORD": "secret-pw",
    "MYSQL_DATABASE": "shop", "ANTHROPIC_API_KEY": "sk-secret",
}  # fmt: skip


def make_workbook(cells):
    workbook, content = Workbook(), io.BytesIO()
    for place, value in cells.items():
        workbook.active[place] = value
    workbook.save(content)
    return content.getvalue()


def read_requirements(path):
    lines = [line.split("#")[0].strip() for line in (ROOT / path).read_text("utf-8").splitlines()]
    return {r.name.lower(): r for r in map(Requirement, filter(None, lines))}


def in_mode(mode, **settings):
    return mock.patch.dict(os.environ, {"APP_ENV": mode, **settings})


class ModeTests(unittest.TestCase):
    def test_only_the_demo_counts_as_demo(self):
        for value, expected in [(PUBLIC_DEMO, True), (" Public_Demo ", True), ("", False),
                                ("production", False), ("local", False)]:  # fmt: skip
            with self.subTest(value), in_mode(value):
                self.assertEqual(is_public_demo(), expected)


class DemoBackendTests(unittest.TestCase):
    """The functions themselves refuse, whatever the interface shows."""

    def setUp(self):
        patcher = in_mode(PUBLIC_DEMO, **SECRETS)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_no_connection_is_ever_opened(self):
        with mock.patch("socket.create_connection") as connect, mock.patch(
            "src.database.create_engine"
        ) as create:
            for read_only in (True, False):
                with self.assertRaisesRegex(DatabaseError, "switched off"):
                    database.create_mysql_engine(SETTINGS, read_only)
            with self.assertRaisesRegex(DatabaseError, "switched off"):
                data_loader.create_mysql_engine()
        connect.assert_not_called()
        create.assert_not_called()

    def test_an_existing_engine_is_refused_too(self):
        engine, df = mock.Mock(), pd.DataFrame({"a": [1]})
        with self.assertRaisesRegex(DatabaseError, "switched off"):
            sql_runner.MySqlBackend(engine)
        with self.assertRaisesRegex(DatabaseError, "switched off"):
            db_import.import_dataset(engine, df, "sales", db_import.plan_import(df), "x")
        self.assertEqual(engine.mock_calls, [])

    def test_secrets_of_the_server_are_not_read(self):
        self.assertNotIn("secret-pw", str(database.read_settings_from_environment()))
        self.assertFalse(ai_claude.is_configured())
        with self.assertRaises(ai_claude.ProviderError):
            ai_claude.create_client()

    def test_accounts_stay_closed_when_switched_on_by_mistake(self):
        with mock.patch("src.accounts.create_engine") as create:
            with self.assertRaisesRegex(accounts.AccountError, "not available"):
                accounts.create_app_engine("sqlite://")
        create.assert_not_called()

    def test_large_files_are_refused(self):
        with self.assertRaisesRegex(data_loader.DataLoadError, "up to 10 MB"):
            data_loader.load_file(b"a\n" * (MAX_DEMO_FILE_MB * 500_001), "big.csv")
        packed = io.BytesIO()
        with zipfile.ZipFile(packed, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("xl/worksheets/sheet1.xml", b" " * 61_000_000)
        self.assertLess(len(packed.getvalue()), 100_000)
        for read in (data_loader.list_excel_sheets, lambda c: data_loader.load_file(c, "x.xlsx")):
            with self.assertRaisesRegex(data_loader.DataLoadError, "unpacked"):
                read(packed.getvalue())


    def test_small_files_cannot_become_huge_tables(self):
        for cell in ("XFD1048576", "A1048576", "XFD2"):
            with self.subTest(cell):
                content = make_workbook({"A1": "Sales", cell: 1})
                self.assertLess(len(content), 10_000)
                with self.assertRaisesRegex(data_loader.DataLoadError, "too large for the demo"):
                    data_loader.list_excel_sheets(content)
        wide = b",".join(b"c%d" % i for i in range(201)) + b"\n" + b"," * 200 + b"\n"
        for content in (wide, b"a\n" + b"1\n" * 300_001):
            with self.assertRaisesRegex(data_loader.DataLoadError, "too large for the demo"):
                data_loader.load_file(content, "x.csv")

    def test_normal_files_still_open(self):
        content = make_workbook({"A1": "Product", "B1": "Sales", "A2": "Lamp", "B2": 42})
        self.assertEqual(data_loader.list_excel_sheets(content), ["Sheet"])
        self.assertEqual(data_loader.load_file(content, "x.xlsx")["Sales"].tolist(), [42])
        self.assertEqual(data_loader.load_file(b"a,b\n1,2\n", "x.csv").shape, (1, 2))
        with self.assertRaisesRegex(data_loader.DataLoadError, "could not be opened"):
            data_loader.load_file(b"PK broken", "x.xlsx")


class DemoRequirementTests(unittest.TestCase):
    """demo/requirements.txt is what the public server installs."""

    def setUp(self):
        self.demo = read_requirements("demo/requirements.txt")

    def test_every_version_is_exact(self):
        for name, requirement in self.demo.items():
            with self.subTest(name):
                self.assertRegex(str(requirement.specifier), r"^==[\d.]+$")

    def test_versions_fit_the_full_app(self):
        full = read_requirements("requirements.txt")
        # Only what the demo blocks may be missing.
        self.assertEqual(set(full) - set(self.demo), {"pymysql", "anthropic"})
        for name in set(full) & set(self.demo):
            with self.subTest(name):
                version = str(self.demo[name].specifier).removeprefix("==")
                self.assertTrue(full[name].specifier.contains(version))


class LocalBackendTests(unittest.TestCase):
    def test_everything_stays_available(self):
        with in_mode("", **SECRETS):
            engine = database.create_mysql_engine(SETTINGS)  # Does not connect yet.
            self.assertEqual(engine.url.host, "db.internal")
            self.assertEqual(database.read_settings_from_environment()["host"], "db.internal")
            self.assertTrue(ai_claude.is_configured())
            data = data_loader.load_file(b"a\n" + b"1\n" * (MAX_DEMO_FILE_MB * 500_001), "big.csv")
            self.assertEqual(len(data), MAX_DEMO_FILE_MB * 500_001)

    def test_connections_start_in_known_places_only(self):
        """A new place that opens connections must be protected as well."""
        found = {
            path.name for folder in ("src", "dashboard") for path in (ROOT / folder).glob("*.py")
            if re.search(r"\bcreate_engine\(|pymysql\.connect|socket\.", path.read_text("utf-8"))
        }  # fmt: skip
        self.assertEqual(found, {"database.py", "accounts.py"})


class DemoPageTests(UiTestCase):
    def setUp(self):
        # The start file sets the mode itself; without it, this would be the full app.
        patcher = in_mode("", **SECRETS)
        patcher.start()
        self.addCleanup(patcher.stop)
        with mock.patch.object(ui_base, "APP", ROOT / "demo" / "streamlit_app.py"):
            super().setUp()

    def test_starts_with_the_sample_and_every_other_page_works(self):
        self.check_no_crash()
        self.assertEqual(self.cards()["Revenue"], "AED 858,872")
        for page in ("Sales", "Products", "Finance", "Customers", "Forecasting", "Explore",
                     "AI Copilot", "SQL Copilot", "Upload", "Data Quality", "Cleaning",
                     "Executive Reports", "Settings"):  # fmt: skip
            with self.subTest(page):
                self.go_to(page)
                self.assertEqual(self.page(), page)
                self.assertNotIn("Use Claude for answers", self.labels("toggle"))
                self.assertNotIn("secret", str(self.app))

    def test_there_is_no_way_to_the_database(self):
        # Even with an address or a wish from an old session, the page does not exist.
        self.app.session_state["go_to"] = "Database"
        self.app.run()
        self.check_no_crash()
        self.assertNotIn("Host", self.labels("text_input"))
        self.assertNotIn("Connect", self.labels("button"))

    def test_sql_copilot_only_offers_the_dataset(self):
        self.app.session_state["db_engine"] = mock.Mock()
        self.go_to("SQL Copilot")
        self.assertEqual(self.app.radio[0].options, ["Current dataset"])

    def test_closing_the_sample_keeps_it_closed(self):
        self.go_to("Upload")
        self.click("Close this dataset")
        self.assertIn("Try the sample data", self.labels("button"))
        self.assertTrue(any("confidential" in w.value for w in self.app.warning))


class LocalPageTests(UiTestCase):
    def test_the_database_page_is_available(self):
        self.go_to("Database")
        self.assertIn("Host", self.labels("text_input"))
        self.assertIn("Connect", self.labels("button"))


class WithoutPackagesTests(UiTestCase):
    def test_the_demo_works_without_mysql_and_claude(self):
        # None makes an import fail, as if the package were not installed.
        missing = mock.patch.dict(sys.modules, {"pymysql": None, "anthropic": None})
        with in_mode(""), missing:
            with mock.patch.object(ui_base, "APP", ROOT / "demo" / "streamlit_app.py"):
                super().setUp()
            for page in ("AI Copilot", "SQL Copilot", "Settings"):
                self.go_to(page)
                self.assertEqual(self.page(), page)
            with self.assertRaisesRegex(DatabaseError, "switched off"):
                database.create_mysql_engine(SETTINGS)


class VisitorTests(unittest.TestCase):
    def test_visitors_do_not_share_anything(self):
        with in_mode(""):
            path = str(ROOT / "demo" / "streamlit_app.py")
            first = AppTest.from_file(path, default_timeout=60).run()
            second = AppTest.from_file(path, default_timeout=60).run()
            first.session_state["go_to"] = "Upload"
            first.run()
            content = b"Product,Sales\nPrivate item,42\n"
            first.file_uploader[0].set_value(("private.csv", content, "text/csv")).run()
            second.session_state["go_to"] = "Upload"
            second.run()
            shown = [str(m.value) for m in first.markdown], [str(m.value) for m in second.markdown]
            self.assertTrue(any("private.csv" in text for text in shown[0]))
            self.assertFalse(any("private.csv" in text for text in shown[1]))
            self.assertTrue(any("Sample data" in text for text in shown[1]))


if __name__ == "__main__":
    unittest.main()
