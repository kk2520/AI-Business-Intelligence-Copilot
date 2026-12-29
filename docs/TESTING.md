# Testing guide

```powershell
conda activate bi-copilot
python tools/run_tests.py             # all tests, in parallel
python -m unittest discover tests     # the same tests, one after another
python -m unittest tests.test_report  # one file
```

The tests need no network, API key or MySQL server, and only use invented data.
GitHub Actions runs them with `pytest` for every push and pull request to `main`.
`run_tests.py` also fails when it ran fewer tests than it found.

| File | Covers |
|---|---|
| `test_data_loader`, `test_transformer`, `test_data_cleaner`, `test_quality` | Files, types, conversions, cleaning, quality report |
| `test_analytics`, `test_column_roles`, `test_kpis`, `test_business`, `test_customers` | Every KPI against hand-calculated values |
| `test_ai` | Offline answers, tools, number check, Claude SDK with a simulated server |
| `test_database` | Import planning, errors, SQLite in place of MySQL |
| `test_sql` | Blocked SQL, limits, templates against the KPI functions |
| `test_forecasting` | Forecasts, ranges, unusual values, statistics |
| `test_report` | Figures, PDF structure and text, Excel content, formula protection |
| `test_accounts` | Passwords, locking, roles, separation of users, production rules |
| `test_app`, `test_kpi_view`, `test_pages`, `test_analysis_pages` | The user interface with Streamlit's `AppTest` |

## Check by hand after changes to the interface

`AppTest` does not see layout. In a browser:

1. Try the sample data, a CSV file, an Excel file with two sheets and a damaged file.
2. Convert a column, clean, and go back to the original.
3. Open every tab and every page; change a filter and a comparison.
4. Repeat step 3 at the width of a phone (390) and a tablet (768): no text may be cut off
   in the toolbar or in a KPI card, and the page must not scroll sideways.
5. Use the Tab key only: the place where you are must always be visible.
6. Create a report and open both files.
7. With accounts on: sign in, save a dataset, sign out, sign in as somebody else.

## Not covered by automatic tests

- A live MySQL server. It was checked by hand on a temporary MySQL 8.0.46 server.
- The real Claude API, the container image and Azure. None of them has been tried.
- Linux: the tests have only run on Windows. `.github/workflows/tests.yml` runs them on
  Linux once the project is on GitHub.
