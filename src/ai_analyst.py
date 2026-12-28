"""Claude AI integration point (prepared; no API calls are made yet).

This module is deliberately separate from the analytics engine: Python
calculates the numbers and, in a later phase, Claude explains them. It receives
finished summaries and never the raw dataset, so customer rows stay local.
"""

import os

import pandas as pd
from dotenv import load_dotenv


def is_ai_configured() -> bool:
    """Return True when an Anthropic API key is available."""
    load_dotenv()
    return bool(os.getenv("ANTHROPIC_API_KEY"))


def build_dataset_context(
    column_profile: pd.DataFrame, numeric_summary: pd.DataFrame
) -> str:
    """Format analytics results as text for a future Claude prompt.

    Column names and aggregates (including minimum and maximum) are included;
    individual rows are not.
    """
    sections = ["## Columns", column_profile.to_csv(index=False)]
    if not numeric_summary.empty:
        sections += ["## Numeric summary", numeric_summary.to_csv(index=False)]
    return "\n".join(sections)
