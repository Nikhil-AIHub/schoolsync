import datetime as dt
from decimal import Decimal

import pytest

from app.domain.casting import (
    MISSING,
    CastError,
    can_cast,
    cast,
    has_leading_zero,
    is_ambiguous_date,
    is_empty,
)


@pytest.mark.parametrize("value, expected", [("-12", -12), ("0078", 78), ("+5", 5), ("0", 0)])
def test_integer_ok(value, expected):
    assert cast(value, "integer") == expected


@pytest.mark.parametrize("value", ["1,000", "78.5", "AB", "", "1e3", "12 3", "--1"])
def test_integer_fails(value):
    assert not can_cast(value, "integer")


@pytest.mark.parametrize("value, expected", [("78.5", Decimal("78.5")), (".5", Decimal("0.5")),
                                             ("100", Decimal("100")), ("-3.25", Decimal("-3.25"))])
def test_decimal_ok(value, expected):
    assert cast(value, "decimal") == expected


@pytest.mark.parametrize("value", ["78.", "1,5", "abc", "1.2.3", "."])
def test_decimal_fails(value):
    assert not can_cast(value, "decimal")


@pytest.mark.parametrize("value, expected", [("Y", True), ("yes", True), ("TRUE", True), ("t", True), ("1", True),
                                             ("N", False), ("No", False), ("false", False), ("f", False), ("0", False)])
def test_boolean(value, expected):
    assert cast(value, "boolean") is expected


def test_boolean_fails():
    with pytest.raises(CastError):
        cast("P", "boolean")


@pytest.mark.parametrize("value, fmt, expected", [
    ("15/06/2026", "DD/MM/YYYY", dt.date(2026, 6, 15)),
    ("06/15/2026", "MM/DD/YYYY", dt.date(2026, 6, 15)),
    ("15-06-2026", "DD-MM-YYYY", dt.date(2026, 6, 15)),
    ("2026-06-15", "YYYY-MM-DD", dt.date(2026, 6, 15)),
    ("05-Jul-2026", "DD-Mon-YYYY", dt.date(2026, 7, 5)),
])
def test_dates(value, fmt, expected):
    assert cast(value, "date", fmt) == expected


@pytest.mark.parametrize("value, fmt", [
    ("2026-06-29", "DD/MM/YYYY"),   # right date, wrong format: the GV attendance case
    ("31/02/2026", "DD/MM/YYYY"),   # not a real date
    ("5/7/2026", "DD/MM/YYYY"),     # format needs two digits
    ("15/06/26", "DD/MM/YYYY"),
    ("05-Jux-2026", "DD-Mon-YYYY"),
])
def test_date_fails(value, fmt):
    assert not can_cast(value, "date", fmt)


def test_text_always_converts():
    assert cast("anything at all", "text") == "anything at all"


@pytest.mark.parametrize("raw, empty_values, expected", [
    (MISSING, [], True), (None, [], True), ("", [], True), ("   ", [], True),
    ("AB", ["AB"], True), ("  AB ", ["AB"], True), ("AB", [], False), ("0", [], False),
])
def test_is_empty(raw, empty_values, expected):
    assert is_empty(raw, empty_values) is expected


@pytest.mark.parametrize("value, expected", [("000123", True), ("07.5", True), ("-012", True),
                                             ("0", False), ("0.5", False), ("123", False), ("10", False)])
def test_leading_zero(value, expected):
    assert has_leading_zero(value) is expected


def test_ambiguous_dates():
    assert is_ambiguous_date("06/07/2026", "DD/MM/YYYY")      # 6 July or 7 June?
    assert not is_ambiguous_date("15/07/2026", "DD/MM/YYYY")  # day 15 can only be a day
    assert not is_ambiguous_date("2026-07-06", "YYYY-MM-DD")  # this format has no swapped twin
