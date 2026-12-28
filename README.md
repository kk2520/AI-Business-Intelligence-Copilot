# AI Business Intelligence Copilot

Upload a business dataset, check its quality, clean it and explore it in an
interactive dashboard. A later phase will add business questions answered by
Claude AI.

**Status:** Phase 1 (foundation). AI and MySQL are prepared but not connected yet.

## Features

- CSV upload (comma, semicolon, tab or pipe separated) and Excel upload
  (`.xlsx`, `.xlsm`) with sheet selection
- Dimensions, data types, missing values and duplicate rows
- Optional cleaning steps, a report of every change and a CSV download
- Descriptive statistics and interactive Plotly charts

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
upload -> data_loader -> data_cleaner -> analytics -> dashboard
                                             |
                                             +-> ai_analyst -> Claude (later)
```

| Path | Purpose |
|---|---|
| `src/data_loader.py` | Turns files (later, MySQL tables) into DataFrames |
| `src/data_cleaner.py` | Returns a cleaned copy and a report of changes |
| `src/analytics.py` | Quality checks, statistics and aggregations |
| `src/ai_analyst.py` | Integration point for Claude; makes no API calls yet |
| `dashboard/app.py` | Streamlit user interface only |
| `tests/` | Automated tests for the core modules |
| `data/raw`, `data/processed` | Local datasets; their contents are ignored by Git |

## Configuration and privacy

The current app needs no credentials. For later phases, copy `.env.example` to
`.env` and fill it in; `.env` is ignored by Git. Uploaded files are processed in
memory and are not written to disk.

## Known limitations

- Dates in CSV files are read as text.
- Pandas guesses CSV types: codes such as `00123` become `123`, and the text
  `NA` is read as a missing value.
- Amounts containing symbols, such as `$1,200`, are read as text.

## Roadmap

1. **Foundation** (done)
2. Column type conversion, date trends, filters and KPI cards
3. Claude AI questions based on calculated results
4. MySQL connection
5. Deployment
