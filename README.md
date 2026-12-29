# AI Business Intelligence Copilot

Turn a sales file into trustworthy KPIs, forecasts, answers and reports. Python and SQL
calculate every number; Claude only explains.

**Status:** all planned features are built and tested locally. Two parts have not been tried
for real: the Claude API (paid) and the deployment to Azure.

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
| AI Copilot | Questions in plain English; works offline with rules, or with Claude |
| SQL Copilot | Questions to SQL; read-only, checked and run by you |
| Accounts (optional) | Roles, saved datasets, audit log |

## Setup and start

```powershell
conda create -n bi-copilot python=3.12   # only if it does not exist yet
conda activate bi-copilot
pip install -r requirements.txt
python -m streamlit run dashboard/app.py --server.address localhost
```

Then open http://localhost:8501 and press **Try the sample data**. `python -m` makes sure
that Streamlit runs from the activated environment.

**After every update of the code** (merge, pull or change of branch), stop the app with
`Ctrl+C` and start it again. Reloading the browser is not enough: the running program can keep
old modules, which leads to errors such as `module 'src.business' has no attribute ...`.

Nothing else is needed. Optional settings go into `.env` (copy `.env.example`):

| Optional part | Guide |
|---|---|
| Claude API | [docs/AI_SETUP.md](docs/AI_SETUP.md) |
| MySQL | [docs/DATABASE_SETUP.md](docs/DATABASE_SETUP.md) |
| Accounts | [docs/ACCOUNTS.md](docs/ACCOUNTS.md) |
| Azure | [docs/AZURE_DEPLOYMENT.md](docs/AZURE_DEPLOYMENT.md) |

More: [user guide and demonstration](docs/USER_GUIDE.md),
[architecture](docs/ARCHITECTURE.md), [testing](docs/TESTING.md),
[build progress](docs/PROGRESS.md).

## Test

```powershell
python tools/run_tests.py
```

## Privacy

- Uploads stay in memory. Data is only stored when you press a button for it.
- Claude is off in every new session. When you switch it on, it receives your question,
  column names, names such as products, and calculated totals, but no rows and no customer IDs.
- Secrets come from environment variables or `.env`, which Git ignores.

## How the main KPIs are calculated

| KPI | Formula |
|---|---|
| Revenue | Sum of the revenue column, or of quantity × unit price. Returns reduce it |
| Orders | Distinct order IDs, without orders that have a negative total |
| Average order value | Revenue of rows with an order ID ÷ orders with an amount |
| Customers | Distinct customer IDs, ignoring blanks |
| Units sold | Sum of quantity |
| Gross margin | (Revenue − cost) ÷ revenue, over rows that have both |

Columns are found by name and type; check them under **Columns** in the toolbar. A KPI that cannot be
calculated is explained, never shown as 0. AED and USD are never added together.

## Known limitations

- Column names are recognised in English; other columns can be chosen by hand.
- Only AED and USD are recognised as currencies, without exchange rates.
- Dates and amounts in CSV files are text until you convert them.
- Conversions belong to the session. With accounts, the converted result can be saved.
- Forecasts only continue past patterns; seasons need two to three years of data.
- PDF reports show Western European letters only; the Excel report shows all.
- Mixed columns (`85123`, `85123A`) become text in MySQL and in saved datasets.
- No budget-versus-actual comparison and no profit after operating costs.
- One server process: sessions are lost when it restarts.

`CLAUDE.md` contains the full specification, decisions and detailed limitations.

## Ideas for later

Sign-in with Microsoft Entra ID, PostgreSQL, budgets, more currencies with exchange rates,
scheduled reports, column names in other languages, an evaluation set for Claude's answers.
