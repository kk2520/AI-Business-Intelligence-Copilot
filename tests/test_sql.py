"""Tests for the SQL Copilot: the safety check, the templates and the runner."""

import json
import unittest
from unittest import mock

import pandas as pd

from src import kpis
from src.ai_claude import ProviderError
from src.ai_offline import NotUnderstood
from src.business import calculate
from src.column_roles import ColumnRoles
from src.database import DatabaseError
from src.sql_guard import SafeQuery, UnsafeSqlError, check_sql
from src.sql_runner import DatasetBackend, Schema
from src.sql_writer import EXAMPLES, SqlContext, write_offline, write_with_claude

TABLES = ["sales", "shop"]


class GuardTests(unittest.TestCase):
    def test_reading_is_allowed(self):
        for sql in [
            "SELECT * FROM sales", "select count(*) from Sales;",
            "SELECT a, SUM(b) AS total FROM sales WHERE c = 'it''s; DROP' GROUP BY a LIMIT 5",
            "SELECT s.a FROM sales AS s LEFT JOIN shop AS h ON h.id = s.shop_id",
            "SELECT * FROM sales, shop",
            "WITH m AS (SELECT a FROM sales), n (x) AS (SELECT a FROM m) SELECT x FROM n",
            "SELECT * FROM (SELECT a FROM sales) AS t",
            "SELECT EXTRACT(YEAR FROM d), TRIM(a) FROM sales",
            "SELECT RANK() OVER (PARTITION BY a ORDER BY b DESC) AS place FROM sales",
            "SELECT `update`, s.`drop` FROM `sales` AS s", "SELECT REPLACE(a, 'x', 'y') FROM sales",
            "SELECT a FROM sales WHERE a IN (SELECT id FROM shop)", "SELECT 'a -- b' FROM sales",
            "SELECT a FROM sales UNION ALL SELECT id FROM shop",
        ]:  # fmt: skip
            for dialect in ("mysql", "sqlite"):
                with self.subTest(sql=sql, dialect=dialect):
                    self.assertIsInstance(check_sql(sql, TABLES, dialect), SafeQuery)

    def test_everything_else_is_refused(self):
        for sql in [
            "", ";", "DROP TABLE sales", "UPDATE sales SET a = 1", "DELETE FROM sales",
            "SELECT 1; DROP TABLE sales", "SELECT 1;;", "INSERT INTO sales VALUES (1)",
            "WITH x AS (SELECT 1) DELETE FROM sales", "SELECT * FROM sales FOR UPDATE",
            "SELECT * INTO OUTFILE '/tmp/x' FROM sales", "SELECT a INTO @x FROM sales",
            "SELECT LOAD_FILE('/etc/passwd')", "SELECT SLEEP(10)", "SELECT BENCHMARK(9, 1)",
            "SELECT load_extension('x')", "SELECT @@version", "SELECT USER()", "SELECT DATABASE()",
            "SELECT * FROM mysql.user", "SELECT * FROM (mysql.user)", "SELECT * FROM ((secret))",
            "SELECT * FROM sales, secret", "SELECT * FROM sales JOIN secret ON 1 = 1",
            "SELECT * FROM sales WHERE a IN (SELECT a FROM secret)", "SELECT * FROM sqlite_master",
            "SELECT * FROM `information_schema`.`tables`", "SELECT * FROM `secret`",
            "SELECT 1 UNION SELECT a FROM secret", "TABLE secret", "SELECT * FROM (TABLE secret) t",
            "SELECT /*! SLEEP(5) */ 1", "SELECT 1 -- x", "SELECT 1 # x", "SELECT 'a\\' OR 1'",
            "SELECT 'open FROM sales", "SELECT (1 FROM sales", "SELECT 1) FROM sales",
            "WITH RECURSIVE r AS (SELECT 1 UNION ALL SELECT 1 FROM r) SELECT * FROM r",
            "SELECT `sleep`(5)", "SELECT sys.fn(1)", "PRAGMA table_info(sales)",
            "EXPLAIN SELECT 1", "CALL x()", "SELECT * FROM", "SELECT * FROM sales" + " " * 10 + "x" * 10_001,
            "SELECT * FROM 'secret'", "SELECT * FROM json_table('[]', 'x')",
        ]:  # fmt: skip
            for dialect in ("mysql", "sqlite"):
                with self.subTest(sql=sql[:60], dialect=dialect):
                    with self.assertRaises(UnsafeSqlError):
                        check_sql(sql, TABLES, dialect)

    def test_double_quotes_depend_on_the_dialect(self):
        self.assertEqual(check_sql('SELECT "a" FROM "sales"', TABLES, "sqlite").tables, ("sales",))
        with self.assertRaises(UnsafeSqlError):
            check_sql('SELECT "a" FROM "sales"', TABLES, "mysql")


def make_data():
    """Oman: 100 + 50 in one order, and a return of 30. UAE: 200, and one unknown amount."""
    df = pd.DataFrame(
        [
            ("1", "Ann", "2024-12-31 23:59", "Oman", 2, 100.0),
            ("1", "Ann", "2024-12-31 23:59", "Oman", 1, 50.0),
            ("2", "Bob", "2025-01-01 00:00", "UAE", 4, 200.0),
            ("R", "Ann", "2025-02-01 12:00", "Oman", -1, -30.0),
            ("3", None, "2025-05-05 12:00", "UAE", 1, None),
        ],
        columns=["order_id", "client", "order_date", "country", "quantity", "sales_aed"],
    )
    df["order_date"] = pd.to_datetime(df["order_date"])
    return df


ROLES = ColumnRoles(
    date="order_date", amount=("sales_aed",), quantity="quantity", order="order_id",
    customer="client", country="country",
)  # fmt: skip


class TemplateTests(unittest.TestCase):
    def setUp(self):
        self.df = make_data()
        self.backend = DatasetBackend(self.df)
        span = kpis.get_date_span(self.df["order_date"])
        options = {"country": ["Oman", "UAE"]}
        self.context = SqlContext("sqlite", "dataset", ROLES, "AED", span, options)

    def ask(self, question):
        draft = write_offline(self.context, question)
        query = check_sql(draft.sql, ["dataset"], "sqlite")
        return self.backend.run(query, 100, 5).data

    def test_answers(self):
        # The period ends at midnight, so 31 December 23:59 belongs to 2024.
        self.assertEqual(self.ask("total revenue last year").iloc[0, 0], 150)
        self.assertEqual(self.ask("total revenue in 2025 in Oman").iloc[0, 0], -30)
        self.assertEqual(
            self.ask("average order value by country").values.tolist(), [["UAE", 200.0], ["Oman", 120.0]]
        )
        self.assertEqual(
            self.ask("orders per quarter").values.tolist(),
            [["2024-Q4", 1], ["2025-Q1", 1], ["2025-Q2", 1]],
        )
        self.assertEqual(self.ask("top 1 customers by revenue").values.tolist(), [["Bob", 200.0]])
        self.assertEqual(self.ask("which country has the lowest revenue").iloc[0, 0], "Oman")

    def test_same_formulas_as_the_dashboard(self):
        data = kpis.prepare_data(self.df, ROLES, "AED")
        for kpi, question in [
            ("revenue", "revenue"), ("gross_revenue", "gross revenue"), ("orders", "orders"),
            ("average_order_value", "average order value"), ("returns_value", "returns"),
            ("customers", "number of customers"), ("units_sold", "units sold"),
        ]:  # fmt: skip
            expected = calculate(data, ROLES, kpi)
            self.assertAlmostEqual(self.ask(question).iloc[0, 0], expected, msg=question)

    def test_impossible_questions(self):
        for question in ["how is the weather", "gross margin", "top products by revenue",
                         "revenue last week", "revenue since March"]:  # fmt: skip
            with self.subTest(question), self.assertRaises(NotUnderstood):
                write_offline(self.context, question)
        undated = SqlContext("sqlite", "dataset", ColumnRoles(amount=("sales_aed",)))
        with self.assertRaisesRegex(NotUnderstood, "no date column"):
            write_offline(undated, "revenue in 2024")

    def test_every_template_passes_the_check_for_mysql(self):
        context = SqlContext("mysql", "odd `name", ROLES, "AED", self.context.span)
        for question in [e for e in EXAMPLES if "products" not in e]:
            draft = write_offline(context, question)
            self.assertEqual(check_sql(draft.sql, ["odd `name"], "mysql").tables[0], "odd `name")

    def test_names_from_data_cannot_break_out(self):
        options = {"country": ["O'Man'); DROP"]}
        context = SqlContext("sqlite", "dataset", ROLES, "AED", self.context.span, options)
        draft = write_offline(context, "revenue in O'Man'); DROP")
        query = check_sql(draft.sql, ["dataset"], "sqlite")
        self.assertTrue(pd.isna(self.backend.run(query, 5, 5).data.iloc[0, 0]))


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.backend = DatasetBackend(make_data())

    def run_sql(self, sql, limit=100, timeout=5):
        return self.backend.run(SafeQuery(sql, ()), limit, timeout)

    def test_limit_and_duplicate_names(self):
        result = self.run_sql("SELECT quantity, quantity FROM dataset", 2)
        self.assertEqual((result.data.shape, result.is_complete), ((2, 2), False))
        self.assertEqual(list(result.data), ["quantity", "quantity_2"])

    def test_database_itself_refuses_changes(self):
        # These skip the check on purpose: the second layer must hold on its own.
        for sql in ["DELETE FROM dataset", "DROP TABLE dataset", "SELECT * FROM sqlite_master",
                    "ATTACH 'x.db' AS x", "PRAGMA query_only = OFF", "CREATE TABLE t (a)"]:  # fmt: skip
            with self.subTest(sql), self.assertRaises(DatabaseError):
                self.run_sql(sql)
        self.assertEqual(self.run_sql("SELECT COUNT(*) FROM dataset").data.iloc[0, 0], 5)

    def test_long_query_is_stopped(self):
        many = ", ".join(f"dataset AS t{n}" for n in range(14))
        with self.assertRaisesRegex(DatabaseError, "too long"):
            self.run_sql(f"SELECT COUNT(*) FROM {many}", timeout=0.2)

    def test_mistakes_are_explained(self):
        with self.assertRaisesRegex(DatabaseError, "no such column: nope"):
            self.run_sql("SELECT nope FROM dataset")


class LoadingTests(unittest.TestCase):
    def test_huge_results_are_stopped(self):
        backend = DatasetBackend(pd.DataFrame({"a": ["x" * 1000] * 100}))
        query = check_sql("SELECT a FROM dataset", ["dataset"], "sqlite")
        with mock.patch("src.sql_runner.MAX_RESULT_CHARACTERS", 50_000):
            with self.assertRaisesRegex(DatabaseError, "too large"):
                backend.run(query, 1000, 5)
        self.assertEqual(len(backend.run(query, 1000, 5).data), 100)

    def test_values_arrive_unchanged(self):
        data = pd.DataFrame({
            "text": ["a", None, "Wärme", "a"],
            "mixed": pd.Series([1, True, "x", 85123.0], dtype=object),
            "day": pd.to_datetime([
                "2024-01-02 10:11:12", None, "2024-01-02 00:00:00", "2024-01-03 00:00:00",
            ]),
        })  # fmt: skip
        backend = DatasetBackend(data)
        rows = backend._connection.execute('SELECT * FROM "dataset"').fetchall()
        self.assertEqual(rows, [
            ("a", "1", "2024-01-02 10:11:12"),
            (None, "True", None),
            ("Wärme", "x", "2024-01-02 00:00:00"),
            ("a", "85123", "2024-01-03 00:00:00"),
        ])  # fmt: skip


class ClaudeSqlTests(unittest.TestCase):
    SCHEMA = Schema({"sales": {"a": "INTEGER"}}, ["sales.shop_id -> shop.id"])

    def write(self, *answers, stop="end_turn"):
        replies = [
            mock.Mock(
                stop_reason=stop, content=[mock.Mock(type="text", text=a)],
                usage=mock.Mock(input_tokens=10, output_tokens=5, cache_creation_input_tokens=0,
                                cache_read_input_tokens=0),
            ) for a in answers
        ]  # fmt: skip
        with mock.patch("src.ai_claude.send", side_effect=replies) as self.send:
            return write_with_claude(None, self.SCHEMA, "mysql", "How many?")

    @staticmethod
    def answer(sql):
        return json.dumps({"sql": sql, "explanation": "Counts.", "assumptions": ["None"]})

    def test_draft(self):
        draft = self.write(self.answer("SELECT COUNT(*) AS n FROM sales"))
        self.assertEqual((draft.source, draft.explanation), ("Claude", "Counts."))
        sent = self.send.call_args.args[2][0]["content"]
        self.assertIn("Table sales: a INTEGER", sent)
        self.assertIn("sales.shop_id -> shop.id", sent)

    def test_unsafe_sql_gets_one_correction(self):
        draft = self.write(self.answer("DROP TABLE sales"), self.answer("SELECT 1"))
        self.assertEqual((draft.sql, draft.usage.requests), ("SELECT 1", 2))
        with self.assertRaisesRegex(ProviderError, "safety check"):
            self.write(self.answer("DROP TABLE sales"), self.answer("SELECT * FROM secret"))

    def test_unusable_answers(self):
        self.assertEqual(self.write(self.answer("")).sql, "")
        for text, stop in [("no json", "end_turn"), ("[]", "end_turn"), ("{}", "refusal")]:
            with self.assertRaises(ProviderError):
                self.write(text, stop=stop)


if __name__ == "__main__":
    unittest.main()
