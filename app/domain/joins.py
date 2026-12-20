"""Deciding whether a join is safe, from numbers measured in the data. Pure: no database.

The numbers come from the clean tables (see app/repo/joins.py). The decision never looks at
column names, only at what the data shows.
"""
from __future__ import annotations

from dataclasses import dataclass

SAFE_MATCH_RATE = 0.95


@dataclass(frozen=True)
class JoinStats:
    left_rows: int
    right_rows: int
    left_unique: bool       # no non-empty value repeats on the left
    right_unique: bool      # no non-empty value repeats on the right
    left_with_value: int    # left rows with a non-empty value
    left_matched: int       # of those, rows that find at least one right row
    left_multi_matched: int  # of those, rows that find more than one right row


def kind_of(left_unique: bool, right_unique: bool) -> str:
    if left_unique and right_unique:
        return "one_to_one"
    if right_unique:
        return "many_to_one"
    if left_unique:
        return "one_to_many"
    return "many_to_many"


def decide(stats: JoinStats) -> dict[str, object]:
    match_rate = stats.left_matched / stats.left_with_value if stats.left_with_value else 0.0
    double_counts = stats.left_multi_matched > 0
    safe = not double_counts and match_rate >= SAFE_MATCH_RATE
    return {
        "left_rows": stats.left_rows,
        "right_rows": stats.right_rows,
        "left_unique": stats.left_unique,
        "right_unique": stats.right_unique,
        "match_rate": match_rate,
        "kind": kind_of(stats.left_unique, stats.right_unique),
        "double_counts": double_counts,
        "decision": "safe" if safe else "unsafe",
    }
