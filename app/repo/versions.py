"""Saved versions of a dataset's design. Versions are only ever inserted (a trigger forbids changes)."""
from __future__ import annotations

from typing import Any

import psycopg
from psycopg.types.json import Jsonb


def lock_dataset(conn: psycopg.Connection, tenant: str, dataset: str) -> None:
    """Serialise version saving for one dataset, until the end of the current transaction."""
    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"versions:{tenant}:{dataset}",))


def latest(conn: psycopg.Connection, tenant: str, dataset: str) -> dict[str, Any] | None:
    return conn.execute(
        """SELECT * FROM dataset_versions WHERE tenant_id = %s AND dataset = %s
           ORDER BY version DESC LIMIT 1""",
        (tenant, dataset),
    ).fetchone()


def get(conn: psycopg.Connection, tenant: str, dataset: str, version: int) -> dict[str, Any] | None:
    return conn.execute(
        "SELECT * FROM dataset_versions WHERE tenant_id = %s AND dataset = %s AND version = %s",
        (tenant, dataset, version),
    ).fetchone()


def list_all(conn: psycopg.Connection, tenant: str, dataset: str) -> list[dict[str, Any]]:
    return conn.execute(
        """SELECT version, change_type, created_at FROM dataset_versions
           WHERE tenant_id = %s AND dataset = %s ORDER BY version""",
        (tenant, dataset),
    ).fetchall()


def insert(conn: psycopg.Connection, *, tenant: str, dataset: str, version: int, columns: list[dict[str, Any]],
           change_type: str, suggestion_id: str) -> None:
    conn.execute(
        """INSERT INTO dataset_versions (tenant_id, dataset, version, columns, change_type, suggestion_id)
           VALUES (%s, %s, %s, %s, %s, %s)""",
        (tenant, dataset, version, Jsonb(columns), change_type, suggestion_id),
    )
