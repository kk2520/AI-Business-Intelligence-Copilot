"""Tests for the Copilot. Claude is always replaced by a stand-in; nothing is billed."""

import json
import os
import unittest
from dataclasses import replace
from datetime import date
from types import SimpleNamespace
from unittest import mock

import anthropic
import httpx2
import pandas as pd

from src import ai_claude, ai_tools, kpis
from src.ai_analyst import answer_question, build_dataset_context, is_ai_configured
from src.ai_checks import find_unsupported_numbers
from src.ai_tools import Dataset, ToolError, run_tool
from src.column_roles import ColumnRoles, build_roles, suggest_roles
from src.sample_data import make_sample_data

ROLES = ColumnRoles(
    date="Date", amount=("Sales_AED",), order="Order", customer="Client", product="Item",
    country="Country",
)  # fmt: skip
NO_PERIOD = {"start": None, "end": None, "filters": None}


def make_dataset(roles=ROLES):
    """November: 300 (2 orders). December 1 to 15: 100 (1 order)."""
    df = pd.DataFrame(
        [
            ("1", "Ann", "2025-11-01", "Lamp", "UAE", 100.0),
            ("2", "Bob", "2025-11-20", "Jam", "Oman", 200.0),
            ("3", "Ann", "2025-12-15", "Lamp", "UAE", 100.0),
        ],
        columns=["Order", "Client", "Date", "Item", "Country", "Sales_AED"],
    )
    df["Date"] = pd.to_datetime(df["Date"])
    return Dataset("test", df, kpis.prepare_data(df, roles, "AED"), roles, "AED")


class ToolbarFilterTests(unittest.TestCase):
    """The toolbar gives defaults; what the question names comes first."""

    def ask(self, question, dates=("2025-11-01", "2025-11-30"), **values):
        period = tuple(map(date.fromisoformat, dates)) if dates else None
        values = {column: (value,) for column, value in values.items()}
        return answer_question(replace(make_dataset(), period=period, values=values), question)

    def test_period_and_values_are_used_and_stated(self):
        answer = self.ask("total revenue", Country="UAE")
        self.assertEqual(answer.results[0].values["revenue"], 100)
        self.assertIn("2025-11-01 to 2025-11-30; Country: UAE", answer.results[0].title)
        self.assertIn("Filter of the toolbar: Country: UAE.", answer.assumptions)
        self.assertIn("period of the toolbar", answer.assumptions[0])

    def test_the_question_replaces_the_toolbar(self):
        answer = self.ask("revenue in Oman", Country="UAE")
        self.assertEqual(answer.results[0].values["revenue"], 200)
        self.assertNotIn("Filter of the toolbar: Country: UAE.", answer.assumptions)
        self.assertEqual(self.ask("revenue in December 2025").results[0].values["revenue"], 100)
        self.assertEqual(self.ask("revenue of all time").results[0].values["revenue"], 400)
        self.assertEqual(self.ask("total revenue", None).results[0].values["revenue"], 400)

    def test_comparing_the_values_of_a_filtered_column(self):
        # Within UAE only, "which country" would have one answer; the note says why it has two.
        answer = self.ask("which country has the highest revenue", Country="UAE")
        self.assertEqual(answer.results[0].table["country"].tolist(), ["Oman", "UAE"])
        self.assertIn("filter on Country is not used", " ".join(answer.assumptions))
        self.assertNotIn("Filter of the toolbar: Country: UAE.", answer.assumptions)
        # A filter on another column stays active.
        answer = self.ask("which country has the highest revenue", Item="Lamp")
        self.assertEqual(answer.results[0].table["country"].tolist(), ["UAE"])

    def test_change_uses_the_toolbar_period(self):
        answer = self.ask("why did revenue change", ("2025-12-01", "2025-12-15"))
        # 1 to 15 December (100) against the 15 days before, 16 to 30 November (200).
        self.assertEqual(
            (answer.results[0].values["current"], answer.results[0].values["earlier"]), (100, 200)
        )

    def test_forecast_and_unusual_days_use_the_values(self):
        data = make_sample_data()
        roles = build_roles({r: s.columns for r, s in suggest_roles(data).items()})
        prepared = kpis.prepare_data(data, roles, "AED")
        whole = Dataset("s", data, prepared, roles, "AED")
        uae = replace(whole, values={"Country": ("UAE",)})
        arguments = {"kpi": "revenue", "step": "month", "periods_ahead": 3}
        # The same as a dataset that only has these rows.
        rows = data["Country"] == "UAE"
        only = Dataset("s", data[rows], prepared[rows], roles, "AED")
        self.assertEqual(
            run_tool(uae, "get_forecast", arguments).values,
            run_tool(only, "get_forecast", arguments).values,
        )
        self.assertIn("Country: UAE", run_tool(uae, "get_forecast", arguments).title)
        may = replace(whole, period=(date(2025, 5, 1), date(2025, 5, 31)))
        found = run_tool(may, "get_unusual_periods", {"kpi": "revenue", "step": "day"})
        self.assertEqual({(d.year, d.month) for d in found.table["period"]}, {(2025, 5)})
        self.assertEqual(found.values["checked"], 31)
        findings = run_tool(may, "get_findings", {})
        self.assertIn("2025-05-01 to 2025-05-31", findings.values["revenue_change_period"])


class ToolTests(unittest.TestCase):
    def setUp(self):
        self.dataset = make_dataset()

    def run_tool(self, name, **arguments):
        return run_tool(self.dataset, name, NO_PERIOD | arguments)

    def test_key_figures_with_period_and_filter(self):
        result = self.run_tool(
            "get_kpis", start="2025-11-01", end="2025-11-30",
            filters=[{"dimension": "country", "values": ["uae"]}],
        )  # fmt: skip
        self.assertEqual(result.values["revenue"], 100)
        self.assertNotIn("gross_margin", result.values)  # There is no cost column.

    def test_unfinished_month_is_compared_with_the_same_days(self):
        # 1 to 15 December (100) against 1 to 15 November (100), not all of November.
        result = self.run_tool(
            "compare_periods", start="2025-12-01", end="2025-12-31", kpi="revenue",
            compare_with="previous",
        )  # fmt: skip
        self.assertEqual((result.values["current"], result.values["earlier"]), (100, 100))
        self.assertEqual(result.values["earlier_period"], "2025-11-01 to 2025-11-15")

    def test_customer_names_never_reach_the_model(self):
        result = self.run_tool(
            "rank_items", dimension="customer", kpi="revenue", order="highest", limit=5
        )
        self.assertEqual(result.table["customer"].tolist(), ["Ann", "Bob"])
        sent = json.dumps(result.for_model())
        self.assertNotIn("Ann", sent)
        self.assertIn("Customer 1", sent)

    def test_wrong_requests_are_refused(self):
        rank = {"dimension": "product", "kpi": "revenue", "order": "highest", "limit": 5}
        wrong = [
            ("drop_table", {}),
            ("get_kpis", {"start": "yesterday"}),
            ("get_kpis", {"start": "2025-12-01", "end": "2025-01-01"}),
            ("get_kpis", {"code": "import os"}),
            ("get_kpis", {"filters": [{"dimension": "country", "values": ["Mars"]}]}),
            ("get_kpis", {"filters": ["country"]}),
            ("get_kpis", {"start": "2020-01-01", "end": "2020-12-31"}),
            ("rank_items", rank | {"kpi": "happiness"}),
            ("rank_items", rank | {"kpi": "gross_margin"}),
            ("rank_items", rank | {"dimension": "category"}),
            ("rank_items", rank | {"limit": 10_000}),
            ("rank_items", rank | {"limit": True}),
            ("compare_periods", {"kpi": "revenue", "compare_with": "previous"}),
            ("get_customer_segments", {}),
        ]
        for name, arguments in wrong:
            with self.subTest(name=name, arguments=arguments), self.assertRaises(ToolError):
                self.run_tool(name, **arguments)
        with self.assertRaises(ToolError):
            run_tool(self.dataset, "get_kpis", "everything")

    def test_definitions_are_strict(self):
        for tool in ai_tools.get_tool_definitions():
            schema = tool["input_schema"]
            self.assertTrue(tool["strict"])
            self.assertFalse(schema["additionalProperties"])
            self.assertEqual(schema["required"], list(schema["properties"]))


class OfflineTests(unittest.TestCase):
    def ask(self, question, dataset=None):
        return answer_question(dataset or make_dataset(), question)

    def test_periods_count_back_from_the_data(self):
        answer = self.ask("What was our revenue last month?")
        self.assertIn("AED 300.00", answer.text)
        self.assertIn("2025-11-01 to 2025-11-30", " ".join(answer.assumptions))
        for question, period in [
            ("revenue in Q4 2025", ("2025-10-01", "2025-12-31")),
            ("orders in november 2025", ("2025-11-01", "2025-11-30")),
            ("sales this year", ("2025-01-01", "2025-12-31")),
            ("revenue in the last 15 days", ("2025-12-01", "2025-12-15")),
        ]:
            arguments = self.ask(question).results[0].arguments
            self.assertEqual((arguments["start"], arguments["end"]), period, question)

    def test_period_outside_the_data_is_not_zero(self):
        answer = self.ask("What was our total revenue last year?")
        self.assertFalse(answer.is_answered)
        self.assertIn("no rows for 2024-01-01 to 2024-12-31", answer.text)

    def test_partly_covered_period_is_reported(self):
        notes = " ".join(self.ask("revenue this year").assumptions)
        self.assertIn("not fully covered", notes)

    def test_wrong_assumption_is_corrected(self):
        dataset = make_dataset()
        dataset.df.loc[2, "Sales_AED"] = 900.0
        dataset = Dataset("t", dataset.df, kpis.prepare_data(dataset.df, ROLES, "AED"), ROLES, "AED")
        answer = self.ask("Why did sales decrease this month?", dataset)
        self.assertIn("opposite of what the question assumes", answer.text)

    def test_ranking_filter_and_limit(self):
        answer = self.ask("top 1 product by revenue in Oman")
        self.assertIn("**Jam**: AED 200.00", answer.text)
        self.assertNotIn("Lamp", answer.text)

    def test_products_named_like_ordinary_words_are_not_filters(self):
        # The public retail dataset really has a product called "show".
        dataset = make_dataset()
        df = dataset.df.assign(Item=["show", "sold", "Lamp"])
        dataset = Dataset("t", df, kpis.prepare_data(df, ROLES, "AED"), ROLES, "AED")
        self.assertIn("AED 400.00", self.ask("Show total revenue sold", dataset).text)
        self.assertIn("AED 100.00", self.ask("Show total revenue of the lamp", dataset).text)

    def test_unknown_or_impossible_questions_are_not_guessed(self):
        for question in ["How is the weather?", "", "Tell me a joke", "What is our margin?",
                         "revenue last week", "sales since March", "orders last 3 months"]:  # fmt: skip
            answer = self.ask(question)
            self.assertFalse(answer.is_answered, question)
            self.assertEqual(answer.results, [])

    def test_forecast_and_unusual_days(self):
        df = make_sample_data()
        roles = build_roles({r: s.columns for r, s in suggest_roles(df).items()})
        dataset = Dataset("s", df, kpis.prepare_data(df, roles, "AED"), roles, "AED")
        answer = self.ask("What revenue can we expect in the next 3 months?", dataset)
        self.assertIn("**Estimate**", answer.text)
        self.assertEqual(len(answer.results[0].table), 3)
        self.assertIn("12 May 2025", self.ask("Were there unusual days?", dataset).text)
        self.assertFalse(self.ask("Forecast our revenue").is_answered)  # Too little history.
        self.assertFalse(self.ask("Forecast our margin", dataset).is_answered)

    def test_without_dates(self):
        dataset = make_dataset(ColumnRoles(amount=("Sales_AED",)))
        self.assertIn("AED 400.00", self.ask("total revenue", dataset).text)
        self.assertFalse(self.ask("compare revenue", dataset).is_answered)


class NumberCheckTests(unittest.TestCase):
    EVIDENCE = [{"revenue": 1649631.4, "share": 0.1713, "rows": [{"change": -314.5}]}]

    def test_rounded_and_scaled_numbers_are_accepted(self):
        for text in [
            "Revenue was AED 1,649,631.", "about 1.65M", "1.6 million", "17.1% of sales",
            "17% of sales", "a fall of 314.5", "In 2025 the top 3 grew", "on 15 December 2025",
            "**1,649,631**", "from 2025-11-01",
        ]:  # fmt: skip
            self.assertEqual(find_unsupported_numbers(text, self.EVIDENCE), [], text)

    def test_invented_numbers_are_found(self):
        for text, number in [
            ("Revenue was AED 1,700,000.", "1,700,000"), ("a share of 19%", "19%"),
            ("1.8M in sales", "1.8M"), ("grew by 7.5%", "7.5%"), ("lost -99 orders", "-99"),
        ]:  # fmt: skip
            self.assertEqual(find_unsupported_numbers(text, self.EVIDENCE), [number], text)


def reply(stop_reason, *content):
    return {
        "id": "msg_1", "type": "message", "role": "assistant", "model": "claude-opus-5-6",
        "content": list(content), "stop_reason": stop_reason, "stop_sequence": None,
        "usage": {"input_tokens": 1000, "output_tokens": 100,
                  "cache_creation_input_tokens": 0, "cache_read_input_tokens": 500},
    }  # fmt: skip


def text(value):
    return {"type": "text", "text": value}


def call(name, **arguments):
    return {"type": "tool_use", "id": "toolu_1", "name": name, "input": arguments}


class ClaudeTests(unittest.TestCase):
    """The real SDK runs against a simulated server, so the requests are realistic."""

    def make_client(self, *replies, status=200):
        self.requests = []
        waiting = list(replies)

        def handle(request):
            self.requests.append(json.loads(request.content))
            self.headers = request.headers
            return httpx2.Response(status, json=waiting.pop(0) if waiting else {})

        http = anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(handle))
        return anthropic.Anthropic(api_key="test", http_client=http, max_retries=0)

    def test_claude_chooses_and_python_calculates(self):
        client = self.make_client(
            reply("tool_use", call("get_kpis", **NO_PERIOD)),
            reply("end_turn", text("Revenue was AED 400 in total.")),
        )
        answer = answer_question(make_dataset(), "Total revenue?", client)
        self.assertEqual((answer.source, answer.problem), ("Claude", ""))
        self.assertEqual(answer.unsupported_numbers, [])
        self.assertEqual(answer.results[0].values["revenue"], 400)
        returned = self.requests[1]["messages"][-1]["content"][0]
        self.assertEqual(json.loads(returned["content"])["values"]["revenue"], 400)
        # 2 x (1000 x $4 + 500 x $0.20 + 100 x $20) per million tokens.
        self.assertEqual(answer.usage.requests, 2)
        self.assertAlmostEqual(answer.usage.cost, 2 * (4000 + 100 + 2000) / 1e6)

    def test_requests_contain_no_rows_or_customers(self):
        ranking = {"dimension": "customer", "kpi": "revenue", "order": "highest", "limit": 5}
        client = self.make_client(
            reply("tool_use", call("rank_items", **NO_PERIOD, **ranking)),
            reply("end_turn", text("Customer 1 and Customer 2 spent AED 200 each.")),
        )
        answer_question(make_dataset(), "Best customers?", client)
        sent = json.dumps(self.requests)
        for private in ["Ann", "Bob"]:
            self.assertNotIn(private, sent)

    def test_toolbar_filters_are_sent_without_names_of_people(self):
        client = self.make_client(
            reply("tool_use", call("get_kpis", **NO_PERIOD)),
            reply("end_turn", text("Revenue was AED 100.")),
        )
        dataset = replace(
            make_dataset(), period=(date(2025, 11, 1), date(2025, 11, 30)),
            values={"Country": ("UAE",), "Client": ("Ann",)},
        )  # fmt: skip
        answer = answer_question(dataset, "Total revenue?", client)
        self.assertEqual(answer.results[0].values["revenue"], 100)
        asked = self.requests[0]["messages"][0]["content"]
        self.assertIn("2025-11-01 to 2025-11-30; Country: UAE; Client: 1 chosen", asked)
        self.assertNotIn("Ann", json.dumps(self.requests))
        # Without filters, the question is sent as it is.
        client = self.make_client(reply("end_turn", text("Hello.")))
        answer_question(make_dataset(), "Total revenue?", client)
        self.assertEqual(self.requests[0]["messages"][0]["content"], "Total revenue?")

    def test_invented_number_is_reported(self):
        client = self.make_client(reply("end_turn", text("Revenue was AED 987,654.")))
        answer = answer_question(make_dataset(), "Total revenue?", client)
        self.assertEqual(answer.unsupported_numbers, ["987,654"])

    def test_wrong_tool_request_is_returned_as_an_error(self):
        client = self.make_client(
            reply("tool_use", call("get_kpis", start="soon", end=None, filters=None)),
            reply("end_turn", text("That period is not available.")),
        )
        answer = answer_question(make_dataset(), "Revenue soon?", client)
        self.assertTrue(self.requests[1]["messages"][-1]["content"][0]["is_error"])
        self.assertEqual(answer.results, [])

    def test_every_failure_falls_back_to_the_offline_rules(self):
        cases = [
            (self.make_client(status=401), "not accepted"),
            (self.make_client(status=404), "was not found"),
            (self.make_client(status=429), "too many requests"),
            (self.make_client(status=500), "error (500)"),
            (self.make_client(reply("refusal")), "declined"),
            (self.make_client(reply("max_tokens", text("Reve"))), "cut off"),
            (self.make_client(reply("end_turn")), "empty answer"),
        ]
        for client, problem in cases:
            answer = answer_question(make_dataset(), "total revenue", client)
            self.assertIn(problem, answer.problem)
            self.assertEqual(answer.source, "Offline rules")
            self.assertIn("AED 400.00", answer.text)

    def test_a_question_cannot_run_forever(self):
        endless = [reply("tool_use", call("get_kpis", **NO_PERIOD))] * 20
        answer = answer_question(make_dataset(), "total revenue", self.make_client(*endless))
        self.assertIn("too many steps", answer.problem)
        self.assertEqual(len(self.requests), ai_claude.MAX_ROUNDS)

    def test_connection_error(self):
        def fail(request):
            raise httpx2.ConnectError("offline")

        http = anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(fail))
        client = anthropic.Anthropic(api_key="test", http_client=http, max_retries=0)
        answer = answer_question(make_dataset(), "total revenue", client)
        self.assertIn("could not be reached", answer.problem)

    def test_history_is_sent_as_text(self):
        client = self.make_client(reply("end_turn", text("Yes.")))
        answer_question(make_dataset(), "And now?", client, [("Hi", "Hello")])
        roles = [m["role"] for m in self.requests[0]["messages"]]
        self.assertEqual(roles, ["user", "assistant", "user"])

    def test_unknown_model_has_no_price(self):
        self.assertIsNone(ai_claude.Usage("future-model", 1, 100).cost)
        usage = SimpleNamespace(
            input_tokens=5, output_tokens=None, cache_creation_input_tokens=None,
            cache_read_input_tokens=None,
        )  # fmt: skip
        self.assertEqual(ai_claude.Usage("x").add(usage).input_tokens, 5)


class ConfigurationTests(unittest.TestCase):
    @mock.patch("src.ai_claude.load_dotenv")
    def test_key_detection(self, _):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertFalse(is_ai_configured())
            with self.assertRaises(ai_claude.ProviderError):
                ai_claude.create_client()
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": ""}, clear=True):
            self.assertFalse(is_ai_configured())
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "k", "CLAUDE_MODEL": "m"}, clear=True):
            self.assertTrue(is_ai_configured())
            self.assertEqual(ai_claude.get_model(), "m")

    def test_dataset_context_has_no_rows(self):
        profile = pd.DataFrame({"Column": ["Price"], "Missing": [0]})
        context = build_dataset_context(profile, pd.DataFrame())
        self.assertIn("Price", context)
        self.assertNotIn("Numeric summary", context)
        self.assertEqual(make_dataset().span, (date(2025, 11, 1), date(2025, 12, 15)))


if __name__ == "__main__":
    unittest.main()
