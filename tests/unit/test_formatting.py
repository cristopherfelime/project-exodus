"""Display conventions shared by slides and commentary."""

import pytest

from exodus.payload.formatting import (
    format_by_spec,
    format_compact_currency,
    format_currency,
    format_integer,
    format_mom_delta,
    format_percent,
    format_ratio,
)


def test_numeric_formats():
    assert format_currency(245727.8) == "$245,728"
    assert format_currency(-33.36, currency="CAD", decimals=2) == "-CA$33.36"
    assert format_currency(72, signed=True, currency="EUR") == "+EUR 72"
    assert format_currency(12, currency="JPY") == "JPY 12"
    assert format_compact_currency(-1200000) == "-$1.2M"
    assert format_compact_currency(245727.8) == "$246k"
    assert format_compact_currency(850) == "$850"
    assert format_percent(0.096) == "9.6%"
    assert format_ratio(2.659) == "2.66x"
    assert format_integer(4112, signed=True) == "+4,112"
    assert format_mom_delta(0.524) == "+52.4% MoM"
    assert format_mom_delta(-0.08) == "-8.0% MoM"
    assert format_mom_delta(0) == "0.0% MoM"


@pytest.mark.parametrize("value", [None, float("nan"), float("inf"), float("-inf")])
def test_missing(value):
    for formatter in (
        format_currency,
        format_compact_currency,
        format_percent,
        format_ratio,
        format_integer,
        format_by_spec,
    ):
        assert formatter(value) == "--"
    assert format_mom_delta(value) == "n/a MoM"


@pytest.mark.parametrize(
    ("value", "fmt", "expected"),
    [
        (12.6, "$#,##0", "$13"),
        (12.6, "$0.00", "$12.60"),
        (0.0141, "0.00%", "1.41%"),
        (3.47, '0.0"x"', "3.5x"),
        (4112, "#,##0", "4,112"),
        ("Meta", None, "Meta"),
    ],
)
def test_spec(value, fmt, expected):
    assert format_by_spec(value, excel_format=fmt) == expected
    assert format_by_spec(0.04, unit="percent") == "4.0%"
