"""Storing suggestions and their latest check result."""
from __future__ import annotations

from typing import Any

import psycopg
from psycopg.types.json import Jsonb


def insert(conn: psycopg.Connection, *, id: str, tenant: str, dataset: str, columns: list[dict[str, Any]],
           decision: str, version: int | None, change_type: str | None, checks: list[dict[str, Any]]) -> None:
    conn.execute(
        """INSERT INTO suggestions (id, tenant_id, dataset, columns, decision, version, change_type, checks)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
        (id, tenant, dataset, Jsonb(columns), decision, version, change_type, Jsonb(checks)),
    )


def get(conn: psycopg.Connection, tenant: str, suggestion_id: str, *, lock: bool = False) -> dict[str, Any] | None:
    sql = "SELECT * FROM suggestions WHERE tenant_id = %s AND id = %s"
    if lock:
        sql += " FOR UPDATE"
    return conn.execute(sql, (tenant, suggestion_id)).fetchone()


def update_result(conn: psycopg.Connection, tenant: str, suggestion_id: str, *, columns: list[dict[str, Any]],
                  decision: str, version: int | None, change_type: str | None, checks: list[dict[str, Any]],
                  approved_by: str | None) -> None:
    conn.execute(
        """UPDATE suggestions
              SET columns = %s, decision = %s, version = %s, change_type = %s, checks = %s,
                  approved_by = %s, updated_at = now()
            WHERE tenant_id = %s AND id = %s""",
        (Jsonb(columns), decision, version, change_type, Jsonb(checks), approved_by, tenant, suggestion_id),
    )
