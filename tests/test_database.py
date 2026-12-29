"""Tests for reading and importing tables. SQLite in memory stands in for MySQL.

The same functions were also checked by hand on a real MySQL server; see
docs/TESTING.md.
"""

import json
import ssl
import unittest
from datetime import date, datetime, time
from decimal import Decimal
from unittest import mock

import numpy as np
import pandas as pd
import pymysql
from sqlalchemy import create_engine, insert, inspect, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.pool import StaticPool

from src import database, db_import
from src.column_roles import ColumnRoles
from src.database import ConnectionSettings, DatabaseError


def make_engine():
    return create_engine("sqlite://", poolclass=StaticPool)


def make_data():
    return pd.DataFrame(
        {
            "Order ID": ["0012", "0013", None],
            "Total (AED)": [10.5, np.inf, np.nan],
            "Order Date": pd.to_datetime(["2025-01-31 10:15", None, "2025-02-01 00:00"]),
            "Quantity": [1, -2, 3],
            "Paid": [True, False, True],
            "Code": [85123.0, "85123A", "x"],
        }
    )


class ImportTests(unittest.TestCase):
    def setUp(self):
        self.engine = make_engine()
        self.data = make_data()
        self.plans = db_import.plan_import(self.data)

    def run_import(self, name="sales", **options):
        return db_import.import_dataset(
            self.engine, options.pop("data", self.data), name, self.plans, "s.csv", **options
        )

    def test_names_are_safe_and_unique(self):
        df = pd.DataFrame([[1, 2, 3, 4, 5]], columns=["Total %", "total", "2025", "Order", "é"])
        names = [p.name for p in db_import.plan_import(df)]
        self.assertEqual(names, ["total", "total_2", "c_2025", "c_order", "column_5"])
        self.assertEqual(db_import.suggest_table_name("Sales 2025.xlsx, sheet A"), "sales_2025_sheet_a")
        self.assertEqual(db_import.suggest_table_name("2025.csv"), "c_2025")

    def test_types(self):
        names = {p.source: p.type_name for p in self.plans}
        self.assertEqual(names["Order ID"], "Text (20)")
        self.assertEqual(names["Total (AED)"], "Decimal number")
        self.assertEqual(names["Order Date"], "Date and time")
        self.assertEqual(names["Quantity"], "Whole number")
        self.assertEqual(names["Paid"], "True/False")
        big = pd.DataFrame({"n": [2**40], "t": ["x" * 600], "Customer ID": [1.0], "Price": [2.0]})
        big.loc[1] = [1, None, None, None]
        self.assertEqual(
            [p.type_name for p in db_import.plan_import(big)],
            ["Whole number (large)", "Long text", "Whole number", "Decimal number"],
        )

    def test_values_survive_the_round_trip(self):
        steps = []
        result = self.run_import(indexes=["order_id"], on_progress=steps.append)
        self.assertEqual((result.rows, steps), (3, [3]))
        loaded = database.load_table(self.engine, "sales", 10)
        self.assertTrue(loaded.is_complete)
        data = loaded.data
        self.assertEqual(data["order_id"].tolist()[:2], ["0012", "0013"])  # Zeros are kept.
        self.assertTrue(pd.isna(data["order_id"][2]))
        self.assertEqual(data["total_aed"].tolist()[0], 10.5)
        self.assertEqual(data["total_aed"].isna().tolist(), [False, True, True])
        self.assertEqual(data["order_date"][0], pd.Timestamp("2025-01-31 10:15"))
        self.assertEqual(data["quantity"].tolist(), [1, -2, 3])
        self.assertEqual(data["code"].tolist(), ["85123", "85123A", "x"])
        info = database.describe_table(self.engine, "sales")
        self.assertEqual(info.indexes["columns"].tolist(), ["order_id"])

    def test_problems_are_reported_before_the_import(self):
        data = pd.concat([self.data, self.data.tail(1)]).assign(Empty=None)
        issues = " ".join(db_import.check_before_import(data, db_import.plan_import(data)))
        self.assertIn("1 rows exactly repeat", issues)
        self.assertIn("Empty is empty", issues)
        self.assertIn("infinite", issues)
        self.assertIn("Code: Mixed values", issues)

    def test_foreign_tables_are_never_replaced(self):
        with self.engine.begin() as connection:
            connection.execute(text("CREATE TABLE sales (x INTEGER)"))
            connection.execute(text("INSERT INTO sales VALUES (7)"))
        for replace in (False, True):
            with self.assertRaises(DatabaseError):
                self.run_import(replace=replace)
        self.assertEqual(database.load_table(self.engine, "sales", 5).data["x"].tolist(), [7])

    def test_own_table_is_replaced_and_logged(self):
        self.run_import(changes=["Order Date converted to date"])
        with self.assertRaisesRegex(DatabaseError, "already exists"):
            self.run_import()
        self.run_import(data=self.data.head(2), replace=True)
        self.assertEqual(database.count_rows(self.engine, "sales"), 2)
        self.assertEqual(sorted(inspect(self.engine).get_table_names()), ["bi_import_log", "sales"])
        history = db_import.get_import_history(self.engine)
        self.assertEqual(history["status"].tolist(), ["done", "replaced"])
        lineage = json.loads(history["lineage"][1])
        self.assertEqual(lineage["changes"], ["Order Date converted to date"])
        self.assertEqual(lineage["columns"][1]["from"], "Total (AED)")

    def test_failed_import_leaves_nothing_behind(self):
        self.run_import()
        with mock.patch("src.db_import._insert_rows", side_effect=DatabaseError("Broken.")):
            with self.assertRaisesRegex(DatabaseError, "undone"):
                self.run_import("other")
            with self.assertRaises(DatabaseError):
                self.run_import(replace=True)
        self.assertEqual(sorted(inspect(self.engine).get_table_names()), ["bi_import_log", "sales"])
        self.assertEqual(database.count_rows(self.engine, "sales"), 3)
        statuses = db_import.get_import_history(self.engine)["status"].tolist()
        self.assertEqual(statuses, ["failed", "failed", "done"])

    def test_lost_rows_are_noticed(self):
        def lose_a_row(engine, table, df, _):
            with engine.begin() as connection:
                connection.execute(insert(table), [{"quantity": 1}])

        with mock.patch("src.db_import._insert_rows", lose_a_row):
            with self.assertRaisesRegex(DatabaseError, "Only 1 of 3 rows"):
                self.run_import()

    def test_bad_names_and_empty_data(self):
        for name in ["", "a b", "x`; DROP TABLE y", "1a", "a" * 51, "bi_import_log"]:
            with self.assertRaises(DatabaseError):
                self.run_import(name)
        with self.assertRaises(DatabaseError):
            self.run_import(data=self.data.head(0))
        self.assertTrue(db_import.get_import_history(self.engine).empty)

    def test_index_advice(self):
        df = pd.DataFrame({"Order": [str(n) for n in range(20)], "Country": ["UAE"] * 20})
        roles = ColumnRoles(order="Order", country="Country")
        advice = db_import.recommend_indexes(df, db_import.plan_import(df), roles)
        self.assertEqual([a.column for a in advice], ["c_order"])


class ReadTests(unittest.TestCase):
    def setUp(self):
        self.engine = make_engine()
        with self.engine.begin() as connection:
            connection.execute(text("CREATE TABLE shop (id INTEGER PRIMARY KEY, city TEXT)"))
            connection.execute(
                text("CREATE TABLE sale (n INTEGER, shop_id INTEGER REFERENCES shop(id), b BLOB)")
            )
            connection.execute(text("INSERT INTO sale (n) VALUES (1), (2), (3)"))
            connection.execute(text("CREATE VIEW big AS SELECT * FROM sale WHERE n > 1"))

    def test_tables_views_and_links(self):
        kinds = dict(database.list_tables(self.engine).itertuples(index=False))
        self.assertEqual(kinds, {"shop": "table", "sale": "table", "big": "view"})
        info = database.describe_table(self.engine, "sale")
        self.assertEqual(info.foreign_keys["refers_to_table"].tolist(), ["shop"])
        self.assertTrue(database.describe_table(self.engine, "shop").columns["primary_key"][0])

    def test_limit_is_reported(self):
        loaded = database.load_table(self.engine, "sale", 2)
        self.assertEqual((len(loaded.data), loaded.is_complete), (2, False))
        self.assertTrue(database.load_table(self.engine, "sale", 3).is_complete)
        self.assertIn("binary data: b", " ".join(loaded.notes))

    def test_only_listed_names_are_used(self):
        for name in ["nope", "sale; DROP TABLE sale", "sqlite_master"]:
            with self.assertRaises(DatabaseError):
                database.load_table(self.engine, name, 5)
        with self.assertRaisesRegex(DatabaseError, "Unknown columns"):
            database.load_table(self.engine, "sale", 5, ["n", "m"])
        self.assertEqual(database.count_rows(self.engine, "sale"), 3)

    def test_empty_table(self):
        self.assertEqual(database.load_table(self.engine, "shop", 5).data.shape, (0, 2))

    def test_database_types_become_analysable(self):
        raw = pd.DataFrame(
            {
                "price": [Decimal("1.10"), None],
                "day": [date(2025, 1, 2), None],
                "clock": [time(1, 2), None],
                "long": pd.Series([2**60, 1], dtype=object),
                "moment": pd.Series([datetime(2025, 1, 1), "0000-00-00"], dtype=object),
            }
        )
        data, notes = database.tidy_types(raw)
        self.assertEqual(data["price"][0], 1.1)
        self.assertEqual(data["day"][0], pd.Timestamp("2025-01-02"))
        self.assertEqual(data["clock"][0], "01:02:00")
        self.assertEqual(data["long"][0], str(2**60))
        self.assertIn("very long", " ".join(notes))


class ConnectionTests(unittest.TestCase):
    def test_password_is_never_in_text(self):
        settings = ConnectionSettings("localhost", "me", "p@ss", "shop")
        engine = database.create_mysql_engine(settings)
        for shown in [repr(settings), str(engine.url), repr(engine), settings.describe()]:
            self.assertNotIn("p@ss", shown)

    def test_errors_are_explained_without_details(self):
        for code, words in [(1045, "not accepted"), (2003, "MySQL is running"), (9999, "9999")]:
            original = pymysql.err.OperationalError(code, "secret host 'me'@'10.0.0.1'")
            message = database.explain_error(OperationalError("SELECT 1", {}, original))
            self.assertIn(words, message)
            self.assertNotIn("10.0.0.1", message)
        original = pymysql.err.ProgrammingError(1054, "Unknown column 'x'")
        self.assertIn("Unknown column", database.explain_error(OperationalError("", {}, original)))
        self.assertIn("certificate", database.explain_error(ssl.SSLError("bad")))

    def test_incomplete_settings(self):
        with self.assertRaises(DatabaseError):
            database.create_mysql_engine(ConnectionSettings("", "me", "", "shop"))

    def test_unreachable_server(self):
        # Port 1 is closed on this computer, so this fails at once.
        engine = database.create_mysql_engine(ConnectionSettings("127.0.0.1", "a", "b", "c", 1))
        with self.assertRaisesRegex(DatabaseError, "could not be reached"):
            database.check_connection(engine)


if __name__ == "__main__":
    unittest.main()
