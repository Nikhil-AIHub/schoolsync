"""Turning raw text values into typed values.

One implementation is used by both the suggestion checks and the builds, so a value that passes a
check always loads the same way. All functions are pure.

Rules (from openapi.yaml): values are trimmed first.
- integer: optional sign then digits (`-12`, `0078`). No commas, no decimal point.
- decimal: optional sign, digits, optional fractional part (`78.5`, `.5`, `100`).
- boolean: y/yes/true/t/1 -> True, n/no/false/f/0 -> False (case-insensitive).
- date: must match the column's format exactly and be a real calendar date.
- text: always converts.
"""
from __future__ import annotations

import datetime as dt
import re
from decimal import Decimal
from typing import Any

MISSING = object()  # marks a key that is not in the raw row at all

_INT_RE = re.compile(r"^[+-]?\d+$")
_DEC_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d+)?|\.\d+)$")
_LEADING_ZERO_RE = re.compile(r"^[+-]?0\d")

_TRUE = frozenset({"y", "yes", "true", "t", "1"})
_FALSE = frozenset({"n", "no", "false", "f", "0"})

_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}

# format -> (regex, order of the captured groups)
DATE_FORMATS: dict[str, tuple[re.Pattern[str], tuple[str, str, str]]] = {
    "DD/MM/YYYY": (re.compile(r"^(\d{2})/(\d{2})/(\d{4})$"), ("d", "m", "y")),
    "MM/DD/YYYY": (re.compile(r"^(\d{2})/(\d{2})/(\d{4})$"), ("m", "d", "y")),
    "DD-MM-YYYY": (re.compile(r"^(\d{2})-(\d{2})-(\d{4})$"), ("d", "m", "y")),
    "MM-DD-YYYY": (re.compile(r"^(\d{2})-(\d{2})-(\d{4})$"), ("m", "d", "y")),
    "YYYY-MM-DD": (re.compile(r"^(\d{4})-(\d{2})-(\d{2})$"), ("y", "m", "d")),
    "DD-Mon-YYYY": (re.compile(r"^(\d{2})-([A-Za-z]{3})-(\d{4})$"), ("d", "mon", "y")),
}

# Formats where day and month can be swapped, and the format that swaps them.
SWAPPED_FORMAT = {
    "DD/MM/YYYY": "MM/DD/YYYY",
    "MM/DD/YYYY": "DD/MM/YYYY",
    "DD-MM-YYYY": "MM-DD-YYYY",
    "MM-DD-YYYY": "DD-MM-YYYY",
}


class CastError(ValueError):
    """The value can't be converted to the column's type."""


def normalize(raw: Any) -> str | None:
    """Trim a raw value. Returns None when the key is missing or the value is JSON null."""
    if raw is MISSING or raw is None:
        return None
    return str(raw).strip()


def is_empty(raw: Any, empty_values: list[str] | tuple[str, ...] = ()) -> bool:
    """Empty means: missing, only whitespace, or (after trimming) one of the column's empty_values."""
    v = normalize(raw)
    if v is None or v == "":
        return True
    return v in {e.strip() for e in empty_values}


def parse_date(value: str, fmt: str) -> dt.date:
    try:
        pattern, order = DATE_FORMATS[fmt]
    except KeyError:
        raise CastError(f"unknown date format {fmt}") from None
    m = pattern.match(value)
    if not m:
        raise CastError(f"'{value}' does not match {fmt}")
    parts = dict(zip(order, m.groups()))
    month = _MONTHS.get(parts["mon"].lower()) if "mon" in parts else int(parts["m"])
    if month is None:
        raise CastError(f"'{value}' has an unknown month name")
    try:
        return dt.date(int(parts["y"]), month, int(parts["d"]))
    except ValueError:
        raise CastError(f"'{value}' is not a real calendar date") from None


def cast(value: str, col_type: str, fmt: str | None = None) -> Any:
    """Convert a trimmed, non-empty value. Raises CastError if it can't be converted."""
    if col_type == "text":
        return value
    if col_type == "integer":
        if not _INT_RE.match(value):
            raise CastError(f"'{value}' is not a whole number")
        return int(value)
    if col_type == "decimal":
        if not _DEC_RE.match(value):
            raise CastError(f"'{value}' is not a decimal number")
        return Decimal(value)
    if col_type == "boolean":
        low = value.lower()
        if low in _TRUE:
            return True
        if low in _FALSE:
            return False
        raise CastError(f"'{value}' is not a yes/no value")
    if col_type == "date":
        if not fmt:
            raise CastError("date column has no format")
        return parse_date(value, fmt)
    raise CastError(f"unknown type {col_type}")


def can_cast(value: str, col_type: str, fmt: str | None = None) -> bool:
    try:
        cast(value, col_type, fmt)
        return True
    except CastError:
        return False


def has_leading_zero(value: str) -> bool:
    """`000123` and `07.5` have a leading zero; `0` and `0.5` don't."""
    return bool(_LEADING_ZERO_RE.match(value))


def is_ambiguous_date(value: str, fmt: str) -> bool:
    """True if the value is also a valid date with day and month swapped."""
    other = SWAPPED_FORMAT.get(fmt)
    return other is not None and can_cast(value, "date", other)
