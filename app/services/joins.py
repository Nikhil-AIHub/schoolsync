"""Checking whether two clean tables can be joined safely."""
from __future__ import annotations

from typing import Any

from app.db import connection
from app.domain.joins import decide
from app.domain.models import JoinRequest, JoinSide
from app.errors import Problem
from app.repo import joins as joins_repo
from app.services.reading import resolve


def _side(conn, tenant: str, side: JoinSide) -> tuple[str, dict[str, Any]]:  # type: ignore[no-untyped-def]
    saved, built = resolve(conn, tenant, side.dataset, side.version)
    col = next((c for c in saved["columns"] if c["meaning"] == side.column), None)
    if col is None:
        raise Problem(422, "unknown_column", "Column not in that version",
                      f"Version {saved['version']} of '{side.dataset}' has no column with meaning '{side.column}'.")
    return built["rows_table"], col


def check(tenant: str, req: JoinRequest) -> dict[str, Any]:
    with connection() as conn, conn.transaction():
        left_table, left_col = _side(conn, tenant, req.left)
        right_table, right_col = _side(conn, tenant, req.right)
        if left_col["type"] != right_col["type"]:
            raise Problem(422, "type_mismatch", "Columns have different types",
                          f"Left '{req.left.column}' is {left_col['type']} but right '{req.right.column}' is "
                          f"{right_col['type']}; values of different types can't be matched.")
        stats = joins_repo.measure(conn, left_table, left_col["meaning"], right_table, right_col["meaning"])
    return decide(stats)
