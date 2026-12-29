"""Start of the public demo, for Streamlit Community Cloud.

It runs the same app as dashboard/app.py, but always in the public demo mode: without
databases, accounts and Claude. See docs/PUBLIC_DEMO.md.

Try it locally:  python -m streamlit run demo/streamlit_app.py --server.address localhost
"""

import os
import runpy
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.app_mode import PUBLIC_DEMO  # noqa: E402

# Set in the code, so that a missing or wrong setting cannot publish the full app.
os.environ["APP_ENV"] = PUBLIC_DEMO
runpy.run_path(str(PROJECT_ROOT / "dashboard" / "app.py"))
