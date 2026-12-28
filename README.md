# AI Business Intelligence Copilot

Upload a business dataset, check its quality, clean it and explore it in an
interactive dashboard. A later phase will add business questions answered by
Claude AI.

**Status:** Milestones 1 (foundation) and 2 (data transformation) are built. AI and
MySQL are prepared but not connected yet.

## Features

- CSV upload (comma, semicolon, tab or pipe separated) and Excel upload
  (`.xlsx`, `.xlsm`) with sheet selection
- Dimensions, data types, missing values and duplicate rows
- Column type detection, including identifiers that should not be added up
- Conversion of dates, AED and USD amounts, numbers and percentages, with a
  preview, a list of every value that failed, undo and a CSV download
- Optional cleaning steps, a report of every change and a CSV download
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
streamlit run dashboard/app.py
```

Then open http://localhost:8501.

## Test

```powershell
python -m unittest discover tests
```

## Architecture

```
upload -> data_loader -> transformer -> data_cleaner -> analytics -> dashboard
                         (optional)     (optional)          |
                                                            +-> ai_analyst -> Claude (later)
```

| Path | Purpose |
|---|---|
| `src/data_loader.py` | Turns files (later, MySQL tables) into DataFrames |
| `src/transformer.py` | Detects column types and converts them on a copy |
| `src/data_cleaner.py` | Returns a cleaned copy and a report of changes |
| `src/analytics.py` | Quality checks, statistics and aggregations |
| `src/ai_analyst.py` | Integration point for Claude; makes no API calls yet |
| `dashboard/app.py` | Streamlit user interface only |
| `tests/` | Automated tests for the core modules and the dashboard |
| `data/raw`, `data/processed` | Local datasets; their contents are ignored by Git |

## Configuration and privacy

The current app needs no credentials. For later phases, copy `.env.example` to
`.env` and fill it in; `.env` is ignored by Git. Uploaded files are processed in
memory and are not written to disk.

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
3. KPI cards, date trends and filters (next)

`CLAUDE.md` contains the full specification and all planned milestones.
