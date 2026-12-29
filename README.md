# AI Business Intelligence Copilot

[![Tests](https://github.com/kk2520/AI-Business-Intelligence-Copilot/actions/workflows/tests.yml/badge.svg)](https://github.com/kk2520/AI-Business-Intelligence-Copilot/actions/workflows/tests.yml)
![Python 3.12](https://img.shields.io/badge/python-3.12-1d6fd8)
[![License: MIT](https://img.shields.io/badge/license-MIT-1d6fd8)](LICENSE)
[![Live demo](https://img.shields.io/badge/live_demo-Streamlit-2bb3a3)](https://ai-business-intelligence-copilot-hthshud4yksr3its436njx.streamlit.app/)

Upload a sales file and get KPIs, dashboards, forecasts, reports and answers in plain English.
**Python and SQL calculate every number; AI only explains.**

### [▶ Open the live demo](https://ai-business-intelligence-copilot-hthshud4yksr3its436njx.streamlit.app/)

No sign-up needed. It opens with invented sample data.

> **This is a public demo. Please do not upload confidential or personal data.** It has no
> sign-in and runs on a Streamlit server in the United States. After 12 hours without visitors it
> sleeps; press the button on the page to wake it.

![Overview page with KPI cards, revenue trend and revenue by product](docs/images/overview.png)

## The problem and the idea

Small businesses keep their sales in spreadsheets. Turning them into a reliable answer takes an
analyst, and asking a chatbot risks invented numbers.

This project shows another way: the app cleans the data, calculates with tested formulas, and
shows the formula, period and columns behind every figure. It is meant for people who need answers
from their sales data without writing code, such as shop owners, sales managers and finance teams.

It is a portfolio project, not a product in commercial use. What it demonstrates:

- **Trustworthy AI design:** in the AI Copilot, optional Claude may only choose approved
  calculations, and the app warns about numbers in its answer that are not in the results. In SQL
  Copilot it may draft a query, which is checked and only runs when you press **Run**.
- **Useful without AI:** fixed rules answer common questions offline. The public demo works this
  way and uses no AI model.
- **Tested business logic:** 394 automated tests for the full app, run by GitHub Actions on every
  push to `main`.
- **Security for strangers:** the public demo blocks databases, accounts and paid AI in the
  backend, and limits files and queries.
- **Clear structure:** interface, calculations and AI are separate and can be tested alone.

## Try it in two minutes

1. Open the [live demo](https://ai-business-intelligence-copilot-hthshud4yksr3its436njx.streamlit.app/) and look at the **Overview**.
2. Click a bar under **Revenue by Product**: the whole page filters to that product.
3. Open **AI Copilot** and ask "Which products generated the most revenue?"
4. Open **SQL Copilot**, choose an example, read the SQL and press **Run**.
5. Open **Executive Reports** and download a PDF or Excel report.

## Features

| Area | What it does |
|---|---|
| Data | CSV and Excel with several sheets, MySQL tables, type conversion with preview, cleaning with a change report, quality report |
| Overview | Key figures with trend and change, top products, findings, short forecast |
| Sales, products, finance | Click through markets, products and months down to the order lines; ABC analysis, returns, margins, reasons for a change in revenue |
| Explore | Any numeric column by any step and group; statistics and distributions |
| Customers | RFM segments, retention, repeat purchases, customers at risk |
| Forecasting | Forecasts with a range, tested against a simple baseline; unusual values; correlations |
| Reports | PDF and Excel; every figure states its calculation, estimates are marked |
| AI Copilot | Questions in plain English, answered by fixed offline rules, or by Claude if you add an API key and switch it on |
| SQL Copilot | Questions to SQL with fixed templates, or optionally Claude; read-only, checked and run by you |
| Accounts (optional) | Roles, saved datasets, audit log |

**What works where**

| | Public demo | On your computer |
|---|---|---|
| Dashboards, customers, forecasts, reports | Yes | Yes |
| AI Copilot | Fixed offline rules, no AI model | Offline rules, or Claude with your own API key |
| SQL Copilot | Fixed templates, open dataset | Templates or Claude, open dataset or MySQL |
| MySQL, accounts, saved datasets | Blocked for safety | Optional |
| Files | Up to 10 MB and 300,000 rows | Up to 200 MB |

**Not tried yet:** requests to the real Claude API (the code is complete, but tests use a
stand-in) and the prepared
deployment to Azure.

## Screenshots

All pictures show the running app with the invented sample data.

| | |
|---|---|
| **Sales and revenue by country** ![Sales page](docs/images/sales-by-country.png) | **One click filters the whole page** ![Sales page filtered to one country, compared with last year](docs/images/filtered-by-country.png) |
| **Products and concentration** ![Products page](docs/images/products.png) | **Customer summary and segments** ![Customers page](docs/images/customers.png) |

**AI Copilot** (offline rules): the answer, its calculation and how the question was read.

![AI Copilot answering which products generated the most revenue](docs/images/ai-copilot.png)

## Architecture

![Sources, preparation, calculation, explanation and interface as five layers](docs/images/architecture.png)

The calculations know nothing about the interface or the AI, so each part is tested alone.
Details: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

How a question becomes an answer:

1. **Load and prepare:** a file or table is checked, converted and cleaned on a copy. Every change
   is reported.
2. **Calculate:** one set of Python functions calculates each KPI for cards, charts, reports and
   the Copilot, so they cannot disagree.
3. **Explain:** offline rules, or Claude if you switch it on, choose a calculation and put its
   result into words.
4. **Show:** the page displays the figure with its formula, period and columns.

### Project structure

```
dashboard/   Pages of the Streamlit app
src/         Calculations, data loading, AI and SQL safety; no interface code
demo/        Start file, settings and exact package versions of the public demo
tests/       394 automated tests of the full app and the demo mode
docs/        Guides and screenshots
deploy/      Template for Azure Container Apps
```

## Technology

| Purpose | Tools |
|---|---|
| Language and data | Python 3.12, Pandas, NumPy, openpyxl, PyArrow |
| Interface and charts | Streamlit, Plotly |
| Databases | SQLite, MySQL, SQLAlchemy |
| Copilots | Fixed offline rules; optionally Claude through the Anthropic SDK |
| Quality | unittest, pytest, GitHub Actions |
| Hosting | Streamlit Community Cloud (demo); Docker and Azure files are prepared |

## Installation

You need Python 3.12, here with Conda:

```powershell
git clone https://github.com/kk2520/AI-Business-Intelligence-Copilot.git
cd AI-Business-Intelligence-Copilot
conda create -n bi-copilot python=3.12
conda activate bi-copilot
pip install -r requirements.txt
```

## Run it on your computer

```powershell
conda activate bi-copilot
python -m streamlit run dashboard/app.py --server.address localhost
```

Then open http://localhost:8501. No key, account or database is needed. `python -m` makes sure
that Streamlit runs from the activated environment.

**After every update of the code** (merge, pull or change of branch), stop the app with
`Ctrl+C` and start it again. Reloading the browser is not enough: the running program can keep
old modules, which leads to errors such as `module 'src.business' has no attribute ...`.

## Data

**Sample data:** press **Try the sample data** on the first page. It is an invented shop with
12,381 order lines from 2024 and 2025, generated by [src/sample_data.py](src/sample_data.py) with
a fixed seed. It contains no real people or companies.

**Your own file:** one row per order line works best. Useful columns are a date, an order ID, a
customer ID, a product, a country, and an amount or quantity and unit price. Columns are found by
name and type; check them under **Columns** in the toolbar. This repository contains no dataset.

## Optional settings

Copy `.env.example` to `.env` and fill in what you need. Git ignores `.env`.

| Part | What it needs | Guide |
|---|---|---|
| Claude API | `ANTHROPIC_API_KEY`; usage is billed by Anthropic. Claude stays off until you switch it on in the app | [AI_SETUP](docs/AI_SETUP.md) |
| MySQL | An account that can only read, plus another one for imports | [DATABASE_SETUP](docs/DATABASE_SETUP.md) |
| Accounts | `APP_ENV` or `APP_AUTH_ENABLED` | [ACCOUNTS](docs/ACCOUNTS.md) |

SQL Copilot accepts a single read-only `SELECT`, limits rows and time, and never runs a query
before you press **Run**. Without MySQL it queries the open dataset in SQLite.

## Tests

```powershell
python tools/run_tests.py             # all tests in parallel, nothing to install
pip install pytest                    # optional
pytest
```

394 tests cover the KPI formulas against hand-calculated values, the interface, the SQL safety
check and the AI rules. They need no network, key or database. GitHub Actions runs them for
every push and pull request to `main`. See [docs/TESTING.md](docs/TESTING.md).

There are two results, because the public demo installs fewer packages:

| Environment | Result |
|---|---|
| **Full app**, with all packages; also what GitHub Actions runs | All 394 tests pass |
| **Public demo**, with only `demo/requirements.txt` | 340 pass and 2 fail as expected |

The demo leaves out the MySQL driver and the Anthropic SDK on purpose. The 2 failing tests open a
MySQL connection in local mode, and `test_ai.py` and `test_database.py` are not run there, because
they need the missing packages. Details: [docs/PUBLIC_DEMO.md](docs/PUBLIC_DEMO.md).

## Deployment

**Public demo:** the [live demo](https://ai-business-intelligence-copilot-hthshud4yksr3its436njx.streamlit.app/)
runs on Streamlit Community Cloud. `demo/streamlit_app.py` starts a safe version for anonymous
visitors, without databases, accounts and Claude, and with strict limits for files. See [docs/PUBLIC_DEMO.md](docs/PUBLIC_DEMO.md).

**Private server:** A `Dockerfile`, a template for Azure Container Apps and a
[step-by-step guide](docs/AZURE_DEPLOYMENT.md) are included. The image has not been built yet, so
treat the first deployment as a test. With `APP_ENV=production` the app always asks for a sign-in.

## Privacy

- **Public demo:** do not upload confidential or personal data. Files stay in the memory of the
  server for a while and are not written to disk by the app, but the server belongs to Streamlit.
- Uploads stay in memory. Data is only stored when you press a button for it.
- Claude is off in every new session. When you switch it on, it receives your question, the active
  filters, column names, names such as products, and calculated totals, but no rows and no
  customer IDs.
- Secrets come from environment variables or `.env`.

## How the main KPIs are calculated

| KPI | Formula |
|---|---|
| Revenue | Sum of the revenue column, or of quantity × unit price. Returns reduce it |
| Orders | Distinct order IDs, without orders that have a negative total |
| Average order value | Revenue of rows with an order ID ÷ orders with an amount |
| Customers | Distinct customer IDs, ignoring blanks |
| Units sold | Sum of quantity |
| Gross margin | (Revenue − cost) ÷ revenue, over rows that have both |

A KPI that cannot be calculated is explained, never shown as 0. AED and USD are never added
together.

## Known limitations

- Column names are recognised in English; other columns can be chosen by hand.
- Only AED and USD are recognised as currencies, without exchange rates.
- Dates and amounts in CSV files are text until you convert them.
- Conversions belong to the session. With accounts, the converted result can be saved.
- The offline Copilot understands typical questions about the listed KPIs only.
- Forecasts only continue past patterns; seasons need two to three years of data.
- PDF reports show Western European letters only; the Excel report shows all.
- No budget-versus-actual comparison and no profit after operating costs.
- One server process: sessions are lost when it restarts.

[CLAUDE.md](CLAUDE.md) contains the full specification, decisions and detailed limitations.

## Roadmap

1. Check the Claude connection with the real API and build a set of test questions
2. A first test deployment to Azure
3. Budgets, exchange rates and more currencies
4. Scheduled reports, column names in other languages, sign-in with Microsoft Entra ID

More: [user guide](docs/USER_GUIDE.md), [build progress](docs/PROGRESS.md).

## License

[MIT](LICENSE)
