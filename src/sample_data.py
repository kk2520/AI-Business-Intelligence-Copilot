"""An invented retail dataset for demonstrations. No real people or companies.

It is generated with a fixed seed, so every user sees exactly the same numbers. It
has growth, seasonality, returns, missing customers and one unusually strong week,
so that every page of the app has something to show.
"""

import numpy as np
import pandas as pd

SAMPLE_NAME = "Sample data (invented shop)"
_SEED = 7
_FIRST_DAY = pd.Timestamp("2024-01-01")
_DAYS = 731  # Two full years: 2024 and 2025.

# product, category, price, cost, popularity
_PRODUCTS = [
    ("Desk Lamp", "Home", 85.0, 41.0, 9), ("Wall Clock", "Home", 60.0, 27.0, 7),
    ("Cushion", "Home", 35.0, 12.0, 10), ("Storage Box", "Home", 25.0, 11.0, 8),
    ("Notebook", "Stationery", 12.0, 4.0, 14), ("Pen Set", "Stationery", 28.0, 9.0, 11),
    ("Planner", "Stationery", 45.0, 16.0, 6), ("Desk Organiser", "Stationery", 55.0, 24.0, 5),
    ("Coffee Mug", "Kitchen", 22.0, 7.0, 13), ("Water Bottle", "Kitchen", 48.0, 19.0, 9),
    ("Lunch Box", "Kitchen", 52.0, 23.0, 6), ("Chef Knife", "Kitchen", 140.0, 78.0, 3),
    ("Backpack", "Travel", 210.0, 118.0, 4), ("Travel Pillow", "Travel", 65.0, 26.0, 5),
    ("Luggage Tag", "Travel", 15.0, 3.0, 7), ("Gift Card Holder", "Travel", 9.0, 8.5, 2),
]  # fmt: skip
_COUNTRIES = ["UAE", "Saudi Arabia", "Oman", "Qatar", "Bahrain", "Kuwait"]
_COUNTRY_WEIGHTS = [0.52, 0.2, 0.09, 0.08, 0.05, 0.06]


def make_sample_data() -> pd.DataFrame:
    """Return the sample sales, one row per order line."""
    rng = np.random.default_rng(_SEED)
    day_number = np.arange(_DAYS)
    dates = _FIRST_DAY + pd.to_timedelta(day_number, unit="D")
    growth = 1 + 0.35 * day_number / _DAYS
    season = 1 + 0.45 * np.isin(dates.month, [11, 12]) - 0.15 * np.isin(dates.month, [7, 8])
    weekend = np.where(dates.day_of_week >= 5, 1.3, 1.0)
    # A promotion that the anomaly detection should find.
    promotion = np.where((dates >= "2025-05-12") & (dates <= "2025-05-14"), 3.5, 1.0)
    orders_per_day = rng.poisson(6 * growth * season * weekend * promotion)

    order_day = np.repeat(day_number, orders_per_day)
    orders = len(order_day)
    # Some customers buy far more often than others.
    customer_weight = rng.pareto(1.6, 900) + 0.2
    joined = rng.integers(0, 600, 900)
    customers = np.empty(orders, dtype=int)
    for day in np.unique(order_day):
        is_day = order_day == day
        weights = customer_weight * (joined <= max(day, 30))
        customers[is_day] = rng.choice(900, is_day.sum(), p=weights / weights.sum())
    customer_country = rng.choice(_COUNTRIES, 900, p=_COUNTRY_WEIGHTS)

    lines = rng.integers(1, 4, orders)
    order_index = np.repeat(np.arange(orders), lines)
    popularity = np.array([p[4] for p in _PRODUCTS], dtype=float)
    product = rng.choice(len(_PRODUCTS), len(order_index), p=popularity / popularity.sum())
    quantity = rng.integers(1, 6, len(order_index))
    minutes = rng.integers(9 * 60, 21 * 60, orders)
    time = dates[order_day] + pd.to_timedelta(minutes, unit="m")

    data = pd.DataFrame(
        {
            "Order ID": [f"S{10001 + i}" for i in order_index],
            "Order Date": time[order_index],
            "Customer ID": [f"C{1001 + c}" for c in customers[order_index]],
            "Country": customer_country[customers[order_index]],
            "Category": [_PRODUCTS[p][1] for p in product],
            "Product": [_PRODUCTS[p][0] for p in product],
            "Quantity": quantity,
            "Unit Price_AED": [_PRODUCTS[p][2] for p in product],
            "Unit Cost_AED": [_PRODUCTS[p][3] for p in product],
        }
    )
    # 4% of the orders have no customer, as in most real shops.
    anonymous = rng.random(orders) < 0.04
    data.loc[anonymous[order_index], "Customer ID"] = None
    return _add_returns(data, rng)


def _add_returns(data: pd.DataFrame, rng: np.random.Generator) -> pd.DataFrame:
    """Return 3% of the lines a few days later, as separate orders."""
    returned = data[rng.random(len(data)) < 0.03].copy()
    returned["Order ID"] = "R" + returned["Order ID"].str[1:]
    returned["Quantity"] = -returned["Quantity"]
    delay = pd.to_timedelta(rng.integers(2, 15, len(returned)), unit="D")
    returned["Order Date"] = returned["Order Date"] + delay
    returned = returned[returned["Order Date"] < _FIRST_DAY + pd.Timedelta(days=_DAYS)]
    both = pd.concat([data, returned])
    return both.sort_values("Order Date", kind="stable", ignore_index=True)
