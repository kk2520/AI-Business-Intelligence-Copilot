"""Tests for src/kpis.py. Expected values were calculated by hand."""

import unittest
from datetime import date

import pandas as pd

from src import kpis
from src.column_roles import ColumnRoles
from src.kpis import Filters

ROLES = ColumnRoles(
    date="When",
    quantity="Qty",
    unit_price=("Price",),
    order="Order",
    customer="Client",
)


def make_sales():
    """Three invoices: 15.30 + 20.34, then 34.80, then a return of -27.50."""
    return pd.DataFrame(
        {
            "Order": ["A1", "A1", "A2", "C3"],
            "Client": ["X", "X", None, "Y"],
            "When": pd.to_datetime(
                [
                    "2026-01-05 08:26",
                    "2026-01-05 08:26",
                    "2026-02-10 23:59",
                    "2026-02-20 00:00",
                ]
            ),
            "Qty": [6, 6, 24, -1],
            "Price": [2.55, 3.39, 1.45, 27.50],
            "Type": ["Lamp", "Jam", "Jam", "Lamp"],
        }
    )


def make_two_currencies():
    """Five orders: two in AED, two in USD and one without an amount."""
    return pd.DataFrame(
        {
            "Order": ["1", "2", "3", "4", "5"],
            "Client": ["A", "B", "C", "D", "E"],
            "Qty": [1, 2, 3, 4, 5],
            "Sales_AED": [100.0, 300.0, None, None, None],
            "Sales_USD": [None, None, 50.0, 70.0, None],
            "Type": ["Toys", "Toys", "Toys", "Books", "Books"],
        }
    )


MONEY_ROLES = ColumnRoles(
    amount=("Sales_AED", "Sales_USD"), order="Order", customer="Client", quantity="Qty"
)


def values(df, roles, currency=None, filters=Filters(), **options):
    """Return {kpi: value} for the rows that match the filters."""
    data = kpis.prepare_data(df, roles, currency, **options)
    selected = data[kpis.get_filter_mask(df, filters, roles.date)]
    results = kpis.calculate_kpis(selected, roles, currency)
    return {
        key: None if kpi.value is None else round(kpi.value, 6)
        for key, kpi in results.items()
    }


class KpiTests(unittest.TestCase):
    def test_hand_calculated_example(self):
        expected = {
            "revenue": 42.94,
            "orders": 2,  # The return C3 is not an order.
            "average_order_value": 21.47,
            "customers": 2,  # The blank customer is ignored.
            "units_sold": 35,
        }
        self.assertEqual(values(make_sales(), ROLES), expected)

    def test_amount_column_is_used_before_quantity_times_price(self):
        df = make_sales().assign(Total=[1.0, 2.0, 3.0, 4.0])
        roles = ColumnRoles(amount=("Total",), quantity="Qty", unit_price=("Price",))
        self.assertEqual(values(df, roles)["revenue"], 10)
        self.assertEqual(kpis.get_revenue_source(roles, None), "Total")
        self.assertEqual(kpis.get_revenue_source(ROLES, None), "Qty × Price")

    def test_missing_columns_are_explained_and_never_zero(self):
        df = make_sales()
        results = kpis.calculate_kpis(kpis.prepare_data(df, ColumnRoles()), ColumnRoles())
        for key, kpi in results.items():
            with self.subTest(key):
                self.assertIsNone(kpi.value)
                self.assertTrue(kpi.reason.startswith("Needs"))
        # A price alone is not revenue.
        price_only = ColumnRoles(unit_price=("Price",), order="Order")
        self.assertIsNone(values(df, price_only)["revenue"])
        # Without amounts, returns cannot be recognised, so every ID counts.
        self.assertEqual(values(df, price_only)["orders"], 3)

    def test_blank_values(self):
        df = pd.DataFrame(
            {"Order": ["1", " ", None, "1 "], "Sales": [10.0, 5.0, None, 20.0]}
        )
        roles = ColumnRoles(amount=("Sales",), order="Order")
        result = values(df, roles)
        self.assertEqual(result["revenue"], 35)
        self.assertEqual(result["orders"], 1)
        # The 5.00 has no order ID, so it is not part of the average.
        self.assertEqual(result["average_order_value"], 30)

        blank = df.assign(Sales=float("nan"))
        results = kpis.calculate_kpis(kpis.prepare_data(blank, roles), roles)
        self.assertIsNone(results["revenue"].value)
        self.assertIn("no amounts", results["revenue"].reason)
        self.assertIsNone(results["average_order_value"].value)

    def test_infinite_amounts_are_treated_as_missing(self):
        df = pd.DataFrame({"Sales": [1.0, float("inf")]})
        roles = ColumnRoles(amount=("Sales",))
        self.assertEqual(values(df, roles)["revenue"], 1)
        self.assertEqual(kpis.count_amounts(kpis.prepare_data(df, roles)).without_amount, 1)

    def test_placeholder_ids_are_not_customers(self):
        df = make_sales().fillna({"Client": "Unknown"})
        self.assertEqual(values(df, ROLES)["customers"], 3)
        self.assertEqual(values(df, ROLES, ignored_ids=("Unknown",))["customers"], 2)

    def test_mixed_and_numeric_ids(self):
        df = pd.DataFrame({"Order": [536365, "C5", 536365], "Client": [1.0, None, 2.0]})
        result = values(df, ColumnRoles(order="Order", customer="Client"))
        self.assertEqual((result["orders"], result["customers"]), (2, 2))

    def test_no_rows(self):
        nothing = Filters(values={"Type": ("Cars",)})
        result = values(make_sales(), ROLES, filters=nothing)
        self.assertEqual(result["revenue"], 0)
        self.assertEqual(result["orders"], 0)
        self.assertIsNone(result["average_order_value"])
        self.assertEqual(values(make_sales().head(0), ROLES)["units_sold"], 0)

    def test_metric_aggregations(self):
        df = pd.DataFrame({"Age": [20, 30, 70, None]})
        data = kpis.prepare_data(df, ColumnRoles(), metric_column="Age")
        expected = {"sum": 120, "mean": 40, "median": 30, "count": 3}
        for aggregation, value in expected.items():
            self.assertEqual(kpis.calculate_value(data, "metric", aggregation), value)
        self.assertIsNone(kpis.calculate_value(data.head(0), "metric", "mean"))

    def test_input_is_not_changed(self):
        df = make_sales()
        filters = Filters(date(2026, 1, 1), date(2026, 1, 31), {"Type": ("Jam",)})
        values(df, ROLES, filters=filters)
        kpis.apply_filters(df, filters, "When")["Qty"] = 0
        kpis.has_repeated_totals(df, ROLES)
        pd.testing.assert_frame_equal(df, make_sales())


class CurrencyTests(unittest.TestCase):
    def test_only_money_depends_on_the_currency(self):
        aed = values(make_two_currencies(), MONEY_ROLES, "AED")
        usd = values(make_two_currencies(), MONEY_ROLES, "USD")
        self.assertEqual((aed["revenue"], usd["revenue"]), (400, 120))
        # Divided by the two orders with an amount in that currency, not by five.
        self.assertEqual(aed["average_order_value"], 200)
        self.assertEqual(usd["average_order_value"], 60)
        for key, expected in [("orders", 5), ("customers", 5), ("units_sold", 15)]:
            self.assertEqual((aed[key], usd[key]), (expected, expected))

    def test_missing_amounts_are_counted_by_reason(self):
        data = kpis.prepare_data(make_two_currencies(), MONEY_ROLES, "AED")
        self.assertEqual(kpis.count_amounts(data), kpis.AmountCoverage(5, 2, 2, 1))

    def test_quantity_times_price_per_currency(self):
        df = pd.DataFrame({"Qty": [2, 3], "Price_AED": [5, None], "Price_USD": [None, 7]})
        roles = ColumnRoles(quantity="Qty", unit_price=("Price_AED", "Price_USD"))
        self.assertEqual(kpis.get_currencies(roles), ("AED", "USD"))
        self.assertEqual(values(df, roles, "AED")["revenue"], 10)
        self.assertEqual(values(df, roles, "USD")["revenue"], 21)

    def test_other_currency_is_zero_but_blank_is_unknown(self):
        df = make_two_currencies()
        data = kpis.prepare_data(df, MONEY_ROLES, "AED")
        by_order = kpis.calculate_by_group(data, "revenue", df["Order"])
        self.assertEqual(by_order[["1", "2", "3", "4"]].tolist(), [100, 300, 0, 0])
        self.assertTrue(pd.isna(by_order["5"]))


class OrderCountingTests(unittest.TestCase):
    def setUp(self):
        # O1 is a normal order (100 - 30 = 70) whose Books line was returned.
        # R1 (10 - 60) and R2 (5 - 20) are returns whose Books line is positive.
        self.df = pd.DataFrame(
            {
                "Order": ["O1", "O1", "R1", "R1", "R2", "R2"],
                "Sales": [100.0, -30.0, -60.0, 10.0, -20.0, 5.0],
                "Type": ["Toys", "Books"] * 3,
                "When": pd.to_datetime(["2026-01-31", "2026-02-01"] * 3),
            }
        )
        self.roles = ColumnRoles(amount=("Sales",), order="Order", date="When")

    def orders(self, filters=Filters()):
        return values(self.df, self.roles, filters=filters)["orders"]

    def test_filters_never_reclassify_an_order(self):
        self.assertEqual(self.orders(), 1)
        # Judged on the Books lines alone (-30, +10, +5), the answer would be wrong
        # for every order: the two returns would count and the real order would not.
        for selection in ["Toys", "Books"]:
            filters = Filters(values={"Type": (selection,)})
            data = kpis.prepare_data(self.df, self.roles)
            chosen = data[kpis.get_filter_mask(self.df, filters)]
            counted = chosen.index[chosen["counts_as_order"]]
            self.assertEqual(self.df.loc[counted, "Order"].tolist(), ["O1"])
            self.assertEqual(self.orders(filters), 1)
        # The same is true for dates.
        self.assertEqual(self.orders(Filters(start=date(2026, 2, 1))), 1)

    def test_returned_orders_are_reported(self):
        data = kpis.prepare_data(self.df, self.roles)
        self.assertEqual(kpis.count_returned_orders(data), 2)

    def test_zero_and_rounding_errors_are_not_negative(self):
        # In floating point, 0.3 - 0.1 - 0.2 is slightly below zero.
        self.assertLess(0.3 - 0.1 - 0.2, 0)
        df = pd.DataFrame({"Order": ["Z"] * 3, "Sales": [0.3, -0.1, -0.2]})
        self.assertEqual(values(df, self.roles_without_date())["orders"], 1)
        df = pd.DataFrame({"Order": ["Z"], "Sales": [-0.01]})
        self.assertEqual(values(df, self.roles_without_date())["orders"], 0)

    def roles_without_date(self):
        return ColumnRoles(amount=("Sales",), order="Order")

    def test_currencies_are_judged_separately(self):
        df = pd.DataFrame(
            {
                "Order": ["1", "1", "2", "3"],
                # Order 1: +10 AED and -500 USD. Adding them would look negative.
                "Sales_AED": [10.0, None, None, None],
                "Sales_USD": [None, -500.0, -5.0, None],
            }
        )
        roles = ColumnRoles(amount=("Sales_AED", "Sales_USD"), order="Order")
        for currency in ["AED", "USD"]:
            # Order 2 is a return; order 3 has no amount and still counts.
            self.assertEqual(values(df, roles, currency)["orders"], 2)


class FilterTests(unittest.TestCase):
    def count(self, **filters):
        return len(kpis.apply_filters(make_sales(), Filters(**filters), "When"))

    def test_dates_include_the_whole_end_day(self):
        self.assertEqual(self.count(), 4)
        self.assertEqual(self.count(end=date(2026, 2, 10)), 3)  # Includes 23:59.
        self.assertEqual(self.count(start=date(2026, 1, 6)), 2)

    def test_any_within_a_column_and_all_across_columns(self):
        self.assertEqual(self.count(values={"Type": ("Jam", "Lamp")}), 4)
        self.assertEqual(self.count(values={"Type": ("Jam",), "Client": ("X",)}), 1)
        self.assertEqual(self.count(values={"Type": ()}), 4)

    def test_missing_values_can_be_selected(self):
        self.assertEqual(self.count(values={"Client": ("(missing)",)}), 1)
        options = kpis.get_filter_options(make_sales()["Client"])
        self.assertEqual(options, ["X", "Y", "(missing)"])

    def test_rows_without_a_date_only_count_without_a_range(self):
        df = make_sales()
        df.loc[0, "When"] = pd.NaT
        self.assertEqual(len(kpis.apply_filters(df, Filters(), "When")), 4)
        year = Filters(date(2026, 1, 1), date(2026, 12, 31))
        self.assertEqual(len(kpis.apply_filters(df, year, "When")), 3)

    def test_whole_numbers_have_no_decimals(self):
        options = kpis.get_filter_options(pd.Series([2025.0, 2024.0, None, 1.5]))
        self.assertEqual(options, ["1.5", "2024", "2025", "(missing)"])


class BreakdownTests(unittest.TestCase):
    def test_each_category(self):
        df = make_sales()
        data = kpis.prepare_data(df, ROLES)
        revenue = kpis.calculate_breakdown(data, "revenue", df["Type"])
        self.assertEqual(revenue["category"].tolist(), ["Jam", "Lamp"])
        self.assertEqual(revenue["value"].round(2).tolist(), [55.14, -12.2])
        orders = kpis.calculate_breakdown(data, "orders", df["Type"])
        # A1 has a line in both categories, so it appears in both.
        self.assertEqual(orders["value"].tolist(), [2, 1])

    def test_missing_category_keeps_totals_complete(self):
        df = make_sales()
        data = kpis.prepare_data(df, ROLES)
        table = kpis.calculate_breakdown(data, "revenue", df["Client"])
        self.assertIn("(missing)", table["category"].tolist())
        self.assertAlmostEqual(table["value"].sum(), 42.94)


class PeriodTests(unittest.TestCase):
    def previous(self, start, end, mode="previous"):
        return kpis.get_previous_period(date(*start), date(*end), mode)

    def test_whole_months_compare_with_whole_months(self):
        cases = [
            ((2026, 3, 1), (2026, 3, 31), date(2026, 2, 1), date(2026, 2, 28)),
            ((2024, 3, 1), (2024, 3, 31), date(2024, 2, 1), date(2024, 2, 29)),
            ((2026, 1, 1), (2026, 3, 31), date(2025, 10, 1), date(2025, 12, 31)),
            ((2026, 1, 1), (2026, 12, 31), date(2025, 1, 1), date(2025, 12, 31)),
        ]
        for start, end, *expected in cases:
            self.assertEqual(self.previous(start, end), tuple(expected))

    def test_other_ranges_use_the_same_number_of_days(self):
        expected = (date(2026, 3, 3), date(2026, 3, 9))
        self.assertEqual(self.previous((2026, 3, 10), (2026, 3, 16)), expected)
        one_day = (date(2025, 12, 31), date(2025, 12, 31))
        self.assertEqual(self.previous((2026, 1, 1), (2026, 1, 1)), one_day)

    def test_same_period_last_year(self):
        cases = [
            ((2026, 3, 10), (2026, 3, 16), date(2025, 3, 10), date(2025, 3, 16)),
            ((2024, 2, 1), (2024, 2, 29), date(2023, 2, 1), date(2023, 2, 28)),
            # A whole February stays whole when the earlier year is a leap year.
            ((2025, 2, 1), (2025, 2, 28), date(2024, 2, 1), date(2024, 2, 29)),
        ]
        for start, end, *expected in cases:
            result = self.previous(start, end, "last_year")
            self.assertEqual(result, tuple(expected))

    def test_presets_count_back_from_the_newest_date(self):
        first, last = date(2024, 5, 2), date(2026, 3, 15)
        cases = {
            "all": None,
            "last_30_days": (date(2026, 2, 14), date(2026, 3, 15)),
            "last_month": (date(2026, 2, 1), date(2026, 2, 28)),
            "last_year": (date(2025, 1, 1), date(2025, 12, 31)),
        }
        for preset, expected in cases.items():
            self.assertEqual(kpis.get_preset_range(preset, first, last), expected)
        # The newest month or year counts when it is complete.
        end = date(2025, 12, 31)
        december = (date(2025, 12, 1), end)
        self.assertEqual(kpis.get_preset_range("last_month", first, end), december)
        year = (date(2025, 1, 1), end)
        self.assertEqual(kpis.get_preset_range("last_year", first, end), year)
        # Nothing is offered when the data has no such period.
        start = date(2026, 1, 1)
        self.assertIsNone(kpis.get_preset_range("last_year", start, last))

    def test_date_span(self):
        span = (date(2026, 1, 5), date(2026, 2, 20))
        self.assertEqual(kpis.get_date_span(make_sales()["When"]), span)
        self.assertIsNone(kpis.get_date_span(pd.Series([pd.NaT])))

    def test_compare(self):
        change = kpis.compare(150, 100)
        self.assertEqual((change.absolute, change.percent), (50, 50))
        change = kpis.compare(75, 100)
        self.assertEqual((change.absolute, change.percent), (-25, -25))
        # A percentage of zero or of a negative number would be misleading.
        for previous in [0, -50]:
            change = kpis.compare(100, previous)
            self.assertEqual(change.absolute, 100 - previous)
            self.assertIsNone(change.percent)
        self.assertIsNone(kpis.compare(None, 100))
        self.assertIsNone(kpis.compare(100, None))

    def test_comparison_of_two_periods(self):
        def in_month(month, last_day):
            chosen = Filters(date(2026, month, 1), date(2026, month, last_day))
            return values(make_sales(), ROLES, filters=chosen)

        january, february = in_month(1, 31), in_month(2, 28)
        self.assertEqual(january["revenue"], 35.64)
        self.assertEqual(february["revenue"], 7.3)  # 34.80 - 27.50
        change = kpis.compare(february["revenue"], january["revenue"])
        self.assertAlmostEqual(change.absolute, -28.34)
        self.assertAlmostEqual(change.percent, -79.5174, places=3)


class TrendTests(unittest.TestCase):
    def trend(self, kpi, grain, start, end, df=None, aggregation="sum", **options):
        df = make_sales() if df is None else df
        data = kpis.prepare_data(df, ROLES, **options)
        return kpis.calculate_trend(
            data, kpi, grain, date(*start), date(*end), aggregation
        )

    def test_months_without_rows(self):
        months = (2025, 12, 1), (2026, 3, 31)
        revenue = self.trend("revenue", "month", *months)
        self.assertEqual(revenue["value"].round(2).tolist(), [0, 35.64, 7.3, 0])
        self.assertEqual(revenue["period"].iloc[0], pd.Timestamp("2025-12-01"))
        # An average has no value without orders, so it is a gap instead of 0.
        average = self.trend("average_order_value", "month", *months)["value"]
        self.assertEqual(average.isna().tolist(), [True, False, False, True])
        self.assertAlmostEqual(average[1], 35.64)
        self.assertAlmostEqual(average[2], 7.3)
        customers = self.trend("customers", "month", *months)["value"]
        self.assertEqual(customers.tolist(), [0, 1, 1, 0])

    def test_days_and_years(self):
        days = self.trend("units_sold", "day", (2026, 1, 4), (2026, 1, 6))
        self.assertEqual(days["value"].tolist(), [0, 12, 0])
        years = self.trend("orders", "year", (2025, 1, 1), (2026, 12, 31))
        self.assertEqual(years["value"].tolist(), [0, 2])

    def test_incomplete_periods_are_marked(self):
        trend = self.trend("revenue", "month", (2026, 1, 5), (2026, 3, 15))
        self.assertEqual(trend["is_complete"].tolist(), [False, True, False])

    def test_blank_amounts_are_a_gap_and_undated_rows_are_left_out(self):
        df = make_sales()
        df.loc[2, "Price"] = None
        df.loc[3, "When"] = pd.NaT
        trend = self.trend("revenue", "month", (2026, 1, 1), (2026, 2, 28), df)
        self.assertAlmostEqual(trend["value"][0], 35.64)
        self.assertTrue(pd.isna(trend["value"][1]))

    def test_metric_trend(self):
        months = (2026, 1, 1), (2026, 3, 31)
        chosen = {"metric_column": "Qty", "aggregation": "mean"}
        trend = self.trend("metric", "month", *months, **chosen)["value"]
        self.assertEqual(trend[:2].tolist(), [6, 11.5])
        self.assertTrue(pd.isna(trend[2]))

    def test_number_of_periods(self):
        start, end = date(2024, 12, 31), date(2026, 1, 1)
        counts = [kpis.count_periods(start, end, g) for g in ["day", "month", "year"]]
        self.assertEqual(counts, [367, 14, 3])


class RepeatedTotalTests(unittest.TestCase):
    def test_detects_repeated_order_totals(self):
        roles = ColumnRoles(amount=("Total",), order="Order")
        orders = ["1", "1", "2", "2", "3", "3"]
        repeated = pd.DataFrame({"Order": orders, "Total": [9, 9, 5, 5, 7, 7]})
        self.assertTrue(kpis.has_repeated_totals(repeated, roles))
        lines = pd.DataFrame({"Order": orders, "Total": [9, 1, 5, 5, 7, 2]})
        self.assertFalse(kpis.has_repeated_totals(lines, roles))
        self.assertFalse(kpis.has_repeated_totals(repeated, ColumnRoles()))


if __name__ == "__main__":
    unittest.main()
