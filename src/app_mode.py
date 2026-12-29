"""The public demo: what strangers on the internet may not do.

The mode is on when APP_ENV is "public-demo". demo/streamlit_app.py sets it, so it cannot be
forgotten on a server. The functions that open connections ask here themselves; hiding a page
alone would not protect anything.
"""

import os

from dotenv import load_dotenv

PUBLIC_DEMO = "public-demo"
DATABASE_BLOCKED = "Database connections are switched off in this public demo."

# One visitor must not be able to use up the memory of the shared server.
MAX_DEMO_FILE_MB = 10  # Also in demo/.streamlit/config.toml
MAX_DEMO_UNPACKED_MB = 60  # An .xlsx file is a ZIP file and can grow a lot.
MAX_DEMO_ROWS = 300_000
MAX_DEMO_COLUMNS = 200
MAX_DEMO_CELLS = 5_000_000
DEMO_SQL_SECONDS = 5


def is_public_demo() -> bool:
    """Return True when anonymous visitors use the app."""
    load_dotenv()
    return os.getenv("APP_ENV", "").strip().lower().replace("_", "-") == PUBLIC_DEMO
