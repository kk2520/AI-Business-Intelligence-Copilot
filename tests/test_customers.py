"""Tests for src/customers.py and src/insights.py. Values calculated by hand."""

import unittest

import pandas as pd

from src import customers, insights, kpis
from src.column_roles import ColumnRoles

ROLES = ColumnRoles(
    date="Date", amount=("Sales",), order="Order", customer="Client",
    product="Item", country="Country",
)  # fmt: skip


def make(rows):
    """rows: (order, client, date, sales)"""
    df = pd.DataFrame(rows, columns=["Order", "Client", "Date", "Sales"])
    df["Date"] = pd.to_datetime(df["Date"])
    df["Item"], df["Country"] = "Lamp", "UAE"
    return df


SALES = make(
    [
        ("1", "A", "2026-01-10", 100),
        ("2", "B", "2026-01-15", 50),
        ("3", "A", "2026-02-01", 30),
        ("4", "C", "2026-02-20", 70),
        ("5", "A", "2026-03-31", 20),
        ("6", "B", "2026-03-31", -50),  # A return is not a purchase.
        ("7", None, "2026-03-05", 80),
    ]
)


def prepare(df=SALES):
    return kpis.prepare_data(df, ROLES)


class CustomerTableTests(unittest.TestCase):
    def test_hand_calculated_example(self):
        table = customers.build_customer_table(prepare(), SALES["Client"])
        table = table.set_index("customer")
        self.assertEqual(table["revenue"].to_dict(), {"A": 150, "C": 70, "B": 0})
        self.assertEqual(table["orders"].to_dict(), {"A": 3, "C": 1, "B": 1})
        self.assertEqual(table["days_since_last"].to_dict(), {"A": 0, "C": 39, "B": 75})

    def test_summary(self):
        # Orders: A 3, B 1, C 1. Revenue: A 150, B 0, C 70.
        table = customers.build_customer_table(prepare(), SALES["Client"])
        summary = customers.summarise_customers(table)
        self.assertEqual(summary.customers, 3)
        self.assertAlmostEqual(summary.returning_share, 1 / 3)
        self.assertAlmostEqual(summary.orders_per_customer, 5 / 3)
        self.assertAlmostEqual(summary.revenue_per_customer, 220 / 3)
        # Somebody with only a return is a customer, but not a buyer.
        only_return = make([("1", "A", "2026-01-01", -5)])
        table = customers.build_customer_table(prepare(only_return), only_return["Client"])
        self.assertIsNone(customers.summarise_customers(table).returning_share)
        # Without orders and revenue there is only the number.
        summary = customers.summarise_customers(pd.DataFrame({"customer": ["A"]}))
        self.assertEqual((summary.customers, summary.orders_per_customer), (1, None))

    def test_coverage(self):
        result = customers.get_customer_coverage(prepare())
        self.assertEqual((result.rows, result.rows_with_customer), (7, 6))
        self.assertAlmostEqual(result.revenue_share, 270 / 350)

    def test_without_orders_active_days_are_counted(self):
        roles = ColumnRoles(date="Date", customer="Client")
        df = make([("", "A", "2026-01-01", 1), ("", "A", "2026-01-01", 1)])
        table = customers.build_customer_table(kpis.prepare_data(df, roles), df["Client"])
        self.assertEqual(table["orders"].tolist(), [1])


class RfmTests(unittest.TestCase):
    def score(self, recency, orders, revenue):
        table = pd.DataFrame(
            {"days_since_last": recency, "orders": orders, "revenue": revenue}
        )
        return customers.score_rfm(table)

    def test_scores_are_fifths_and_ties_share_a_score(self):
        scored = self.score([1, 2, 3, 4, 5], [5, 4, 3, 1, 1], [50, 40, 30, 20, 10])
        self.assertEqual(scored["r"].tolist(), [5, 4, 3, 2, 1])
        # The two customers with one order share rank 1.5 of 5: 0.3 x 5 = 1.5 -> 2.
        self.assertEqual(scored["f"].tolist(), [5, 4, 3, 2, 2])
        self.assertEqual(scored["m"].tolist(), [5, 4, 3, 2, 1])
        self.assertEqual(
            scored["segment"].tolist(),
            ["Champions", "Champions", "Promising", "Inactive", "Inactive"],
        )

    def test_every_score_gives_a_known_segment(self):
        for r in range(1, 6):
            for f in range(1, 6):
                for m in range(1, 6):
                    self.assertIn(customers._get_segment(r, f, m), customers.SEGMENTS)
        self.assertEqual(customers._get_segment(1, 5, 5), "At risk")
        self.assertEqual(customers._get_segment(5, 1, 1), "New or occasional")

    def test_too_few_customers_or_columns(self):
        self.assertTrue(self.score([1, 2], [1, 1], [5, 5]).empty)
        self.assertTrue(customers.score_rfm(pd.DataFrame({"customer": ["A"] * 9})).empty)

    def test_customers_with_only_returns_are_left_out(self):
        scored = self.score([1, 2, 3, 4, 5, 6], [1, 1, 1, 1, 1, 0], [9, 9, 9, 9, 9, -9])
        self.assertEqual(len(scored), 5)

    def test_segment_summary_adds_up(self):
        scored = self.score([1, 2, 3, 4, 5], [5, 4, 3, 1, 1], [50, 40, 30, 20, 10])
        summary = customers.summarise_segments(scored)
        self.assertEqual(summary["segment"].tolist(), ["Champions", "Promising", "Inactive"])
        self.assertEqual(summary["customers"].sum(), 5)
        self.assertAlmostEqual(summary["revenue_share"].iloc[0], 90 / 150)


class RetentionTests(unittest.TestCase):
    def test_new_and_returning(self):
        table = customers.count_new_and_returning(prepare(), "month")
        self.assertEqual(table["active"].tolist(), [2, 2, 1])
        self.assertEqual(table["new"].tolist(), [2, 1, 0])
        self.assertEqual(table["returning"].tolist(), [0, 1, 1])

    def test_monthly_retention(self):
        table = customers.calculate_retention(prepare())
        # January: A and B, only A came back. February: A and C, only A came back.
        self.assertEqual(table["customers"].tolist(), [2, 2])
        self.assertEqual(table["retention"].tolist(), [0.5, 0.5])

    def test_an_unfinished_month_is_not_a_loss_of_customers(self):
        df = SALES[SALES["Date"] < "2026-03-31"]  # Now March stops on the 5th.
        table = customers.calculate_retention(prepare(df))
        self.assertEqual(len(table), 1)
        cohorts = customers.build_cohorts(prepare(df))
        self.assertTrue(pd.isna(cohorts.iloc[1].get(1)))

    def test_cohorts(self):
        cohorts = customers.build_cohorts(prepare())
        self.assertEqual(cohorts["customers"].tolist(), [2, 1])
        self.assertEqual(cohorts.iloc[0, 1:].tolist(), [1, 0.5, 0.5])
        self.assertEqual(cohorts.iloc[1, 1:3].tolist(), [1, 0])
        self.assertTrue(pd.isna(cohorts.iloc[1, 3]))  # April is not in the data.

    def test_no_customers_or_dates(self):
        df = SALES.assign(Client=None)
        self.assertTrue(customers.build_cohorts(prepare(df)).empty)
        self.assertTrue(customers.calculate_retention(prepare(df)).empty)
        self.assertTrue(customers.count_new_and_returning(prepare(df), "month").empty)

    def test_inactive_days(self):
        # Gaps between purchases of A: 22 and 58 days. 90% quantile: 22 + 0.9 x 36.
        self.assertEqual(customers.suggest_inactive_days(prepare()), 54)
        self.assertEqual(customers.suggest_inactive_days(prepare(SALES.head(2))), 90)


class CustomerValueTests(unittest.TestCase):
    def test_estimate(self):
        df = make([("1", "A", "2025-01-01", 300), ("2", "B", "2025-12-31", 100)])
        data = prepare(df)
        table = customers.build_customer_table(data, df["Client"])
        result = customers.estimate_customer_value(table, data, years=2, margin=0.5)
        yearly = 200 * 365.25 / 365
        self.assertAlmostEqual(result.yearly_revenue_per_customer, yearly)
        self.assertAlmostEqual(result.lifetime_value, yearly)  # x 2 years x 50%

    def test_too_little_history(self):
        data = prepare(SALES.head(3))
        table = customers.build_customer_table(data, SALES["Client"])
        self.assertIsNone(customers.estimate_customer_value(table, data, 1))


class InsightTests(unittest.TestCase):
    def find(self, df, earlier=None):
        data = prepare(df)
        return insights.find_insights(df, data, ROLES, "AED", earlier)

    def test_decline_is_a_risk_with_its_cause(self):
        data = prepare()
        january, february = data.iloc[:2], data.iloc[2:4]
        found = insights.find_insights(SALES, february, ROLES, "AED", january)
        first = next(i for i in found if i.title == "Revenue fell")
        self.assertEqual(first.kind, "risk")
        self.assertIn("33.3%, from AED 150.00 to AED 100.00", first.text)
        self.assertIn("average order value AED -50.00".replace("AED -", "-AED "), first.text)

    def test_risks_come_first_and_missing_customers_are_reported(self):
        found = self.find(SALES)
        kinds = [i.kind for i in found]
        self.assertEqual(kinds, sorted(kinds, key=["risk", "opportunity", "fact"].index))
        self.assertIn("Sales without a customer", [i.title for i in found])
        self.assertIn("High returns", [i.title for i in found])  # 50 of 350.

    def test_every_insight_names_its_calculation(self):
        self.assertTrue(all(i.calculation for i in self.find(SALES)))

    def test_no_rows_or_no_amounts(self):
        self.assertEqual(self.find(SALES.head(0)), [])
        data = kpis.prepare_data(SALES, ColumnRoles(date="Date"))
        self.assertEqual(insights.find_insights(SALES, data, ColumnRoles(date="Date")), [])


if __name__ == "__main__":
    unittest.main()
