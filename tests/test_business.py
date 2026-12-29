"""Tests for src/business.py and the financial KPIs. Values calculated by hand."""

import unittest
from datetime import date

import pandas as pd

from src import business, kpis
from src.column_roles import ColumnRoles, suggest_roles

ROLES = ColumnRoles(
    date="Date", amount=("Sales",), quantity="Qty", order="Order",
    customer="Client", product="Item", cost=("Cost",),
)  # fmt: skip


def make_sales():
    """January: A1 (100 + 50), A2 (200). February: A3 (90), return R4 (-40)."""
    return pd.DataFrame(
        {
            "Order": ["A1", "A1", "A2", "A3", "R4"],
            "Client": ["X", "X", "Y", "X", "Y"],
            "Date": pd.to_datetime(
                ["2026-01-05", "2026-01-05", "2026-01-20", "2026-02-03", "2026-02-10"]
            ),
            "Item": ["Lamp", "Jam", "Lamp", "Jam", "Lamp"],
            "Qty": [1, 5, 2, 9, -1],
            "Sales": [100.0, 50.0, 200.0, 90.0, -40.0],
            "Cost": [60.0, 20.0, 120.0, None, -24.0],
        }
    )


def prepare(df=None, roles=ROLES):
    return kpis.prepare_data(make_sales() if df is None else df, roles)


class FinancialKpiTests(unittest.TestCase):
    def test_hand_calculated_example(self):
        data = prepare()
        expected = {
            "revenue": 400,
            "gross_revenue": 440,
            "returns_value": -40,
            "cost": 176,
            # Only rows with both: 310 revenue - 176 cost.
            "gross_profit": 134,
            "gross_margin": 134 / 310,
        }
        for kpi, value in expected.items():
            self.assertAlmostEqual(business.calculate(data, ROLES, kpi), value, 9, kpi)

    def test_missing_cost_is_never_zero(self):
        roles = ColumnRoles(amount=("Sales",))
        data = prepare(roles=roles)
        for kpi in ["cost", "gross_profit", "gross_margin"]:
            self.assertIsNone(business.calculate(data, roles, kpi))
            self.assertIn("cost column", kpis.get_missing_requirement(roles, kpi))

    def test_cost_from_quantity_and_unit_cost(self):
        df = pd.DataFrame({"Qty": [2, 3], "Price": [10.0, 10.0], "Unit cost": [4.0, 5.0]})
        roles = ColumnRoles(quantity="Qty", unit_price=("Price",), unit_cost=("Unit cost",))
        data = kpis.prepare_data(df, roles)
        self.assertEqual(business.calculate(data, roles, "cost"), 23)
        self.assertEqual(business.calculate(data, roles, "gross_profit"), 27)

    def test_cost_in_another_currency_is_not_subtracted(self):
        df = pd.DataFrame({"Sales_AED": [100.0], "Total cost_USD": [10.0]})
        roles = ColumnRoles(amount=("Sales_AED",), cost=("Total cost_USD",))
        data = kpis.prepare_data(df, roles, "AED")
        self.assertIsNone(business.calculate(data, roles, "gross_profit"))
        status = {s.name: s.status for s in business.list_metric_status(data, roles)}
        self.assertEqual(status["Gross profit"], "unavailable")
        self.assertEqual(status["Net revenue"], "actual")
        self.assertEqual(status["Cash flow"], "unavailable")

    def test_margin_without_positive_revenue_is_missing(self):
        df = pd.DataFrame({"Sales": [-5.0], "Cost": [1.0]})
        roles = ColumnRoles(amount=("Sales",), cost=("Cost",))
        self.assertIsNone(
            business.calculate(kpis.prepare_data(df, roles), roles, "gross_margin")
        )

    def test_a_plain_cost_column_is_left_to_the_user(self):
        df = pd.DataFrame(
            {"Cost": [1.5], "Total Cost": [3.0], "Unit Cost": [1.5], "Budget": [9.0]}
        )
        found = {role: s.columns for role, s in suggest_roles(df).items() if s.columns}
        expected = {
            "cost": ("Total Cost",), "unit_cost": ("Unit Cost",), "budget": ("Budget",)
        }  # fmt: skip
        self.assertEqual(found, expected)
        self.assertEqual(suggest_roles(df[["Cost"]])["cost"].columns, ())

    def test_quarterly_trend(self):
        trend = kpis.calculate_trend(
            prepare(), "revenue", "quarter", date(2025, 12, 1), date(2026, 3, 31)
        )
        self.assertEqual(trend["value"].tolist(), [0, 400])
        self.assertEqual(trend["is_complete"].tolist(), [False, True])
        self.assertEqual(
            kpis.count_periods(date(2025, 12, 1), date(2026, 3, 31), "quarter"), 2
        )

    def test_quarters_ignore_missing_dates(self):
        dates = pd.Series(pd.to_datetime(["2026-05-31", None, "2026-12-01"]))
        starts = kpis.get_period_starts(dates, "quarter")
        self.assertEqual(starts[0], pd.Timestamp("2026-04-01"))
        self.assertTrue(pd.isna(starts[1]))
        self.assertEqual(starts[2], pd.Timestamp("2026-10-01"))


class ReturnTests(unittest.TestCase):
    def test_return_rates(self):
        result = business.summarise_returns(prepare())
        self.assertEqual((result.returned_orders, result.value), (1, -40))
        self.assertAlmostEqual(result.order_rate, 1 / 4)
        self.assertAlmostEqual(result.value_rate, 40 / 440)

    def test_without_orders_or_amounts(self):
        data = kpis.prepare_data(make_sales(), ColumnRoles(quantity="Qty"))
        self.assertEqual(
            business.summarise_returns(data), business.ReturnSummary(None, None, None, None)
        )


class ItemTests(unittest.TestCase):
    def test_ranking(self):
        df = make_sales()
        table = business.rank_items(prepare(df), df["Item"]).set_index("item")
        self.assertEqual(table["revenue"].to_dict(), {"Lamp": 260, "Jam": 140})
        self.assertEqual(table["units"].to_dict(), {"Lamp": 2, "Jam": 14})
        self.assertEqual(table["orders"].to_dict(), {"Lamp": 2, "Jam": 2})
        self.assertAlmostEqual(table.loc["Lamp", "share"], 0.65)
        self.assertAlmostEqual(table.loc["Lamp", "return_rate"], 40 / 300)

    def test_abc_classes_and_negative_items(self):
        df = pd.DataFrame({"Item": list("ABCDE"), "Sales": [80.0, 15, 4, 1, -20]})
        roles = ColumnRoles(amount=("Sales",))
        table = business.rank_items(kpis.prepare_data(df, roles), df["Item"])
        self.assertEqual("".join(table["abc_class"]), "ABCCC")
        self.assertAlmostEqual(table["share"].sum(), 1)
        self.assertEqual(table["share"].iloc[-1], 0)  # E only has returns.

    def test_concentration(self):
        result = business.measure_concentration(pd.Series([50.0, 30, 20, -5]))
        self.assertEqual((result.items, result.items_for_80_percent), (3, 2))
        self.assertAlmostEqual(result.hhi, 2500 + 900 + 400)
        self.assertIsNone(business.measure_concentration(pd.Series([-1.0, 0])))

    def test_change_per_item(self):
        df = make_sales()
        data = prepare(df)
        january, february = data[df["Date"] < "2026-02-01"], data[df["Date"] >= "2026-02-01"]
        table = business.compare_items(february, january, df["Item"]).set_index("item")
        self.assertEqual(table["change"].to_dict(), {"Jam": 40, "Lamp": -340})
        self.assertEqual(table.loc["Jam", "change_percent"], 80)

    def test_new_items_have_no_percentage_and_blank_amounts_are_left_out(self):
        df = pd.DataFrame({"Item": ["Old", "New", "Blank"], "Sales": [5.0, 7.0, None]})
        data = kpis.prepare_data(df, ColumnRoles(amount=("Sales",)))
        table = business.compare_items(data.iloc[1:], data.iloc[:1], df["Item"])
        self.assertEqual(table["item"].tolist(), ["New", "Old"])
        self.assertTrue(pd.isna(table["change_percent"].iloc[0]))


class GroupTests(unittest.TestCase):
    def test_share_and_change(self):
        roles = ColumnRoles(amount=("Sales",), order="ID")
        make = lambda rows: pd.DataFrame(rows, columns=["ID", "Sales", "Shop"])  # noqa: E731
        df = make([("1", 60, "A"), ("2", 40, "B"), ("3", 50, "A"), ("4", 10, "C")])
        data = kpis.prepare_data(df, roles)
        table = business.compare_groups(data.head(2), df["Shop"], "revenue", data.tail(2))
        self.assertEqual(table["category"].tolist(), ["A", "B"])
        self.assertEqual(table["share"].tolist(), [0.6, 0.4])
        self.assertEqual(table["previous"].tolist(), [50, 0])  # B had no sales before.
        self.assertAlmostEqual(table["change_percent"][0], 20)
        self.assertTrue(pd.isna(table["change_percent"][1]))
        # Averages do not add up, so they have no share, and no rows is not zero.
        table = business.compare_groups(data.head(2), df["Shop"], "average_order_value", data.tail(2))
        self.assertTrue(table["share"].isna().all())
        self.assertTrue(pd.isna(table.set_index("category")["previous"]["B"]))


    def test_order_blank_names_and_blank_amounts(self):
        df = pd.DataFrame({"Shop": ["B", "A", None, " ", "C", "D"],
                           "Sales": [30.0, 30.0, 15.0, 10.0, None, 15.0]})  # fmt: skip
        original = df.copy()
        data = kpis.prepare_data(df, ColumnRoles(amount=("Sales",)))
        table = business.compare_groups(data, df["Shop"], "revenue")
        # Equal values are sorted by name. C has no amount, which is not the same as zero.
        self.assertEqual(table["category"].tolist(), ["A", "B", "(missing)", "D"])
        self.assertEqual(table["value"].tolist(), [30, 30, 25, 15])
        self.assertEqual(table["share"].tolist(), [0.3, 0.3, 0.25, 0.15])
        self.assertTrue(table["previous"].isna().all())  # Nothing to compare with
        pd.testing.assert_frame_equal(df, original)


class ProfitStepTests(unittest.TestCase):
    ROLES = ColumnRoles(amount=("Sales",), cost=("Cost",))

    def steps(self, rows):
        df = pd.DataFrame(rows, columns=["Sales", "Cost"])
        found = business.explain_profit(kpis.prepare_data(df, self.ROLES), self.ROLES)
        return [(step.name, step.value) for step in found]

    def test_steps_add_up_when_some_costs_are_missing(self):
        steps = self.steps([(100, 60), (50, None), (-20, -10)])
        self.assertEqual(steps, [
            ("Gross revenue", 150), ("Returns", -20), ("Net revenue", 130),
            ("Revenue without a cost", -50), ("Cost", -50), ("Gross profit", 30),
        ])  # fmt: skip

    def test_without_costs_or_revenue(self):
        self.assertEqual([n for n, _ in self.steps([(5.0, None)])],
                         ["Gross revenue", "Returns", "Net revenue"])  # fmt: skip
        self.assertEqual(self.steps([(None, 5.0)]), [])


class DriverTests(unittest.TestCase):
    def test_effects_add_up_to_the_change(self):
        df = make_sales().iloc[:4]
        data = prepare(df)
        result = business.explain_revenue_change(data.iloc[3:], data.iloc[:3])
        # January: 2 orders of 175. February: 1 order of 90.
        self.assertEqual(result.change, -260)
        self.assertEqual(result.from_orders, -175)
        self.assertEqual(result.from_order_value, -85)
        self.assertAlmostEqual(result.from_other, 0)

    def test_needs_orders(self):
        data = kpis.prepare_data(make_sales(), ColumnRoles(amount=("Sales",)))
        self.assertIsNone(business.explain_revenue_change(data, data))


if __name__ == "__main__":
    unittest.main()
