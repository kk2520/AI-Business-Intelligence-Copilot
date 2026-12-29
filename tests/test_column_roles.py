"""Tests for src/column_roles.py."""

import unittest

import pandas as pd

from src.column_roles import (
    ColumnRoles,
    build_roles,
    get_currency,
    get_id_columns,
    get_role_options,
    suggest_roles,
)

DAY = pd.Timestamp("2026-01-05")


def suggest(data, **options):
    """Return only the roles that got a suggestion, as {role: columns}."""
    found = suggest_roles(pd.DataFrame(data), **options)
    return {role: s.columns for role, s in found.items() if s.columns}


class SuggestRolesTests(unittest.TestCase):
    def test_finds_every_role(self):
        data = {
            "Order Date": [DAY],
            "Revenue": [10.5],
            "Quantity": [2],
            "Unit Price": [5.25],
            "Order ID": ["A1"],
            "Customer ID": ["C1"],
            "Category": ["Toys"],
            "Country": ["UAE"],
            "Product": ["Ball"],
        }
        expected = {
            "date": ("Order Date",),
            "amount": ("Revenue",),
            "quantity": ("Quantity",),
            "unit_price": ("Unit Price",),
            "order": ("Order ID",),
            "customer": ("Customer ID",),
            "category": ("Category",),
            "country": ("Country",),
            "product": ("Product",),
        }
        self.assertEqual(suggest(data), expected)

    def test_name_styles_are_equivalent(self):
        for name in ["OrderDate", "order_date", "ORDER DATE", "Order-Date"]:
            self.assertEqual(suggest({name: [DAY]}), {"date": (name,)})
        for name in ["InvoiceNo", "invoice_no", "Invoice Number", "INVOICE_NO"]:
            self.assertEqual(suggest({name: ["A1"]}), {"order": (name,)})

    def test_type_must_fit_as_well_as_the_name(self):
        self.assertEqual(suggest({"Order Date": [5], "Quantity": ["many"]}), {})
        # An invoice amount is not an invoice number.
        self.assertEqual(suggest({"Invoice": [120.55]}), {})
        self.assertEqual(suggest({"Revenue": [None, None]}), {})
        self.assertEqual(suggest({"Quantity": [True, False]}), {})

    def test_similar_names_are_not_confused(self):
        names = ["Order Status", "Order Priority", "Customer Age", "Sales Person"]
        self.assertEqual(suggest({name: ["x"] for name in names}), {})
        # Plural names usually hold counts, not identifiers.
        self.assertEqual(suggest({"Orders": [5], "Customers": [3]}), {})
        found = suggest({"Product Category": ["Toys"]})
        self.assertEqual(found, {"category": ("Product Category",)})

    def test_costs_and_rates_are_never_revenue(self):
        names = ["Total Cost", "Sales Tax", "Discount Amount", "Profit Total",
                 "Average Sales", "Sales %", "Target Revenue"]  # fmt: skip
        # Costs have their own role; they are still never revenue or a price.
        found = suggest({name: [1.5] for name in names})
        self.assertEqual(found, {"cost": ("Total Cost",)})

    def test_price_is_a_unit_price_and_total_price_is_revenue(self):
        self.assertEqual(suggest({"Price": [1.5]}), {"unit_price": ("Price",)})
        self.assertEqual(suggest({"Total Price": [1.5]}), {"amount": ("Total Price",)})

    def test_better_names_win(self):
        found = suggest({"Customer": ["Ann"], "Customer ID": ["C1"]})
        self.assertEqual(found["customer"], ("Customer ID",))
        found = suggest({"Product ID": ["P1"], "Product Name": ["Ball"]})
        self.assertEqual(found["product"], ("Product Name",))
        found = suggest({"Ship Date": [DAY], "Order Date": [DAY]})
        self.assertEqual(found["date"], ("Order Date",))

    def test_equal_matches_are_left_to_the_user(self):
        data = pd.DataFrame({"Gross Sales": [2.5], "Net Sales": [1.5]})
        suggestion = suggest_roles(data)["amount"]
        self.assertEqual(suggestion.columns, ())
        self.assertIn("Gross Sales, Net Sales", suggestion.note)

    def test_text_that_needs_converting_is_explained(self):
        data = pd.DataFrame({"Order Date": ["01/02/2026"], "Price": ["AED 5"]})
        found = suggest_roles(data)
        for role, column in [("date", "Order Date"), ("unit_price", "Price")]:
            self.assertEqual(found[role].columns, ())
            self.assertIn(f"{column} is stored as text", found[role].note)

    def test_currency_columns_form_one_group(self):
        for names in [("Sales_AED", "Sales_USD"), ("sales_aed", "sales_usd")]:
            self.assertEqual(suggest({n: [1.5] for n in names}), {"amount": names})
        # Different amounts are still a choice for the user.
        self.assertEqual(suggest({"Gross_Sales_AED": [1.5], "Net_Sales_USD": [1.5]}), {})

    def test_ignores_kept_originals_and_excluded_columns(self):
        data = {"Price_AED": [1.5], "Price_original": ["AED 1.5"], "Sales": [0.1]}
        found = suggest(data, ignored=["Sales"])
        self.assertEqual(found, {"unit_price": ("Price_AED",)})

    def test_non_sales_and_empty_data(self):
        staff = {"Employee ID": ["E1"], "Department": ["HR"], "Hire Date": [DAY],
                 "Salary": [5000.5], "Age": [30]}  # fmt: skip
        expected = {"date": ("Hire Date",), "category": ("Department",)}
        self.assertEqual(suggest(staff), expected)
        self.assertEqual(suggest({}), {})
        self.assertEqual(suggest({"Revenue": []}), {})


class RoleHelperTests(unittest.TestCase):
    def test_options_depend_on_type_not_name(self):
        data = pd.DataFrame(
            {"Datum": [DAY], "Betrag": [1.5], "Land": ["DE"], "Jahr": [2026]}
        )
        self.assertEqual(get_role_options(data, "date"), [("Datum",)])
        self.assertEqual(get_role_options(data, "amount"), [("Betrag",), ("Jahr",)])
        self.assertEqual(get_role_options(data, "category"), [("Land",), ("Jahr",)])

    def test_same_currency_twice_is_not_grouped(self):
        data = pd.DataFrame({"P_AED": [1.5], "P_AED_2": [2.5], "P_USD": [3.5]})
        options = get_role_options(data, "amount")
        self.assertEqual(options, [("P_AED", "P_USD"), ("P_AED_2",)])

    def test_get_currency(self):
        names = ["Price_AED", "price_usd", "Price (USD)", "Price", "Used", "price_aed_2"]
        expected = ["AED", "USD", "USD", None, None, "AED"]
        self.assertEqual([get_currency(name) for name in names], expected)

    def test_id_columns_need_the_name_and_whole_numbers(self):
        data = pd.DataFrame(
            {
                "Customer ID": [17850.0, None],
                "Units": [1, 2],
                "Rate No": [1.5, 2.5],
                "Order ID": ["A1", "A2"],
            }
        )
        self.assertEqual(get_id_columns(data), ["Customer ID"])

    def test_every_id_word_works_for_roles_but_a_phone_is_not_an_id(self):
        for word in ["ID", "Identifier", "No", "Nr", "Num", "Number", "Code", "Key"]:
            name = f"Customer {word}"
            self.assertEqual(suggest({name: ["C1"]}), {"customer": (name,)})
            # "Num" often means a count, so such a column stays in Analytics.
            expected = [] if word == "Num" else [name]
            self.assertEqual(get_id_columns(pd.DataFrame({name: [1]})), expected)
        self.assertEqual(suggest({"Customer Phone": ["0501234567"]}), {})

    def test_build_roles(self):
        roles = build_roles({"date": ("When",), "amount": ("A", "B"), "order": ()})
        self.assertEqual(roles, ColumnRoles(date="When", amount=("A", "B")))


if __name__ == "__main__":
    unittest.main()
