# AI Business Intelligence Copilot

Upload a business dataset, check its quality, clean it and explore it in an
interactive dashboard. A later phase will add business questions answered by
Claude AI.

**Status:** Milestones 1 (foundation), 2 (data transformation) and 3 (KPIs and
interactive dashboard) are built. AI and MySQL are prepared but not connected yet.

## Features

- CSV upload (comma, semicolon, tab or pipe separated) and Excel upload
  (`.xlsx`, `.xlsm`) with sheet selection
- Dimensions, data types, missing values and duplicate rows
- Column type detection, including identifiers that should not be added up
- Conversion of dates, AED and USD amounts, numbers and percentages, with a
  preview, a list of every value that failed, undo and a CSV download
- Optional cleaning steps, a report of every change and a CSV download
- A dashboard with revenue, orders, average order value, customers and units sold, or
  any other numeric column for non-sales data
- Filters for dates, categories, countries, products and other columns, with daily,
  monthly and yearly trends and a comparison with an earlier period
- Descriptive statistics and interactive Plotly charts, with percentages shown as
  percentages
- A warning when a column looks numeric but is left out because it is text

## Setup

```powershell
conda create -n bi-copilot python=3.12   # only if it does not exist yet
conda activate bi-copilot
pip install -r requirements.txt
```

## Run

From the project root:

```powershell
conda activate bi-copilot
python -m streamlit run dashboard/app.py --server.address localhost
```

Activate the environment in every new terminal. `python -m` makes sure that Streamlit
runs from it and not from another Python installation with older packages.

Then open http://localhost:8501.

## Test

```powershell
python -m unittest discover tests
```

## Architecture

```
upload -> data_loader -> transformer -> data_cleaner -> analytics -> Analytics tab
                         (optional)     (optional)          |
                                             |              +-> ai_analyst -> Claude (later)
                                             +-> column_roles -> kpis -> Dashboard tab
```

| Path | Purpose |
|---|---|
| `src/data_loader.py` | Turns files (later, MySQL tables) into DataFrames |
| `src/transformer.py` | Detects column types and converts them on a copy |
| `src/data_cleaner.py` | Returns a cleaned copy and a report of changes |
| `src/analytics.py` | Quality checks, statistics and aggregations |
| `src/column_roles.py` | Finds the date, revenue, order and other columns |
| `src/kpis.py` | KPI formulas, filters, trends and period comparison |
| `src/ai_analyst.py` | Integration point for Claude; makes no API calls yet |
| `dashboard/` | Streamlit user interface only; `kpi_view.py` is the Dashboard tab |
| `tests/` | Automated tests for the core modules and the dashboard |
| `data/raw`, `data/processed` | Local datasets; their contents are ignored by Git |

## Configuration and privacy

The current app needs no credentials. For later phases, copy `.env.example` to
`.env` and fill it in; `.env` is ignored by Git. Uploaded files are processed in
memory and are not written to disk.

## How the KPIs are calculated

| KPI | Formula |
|---|---|
| Revenue | Sum of the revenue column, or of quantity × unit price. Returns reduce it |
| Orders | Distinct order IDs, without orders that have a negative total |
| Average order value | Revenue of rows with an order ID ÷ orders with an amount |
| Customers | Distinct customer IDs, ignoring blanks |
| Units sold | Sum of quantity |

- Columns are found by name and type. Check them under **Columns used** in the
  Dashboard tab and correct any that are wrong.
- Whether an order is a return is decided on the complete order, before any filter.
- If amounts are in AED and USD, you choose one. This only changes revenue and average
  order value; the currencies are never added together or converted.
- A KPI that cannot be calculated is explained, never shown as 0.

## Known limitations

- Dates and amounts in CSV files are text until you convert them.
- Only AED and USD are supported, without exchange rates. A plain `$` is read as
  USD.
- Amounts such as `1.5M` or `1,23,456` and times with a time zone are reported as
  not converted.
- Excel codes that only *look* zero-padded through cell formatting are stored as
  plain numbers, so their zeros cannot be recovered. Currency shown only by cell
  formatting is not visible to the app either.
- The text `NA` is read as a missing value.
- Conversions last for the current session only.
- Column names are recognised in English; choose other columns by hand.
- An earlier period is only compared when the data covers all of it.

## How conversions stay safe

- The uploaded data is never changed; everything is rebuilt from it.
- Ambiguous values are never guessed. If `03/04/2026` could be April or March, you
  choose.
- Each currency gets its own column, such as `Price_AED`, so they cannot be added
  together by accident.
- If any value fails, the untouched column is kept as `<column>_original`.

## Roadmap

1. **Foundation** (done)
2. **Data transformation** (done)
3. **KPIs and interactive dashboard** (done)
4. Sales, finance and customer analytics (next)

`CLAUDE.md` contains the full specification and all planned milestones.
