"""Turning raw rows into clean, typed rows using a saved version. Pure: no database.

Every raw row ends up either loaded or rejected, so rows_received = rows_loaded + rows_rejected.
- A row is rejected when any value can't be converted (cannot_convert), or when a column that can't
  be empty, or an ID column, is empty (empty_not_allowed). Every such value is recorded.
- Among the rows left, a row whose ID repeats an earlier row's ID is rejected (duplicate_id, recorded
  once with column None). Rows arrive in source_file, source_row order, so the lowest one keeps it.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Iterator

from app.domain.casting import MISSING, CastError, cast, is_empty, normalize
from app.domain.checks import RawRow
from app.domain.models import Column


@dataclass(frozen=True)
class Rejection:
    source_file: str
    source_row: int
    column: str | None
    value: str | None
    reason: str  # cannot_convert | empty_not_allowed | duplicate_id


@dataclass
class BuildCounts:
    received: int = 0
    loaded: int = 0
    rejected: int = 0


@dataclass
class RowBuilder:
    """Feed raw rows in order; get back clean rows, and collect rejections and counts."""

    columns: list[Column]
    counts: BuildCounts = field(default_factory=BuildCounts)
    rejections: list[Rejection] = field(default_factory=list)
    _seen_ids: set[tuple[Any, ...]] = field(default_factory=set)

    def __post_init__(self) -> None:
        self._id_positions = [i for i, c in enumerate(self.columns) if c.part_of_id]

    def process(self, row: RawRow) -> tuple[Any, ...] | None:
        """Return the typed values (in column order) or None if the row is rejected."""
        self.counts.received += 1
        values: list[Any] = []
        problems: list[Rejection] = []
        for col in self.columns:
            raw = row.data.get(col.source_name, MISSING)
            if is_empty(raw, col.empty_values):
                if not col.can_be_empty or col.part_of_id:
                    problems.append(Rejection(row.source_file, row.source_row, col.source_name,
                                              normalize(raw), "empty_not_allowed"))
                values.append(None)
                continue
            text = normalize(raw)
            assert text is not None
            try:
                values.append(cast(text, col.type, col.format))
            except CastError:
                problems.append(Rejection(row.source_file, row.source_row, col.source_name, text, "cannot_convert"))
                values.append(None)

        if problems:
            self.rejections.extend(problems)
            self.counts.rejected += 1
            return None

        if self._id_positions:
            # IDs compare on their typed values, so "0078" and "78" in an integer ID are the same student.
            key = tuple(values[i] for i in self._id_positions)
            if key in self._seen_ids:
                self.rejections.append(Rejection(row.source_file, row.source_row, None, None, "duplicate_id"))
                self.counts.rejected += 1
                return None
            self._seen_ids.add(key)

        self.counts.loaded += 1
        return tuple(values)

    def run(self, rows: Iterable[RawRow]) -> Iterator[tuple[str, int, tuple[Any, ...]]]:
        """Yield (source_file, source_row, values) for every row that loads."""
        for row in rows:
            values = self.process(row)
            if values is not None:
                yield row.source_file, row.source_row, values

    def sorted_rejections(self) -> list[Rejection]:
        """Ordered by source_file, source_row, column (duplicate_id, with no column, first)."""
        return sorted(self.rejections, key=lambda r: (r.source_file, r.source_row, r.column or ""))

