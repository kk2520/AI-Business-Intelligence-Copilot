"""The pages of the app, their order and how to move between them."""

import streamlit as st

from src.app_mode import is_public_demo

# Section -> page -> (icon, address)
SECTIONS: dict[str, dict[str, tuple[str, str]]] = {
    "Home": {"Overview": ("space_dashboard", "overview")},
    "Analyse": {
        "Sales": ("monitoring", "sales"),
        "Products": ("inventory_2", "products"),
        "Finance": ("account_balance", "finance"),
        "Customers": ("group", "customers"),
        "Forecasting": ("trending_up", "forecasting"),
        "Explore": ("query_stats", "explore"),
    },
    "Copilot": {
        "AI Copilot": ("auto_awesome", "ai-copilot"),
        "SQL Copilot": ("terminal", "sql-copilot"),
    },
    "Data": {
        "Upload": ("upload_file", "upload"),
        "Data Quality": ("fact_check", "data-quality"),
        "Cleaning": ("cleaning_services", "cleaning"),
        "Database": ("database", "database"),
    },
    "Reports": {"Executive Reports": ("summarize", "reports")},
    "App": {"Settings": ("settings", "settings")},
}
PAGE_NAMES = [name for pages in SECTIONS.values() for name in pages]
# Start pages that users saved before the pages were renamed.
OLD_NAMES = {
    "Data and dashboard": "Overview",
    "Business analytics": "Sales",
    "Customer analytics": "Customers",
    "Executive reports": "Executive Reports",
}


def get_sections() -> dict[str, dict[str, tuple[str, str]]]:
    """Return the pages of this mode. The public demo has no Database page at all."""
    if not is_public_demo():
        return SECTIONS
    return {
        section: {name: page for name, page in pages.items() if name != "Database"}
        for section, pages in SECTIONS.items()
    }


def go_to(page: str) -> None:
    """Open another page. app.py reads the wish at the start of the next run."""
    st.session_state["go_to"] = page
    st.rerun(scope="app")


def get_current_name(saved: str | None) -> str | None:
    """Translate a saved page name; None when there is no such page any more."""
    name = OLD_NAMES.get(saved, saved)
    return name if name in PAGE_NAMES else None
