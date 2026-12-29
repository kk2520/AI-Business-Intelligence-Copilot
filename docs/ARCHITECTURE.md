# Architecture

**Python and SQL calculate; Claude explains.** The interface contains no formulas, and the
calculations know nothing about the interface or the AI, so each part is tested alone.

```
 CSV / Excel       MySQL table      saved dataset      sample
      |                |                 |               |
 data_loader       database          accounts       sample_data
      +----------------+--------+--------+---------------+
                                |  DataFrame (the original, never changed)
                 transformer -> data_cleaner -> quality
                                |
                  column_roles -> kpis.prepare_data
                                |
     +-----------+-----------+--+--------+-------------+
   kpis       business    customers  forecasting   anomalies, stats
     +-----------+-----------+--+--------+-------------+
                                |
         +----------------------+---------------------+
      insights               report              ai_tools
                         (PDF, Excel)     ai_offline | ai_claude
                                |                     |
                           dashboard/ (Streamlit pages)

 SQL Copilot:  sql_writer -> sql_guard -> sql_runner (dataset in SQLite, or MySQL)
```

| Module in `src/` | Responsibility |
|---|---|
| `data_loader`, `transformer`, `data_cleaner`, `quality` | Load, convert, clean, check |
| `analytics`, `stats` | General statistics for any table |
| `column_roles`, `kpis` | Meaning of columns; the only place with KPI formulas |
| `periods` | Starting period, steps of small charts, "how was this calculated" texts |
| `business`, `customers`, `insights` | Products, returns, margins, segments, rule-based findings |
| `forecasting`, `anomalies` | Forecasts tested on the past; unusual values |
| `ai_tools`, `ai_checks` | Calculations that the Copilot may use; check of the numbers in answers |
| `ai_offline`, `ai_claude`, `ai_analyst` | Answers by rules, by Claude, and the choice between them |
| `database`, `db_import` | MySQL connection, reading, importing |
| `app_mode` | Whether this is the public demo, and its limits |
| `sql_writer`, `sql_guard`, `sql_runner` | Write, check and run SQL |
| `report`, `report_pdf`, `pdf_writer`, `report_excel` | Content of a report and its files |
| `accounts` | Users, saved datasets, audit log |

## The interface

| File in `dashboard/` | Responsibility |
|---|---|
| `app.py`, `navigation.py` | Sign-in, menu, which page to show |
| `datasets.py` | The open dataset and everything the user changed |
| `toolbar.py`, `selection.py` | The one shared set of filters, and the rows it selects |
| `cards.py`, `charts.py`, `page_parts.py` | KPI card, clickable charts, header, path, export |
| `overview_view`, `sales_view`, `products_view`, `finance_view`, `customer_view`, `forecast_view`, `explore_view` | Analysis pages |
| `copilot_view`, `sql_view`, `data_view`, `database_view`, `report_view`, `auth_view` | The other pages |
| `chart_style.py`, `style.css`, `.streamlit/config.toml` | Colours and look |

A click on a chart only changes the filters of the toolbar. Cards, charts, tables and
exports all read the same selection, so they cannot disagree.

## Safety in layers

| Risk | Protection |
|---|---|
| Invented numbers | Approved calculations only; numbers in answers are checked |
| Harmful SQL | Read-only account, read-only session, one checked `SELECT`, row limit, timeout |
| Instructions hidden in a file | Dataset text is data; Claude can only choose calculations |
| Formulas hidden in names | Always written as text in Excel reports |
| Seeing data of others | The user's ID is part of every dataset query |
| An app on the internet without sign-in | `APP_ENV=production` always requires accounts |
| Strangers using a public demo | `APP_ENV=public-demo` blocks databases, accounts and Claude inside `src/`, and limits files; see [PUBLIC_DEMO.md](PUBLIC_DEMO.md) |

## Shared memory

`st.cache_data` is shared by all sessions. Its key is the complete content of the file, so
only somebody who uploads the same file gets the cached result. Everything else, also the
remembered results of the last selections, lives in
the session and is cleared when a user signs out.
