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
| `business`, `customers`, `insights` | Products, returns, margins, segments, rule-based findings |
| `forecasting`, `anomalies` | Forecasts tested on the past; unusual values |
| `ai_tools`, `ai_checks` | Calculations that the Copilot may use; check of the numbers in answers |
| `ai_offline`, `ai_claude`, `ai_analyst` | Answers by rules, by Claude, and the choice between them |
| `database`, `db_import` | MySQL connection, reading, importing |
| `sql_writer`, `sql_guard`, `sql_runner` | Write, check and run SQL |
| `report`, `report_pdf`, `pdf_writer`, `report_excel` | Content of a report and its files |
| `accounts` | Users, saved datasets, audit log |

Each page has a file in `dashboard/`. `selection.py` holds the filters and small helpers
that the pages share, `auth_view.py` the sign-in and Settings.

## Safety in layers

| Risk | Protection |
|---|---|
| Invented numbers | Approved calculations only; numbers in answers are checked |
| Harmful SQL | Read-only account, read-only session, one checked `SELECT`, row limit, timeout |
| Instructions hidden in a file | Dataset text is data; Claude can only choose calculations |
| Formulas hidden in names | Always written as text in Excel reports |
| Seeing data of others | The user's ID is part of every dataset query |
| An app on the internet without sign-in | `APP_ENV=production` always requires accounts |

## Shared memory

`st.cache_data` is shared by all sessions. Its key is the complete content of the file, so
only somebody who uploads the same file gets the cached result. Everything else lives in
the session and is cleared when a user signs out.
