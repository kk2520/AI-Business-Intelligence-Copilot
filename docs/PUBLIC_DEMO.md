# Public demo

The same app, made safe for anonymous visitors on the internet. It starts with the invented
sample data.

**Live since 29 December 2026:** <https://ai-business-intelligence-copilot-hthshud4yksr3its436njx.streamlit.app/>

Checked there in Chrome, with invented files: all 14 pages open without errors, there is no
Database page, files that are too large are refused, and a second visitor does not see the file of
the first. Not checked: many visitors at the same time.

## Three modes

| | Local (default) | Public demo | Production |
|---|---|---|---|
| Setting | `APP_ENV` empty | `APP_ENV=public-demo` | `APP_ENV=production` |
| Start file | `dashboard/app.py` | `demo/streamlit_app.py`, which sets the mode | `dashboard/app.py` |
| Database page and MySQL | Yes | **Blocked** | Administrators only |
| SQL Copilot | Dataset and MySQL | Dataset only, 5 seconds | Dataset and MySQL |
| Claude | With a key, when switched on | **Blocked** | With a key, when switched on |
| Accounts and saved datasets | Optional | **Blocked** | Always on |
| Files | 200 MB | 10 MB, 300,000 rows, 200 columns, 5 million cells | 200 MB |

The limits are in `src/app_mode.py`. The functions that connect, read settings or open files check
the mode themselves, so changing the interface cannot switch the protection off.

## Packages

`demo/requirements.txt` lists the exact versions for Python 3.12. Streamlit Community Cloud
prefers it to the file in the main folder, because it is next to the start file. PyMySQL and
`anthropic` are missing on purpose.

Test results with these versions, on Windows, on 29 December 2026:

| Installed packages | Result |
|---|---|
| These versions plus PyMySQL and `anthropic` | All 394 tests pass |
| Only `demo/requirements.txt` | 340 pass, 2 fail as expected; `test_ai.py` and `test_database.py` are left out |

The two failures are `MySqlEngineTests.test_builds_engine_without_exposing_password` and
`LocalBackendTests.test_everything_stays_available`. They open a MySQL connection in *local* mode,
which needs the missing driver. The two files are left out because they import the missing packages.
GitHub always runs all tests, with the packages of the main `requirements.txt`.

## Review of what a stranger can reach

| Entrance | Risk | Protection |
|---|---|---|
| Database | Connections to other systems from the server | No engine can be created; no page; `MYSQL_*` is not read |
| Upload | A tiny file that becomes a huge table and stops the server | Size, unpacked size, rows, columns and cells are checked before the table is built |
| Upload | Harmful content | Files are only read as data; macros never run; names are escaped before Markdown |
| SQL | Writing, files, extensions, endless queries | List of allowed words and functions, one table, SQLite authorizer, 10,000 rows, 5 seconds, limit on the size of a result |
| Claude | Costs for the owner | Never used, even if a key is set by mistake |
| Secrets | Leaking | The demo needs none; do not add any |
| Other visitors | Seeing their data | Everything lives in the session; shared caches need the identical file |
| Error messages | Showing paths or code | Details go to the log |

Remaining risks:

- Anybody can use the memory and processor of the shared server. Many large files at the same time
  can slow the demo down or restart it. It holds nothing that could be lost.
- A cached file can stay in the memory of the server for up to an hour.
- Streamlit Community Cloud runs in the United States, sets its own options (it switches off XSRF
  protection and switches on its usage statistics) and its operators control the server. The app
  therefore asks visitors not to upload confidential or personal data.

## Deploy on Streamlit Community Cloud

1. Sign in at <https://share.streamlit.io> with GitHub. Access to public repositories is enough.
2. Choose **Create app** and the repository, branch `main`, and the main file
   **`demo/streamlit_app.py`**. Do not choose `dashboard/app.py`: that is the full app without
   sign-in.
3. Under **Advanced settings**, choose Python 3.12 and leave the secrets empty.
4. After the start, check that the sidebar says "Public demo" and that there is no Database page.

Every push to `main` updates the demo.

## Try it on your computer

```powershell
conda activate bi-copilot
python -m streamlit run demo/streamlit_app.py --server.address localhost
```
