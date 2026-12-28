"""Single source of truth for numeric, currency, percent, and ratio display formatting.

Both :mod:`exodus.render` and :mod:`exodus.narrative` share these formatters so that
rendered KPI cards, tables, charts, and LLM numeric fidelity checks agree exactly.
"""

from __future__ import annotations

import math
from typing import Literal

UnitKind = Literal["currency", "ratio", "percent", "integer"]

CURRENCY_SYMBOLS: dict[str, str] = {
    "USD": "$",
    "CAD": "CA$",
    "AUD": "A$",
    "EUR": "EUR ",
    "GBP": "GBP ",
    "MYR": "RM ",
    "SGD": "S$",
}


def currency_symbol(currency: str) -> str:
    """Return an ASCII-safe currency symbol/prefix for ISO-4217 code."""
    return CURRENCY_SYMBOLS.get(currency.upper(), f"{currency.upper()} ")


def format_currency(
    value: float | None,
    *,
    currency: str = "USD",
    decimals: int = 0,
    signed: bool = False,
) -> str:
    """Format a currency amount (e.g. ``$245,728`` or ``$33.36``)."""
    if value is None or math.isnan(value) or math.isinf(value):
        return "--"
    sym = currency_symbol(currency)
    sign = ""
    if value < 0:
        sign = "-"
    elif signed and value > 0:
        sign = "+"
    return f"{sign}{sym}{abs(value):,.{decimals}f}"


def format_compact_currency(value: float | None, *, currency: str = "USD") -> str:
    """Format currency compactly for chart axes (e.g. ``$250k``, ``$1.2M``)."""
    if value is None or math.isnan(value) or math.isinf(value):
        return "--"
    sym = currency_symbol(currency)
    sign = "-" if value < 0 else ""
    mag = abs(value)
    if mag >= 1_000_000:
        return f"{sign}{sym}{mag / 1_000_000:.1f}M"
    if mag >= 1_000:
        return f"{sign}{sym}{mag / 1_000:.0f}k"
    return f"{sign}{sym}{mag:.0f}"


def format_percent(
    value: float | None,
    *,
    decimals: int = 1,
    signed: bool = False,
) -> str:
    """Format a decimal ratio as percentage (e.g. ``0.096`` -> ``9.6%``, ``+52.4%``)."""
    if value is None or math.isnan(value) or math.isinf(value):
        return "--"
    pct = value * 100.0
    sign = "+" if signed and pct > 0 else ""
    return f"{sign}{pct:.{decimals}f}%"


def format_ratio(
    value: float | None,
    *,
    decimals: int = 2,
    suffix: str = "x",
) -> str:
    """Format a multiplier ratio (e.g. ``2.66x``)."""
    if value is None or math.isnan(value) or math.isinf(value):
        return "--"
    return f"{value:.{decimals}f}{suffix}"


def format_integer(value: float | int | None, *, signed: bool = False) -> str:
    """Format an integer count with thousands commas (e.g. ``4,112``)."""
    if value is None or (isinstance(value, float) and (math.isnan(value) or math.isinf(value))):
        return "--"
    rounded = int(round(value))
    sign = "+" if signed and rounded > 0 else ""
    return f"{sign}{rounded:,}"


def format_by_spec(
    value: float | int | str | None,
    *,
    unit: UnitKind | None = None,
    excel_format: str | None = None,
    currency: str = "USD",
) -> str:
    """Format any table/KPI cell according to its ``unit`` and Excel ``format`` string."""
    if value is None:
        return "--"
    if isinstance(value, str):
        return value
    num = float(value)
    if math.isnan(num) or math.isinf(num):
        return "--"

    fmt = excel_format or ""
    if unit == "currency" or "$" in fmt:
        decimals = 2 if ".00" in fmt else 0
        return format_currency(num, currency=currency, decimals=decimals)
    if unit == "percent" or "%" in fmt:
        decimals = 2 if ".00%" in fmt else 1
        return format_percent(num, decimals=decimals)
    if unit == "ratio" or '"x"' in fmt or fmt.endswith("x"):
        decimals = 1 if "0.0" in fmt and "0.00" not in fmt else 2
        return format_ratio(num, decimals=decimals)
    if unit == "integer" or fmt == "#,##0":
        return format_integer(num)
    return f"{num:,.2f}"


def format_mom_delta(delta_pct: float | None) -> str:
    """Format a month-over-month relative delta string (e.g. ``+52.4% MoM``)."""
    if delta_pct is None or math.isnan(delta_pct) or math.isinf(delta_pct):
        return "n/a MoM"
    return f"{format_percent(delta_pct, decimals=1, signed=True)} MoM"
