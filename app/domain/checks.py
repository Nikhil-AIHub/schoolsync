"""Checking an AI suggestion against the real raw rows.

Pure functions: they take the columns and the raw rows and return check results. No database.
The rules are described in openapi.yaml under CheckResult.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable

from app.domain.casting import (
    MISSING,
    SWAPPED_FORMAT,
    can_cast,
    has_leading_zero,
    is_ambiguous_date,
    is_empty,
    normalize,
)
from app.domain.models import Column

FAIL_THRESHOLD = 0.001  # a column passes type_cast if no more than 0.1% of its non-empty values fail
SAMPLE_LIMIT = 10

# Checks a person can't wave through at approval: the data must actually pass.
DATA_CHECKS = frozenset({"column_exists", "type_cast", "not_empty", "id_present", "id_not_empty", "id_unique"})
# Checks that need a person's judgement; an approval accepts them.
JUDGEMENT_CHECKS = frozenset({"leading_zeros", "date_ambiguous"})


@dataclass(frozen=True)
class RawRow:
    source_file: str
    source_row: int
    data: dict[str, Any]


@dataclass
class CheckResult:
    check: str
    column: str | None
    checked: int
    failed: int
    passed: bool
    sample_rows: list[tuple[str, int]] = field(default_factory=list)

    @property
    def failure_rate(self) -> float:
        return self.failed / self.checked if self.checked else 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "check": self.check,
            "column": self.column,
            "passed": self.passed,
            "checked": self.checked,
            "failed": self.failed,
            "failure_rate": self.failure_rate,
            "sample_rows": [{"source_file": f, "source_row": r} for f, r in self.sample_rows],
        }


class _Counter:
    """Counts failures and keeps the lowest failing rows as samples."""

    def __init__(self) -> None:
        self.checked = 0
        self.failed = 0
        self.samples: list[tuple[str, int]] = []

    def add(self, ok: bool, row: RawRow) -> None:
        self.checked += 1
        if not ok:
            self.failed += 1
            self.samples.append((row.source_file, row.source_row))

    def sample(self) -> list[tuple[str, int]]:
        return sorted(self.samples)[:SAMPLE_LIMIT]


def _sorted(rows: Iterable[RawRow]) -> list[RawRow]:
    return sorted(rows, key=lambda r: (r.source_file, r.source_row))


def check_column(col: Column, rows: list[RawRow]) -> list[CheckResult]:
    """All column checks for one column, in a fixed order."""
    results: list[CheckResult] = []
    name = col.source_name

    exists = any(name in r.data for r in rows)
    results.append(CheckResult("column_exists", name, checked=1, failed=0 if exists else 1, passed=exists))

    cast_c, zero_c, amb_c, empty_c = _Counter(), _Counter(), _Counter(), _Counter()
    check_dates = col.type == "date" and col.format in SWAPPED_FORMAT
    for row in rows:
        raw = row.data.get(name, MISSING)
        empty = is_empty(raw, col.empty_values)
        if not col.can_be_empty:
            empty_c.add(not empty, row)
        if empty:
            continue
        value = normalize(raw)
        assert value is not None
        ok = can_cast(value, col.type, col.format)
        if col.type != "text":
            cast_c.add(ok, row)
        if col.type in ("integer", "decimal"):
            zero_c.add(not has_leading_zero(value), row)
        if check_dates and ok:
            amb_c.add(not is_ambiguous_date(value, col.format), row)

    if col.type != "text":
        rate = cast_c.failed / cast_c.checked if cast_c.checked else 0.0
        results.append(CheckResult("type_cast", name, cast_c.checked, cast_c.failed,
                                   passed=rate <= FAIL_THRESHOLD, sample_rows=cast_c.sample()))
    if col.type in ("integer", "decimal"):
        results.append(CheckResult("leading_zeros", name, zero_c.checked, zero_c.failed,
                                   passed=zero_c.failed == 0, sample_rows=zero_c.sample()))
    if check_dates:
        # Fails only when every convertible value could be read either way.
        all_ambiguous = amb_c.checked > 0 and amb_c.failed == amb_c.checked
        results.append(CheckResult("date_ambiguous", name, amb_c.checked, amb_c.failed,
                                   passed=not all_ambiguous, sample_rows=amb_c.sample()))
    if not col.can_be_empty:
        results.append(CheckResult("not_empty", name, empty_c.checked, empty_c.failed,
                                   passed=empty_c.failed == 0, sample_rows=empty_c.sample()))
    return results


def id_key(row: RawRow, id_cols: list[Column]) -> tuple[str, ...] | None:
    """The row's ID (trimmed values of every ID column), or None if any part is empty."""
    parts: list[str] = []
    for c in id_cols:
        raw = row.data.get(c.source_name, MISSING)
        if is_empty(raw, c.empty_values):
            return None
        parts.append(normalize(raw) or "")
    return tuple(parts)


def check_table(columns: list[Column], rows: list[RawRow]) -> list[CheckResult]:
    id_cols = [c for c in columns if c.part_of_id]
    results = [CheckResult("id_present", None, checked=1, failed=0 if id_cols else 1, passed=bool(id_cols))]
    if not id_cols:
        return results

    not_empty, unique = _Counter(), _Counter()
    seen: set[tuple[str, ...]] = set()
    for row in rows:  # rows are in source_file, source_row order: the first one keeps its ID
        key = id_key(row, id_cols)
        not_empty.add(key is not None, row)
        if key is None:
            continue
        unique.add(key not in seen, row)
        seen.add(key)

    results.append(CheckResult("id_not_empty", None, not_empty.checked, not_empty.failed,
                               passed=not_empty.failed == 0, sample_rows=not_empty.sample()))
    results.append(CheckResult("id_unique", None, unique.checked, unique.failed,
                               passed=unique.failed == 0, sample_rows=unique.sample()))
    return results


def run_checks(columns: list[Column], rows: Iterable[RawRow]) -> list[CheckResult]:
    """Every check: column checks in suggestion order, then the table checks."""
    ordered = _sorted(rows)
    results: list[CheckResult] = []
    for col in columns:
        results.extend(check_column(col, ordered))
    results.extend(check_table(columns, ordered))
    return results


def missing_columns(results: list[CheckResult]) -> bool:
    return any(r.check == "column_exists" and not r.passed for r in results)


def failing(results: list[CheckResult], kinds: frozenset[str] | None = None) -> list[CheckResult]:
    return [r for r in results if not r.passed and (kinds is None or r.check in kinds)]
