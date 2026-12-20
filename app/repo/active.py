"""(Bonus) The active version of each dataset, exposed as one stable view per dataset.

Dashboards read the view clean.a_<hash>. Switching versions replaces the view inside one transaction,
so a reader sees all of one version or all of the other, never a mix.
"""
from __future__ import annotations

from typing import Any

import psycopg
from psycopg import sql

from app.repo.clean import ident


def lock(conn: psycopg.Connection, tenant: str, dataset: str) -> None:
    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"active:{tenant}:{dataset}",))


def get(conn: psycopg.Connection, tenant: str, dataset: str) -> dict[str, Any] | None:
    return conn.execute(
        "SELECT * FROM active_versions WHERE tenant_id = %s AND dataset = %s", (tenant, dataset)
    ).fetchone()


def point_view(conn: psycopg.Connection, view: str, table: str) -> None:
    conn.execute(sql.SQL("DROP VIEW IF EXISTS {}").format(ident(view)))
    conn.execute(sql.SQL("CREATE VIEW {} AS SELECT * FROM {}").format(ident(view), ident(table)))


def set_active(conn: psycopg.Connection, *, tenant: str, dataset: str, version: int, previous: int | None,
               view: str) -> None:
    conn.execute(
        """INSERT INTO active_versions (tenant_id, dataset, version, previous_version, view_name)
           VALUES (%s, %s, %s, %s, %s)
           ON CONFLICT (tenant_id, dataset) DO UPDATE
              SET version = EXCLUDED.version, previous_version = EXCLUDED.previous_version,
                  view_name = EXCLUDED.view_name, activated_at = now()""",
        (tenant, dataset, version, previous, view),
    )


def rows_lost(conn: psycopg.Connection, old_table: str, new_table: str) -> int:
    """Rows loaded by the old version that the new version does not load."""
    stmt = sql.SQL(
        """SELECT count(*) AS n FROM {old} o
            WHERE NOT EXISTS (SELECT 1 FROM {new} n
                              WHERE n.source_file = o.source_file AND n.source_row = o.source_row)"""
    ).format(old=ident(old_table), new=ident(new_table))
    row = conn.execute(stmt).fetchone()
    return int(row["n"]) if row else 0


def numeric_meanings(old_cols: list[dict[str, Any]], new_cols: list[dict[str, Any]]) -> list[str]:
    numeric = {"integer", "decimal"}
    old = {c["meaning"] for c in old_cols if c["type"] in numeric}
    return [c["meaning"] for c in new_cols if c["type"] in numeric and c["meaning"] in old]


def changed_totals(conn: psycopg.Connection, old_table: str, new_table: str, meanings: list[str]) -> list[dict[str, Any]]:
    """For each numeric column in both, compare the totals over rows loaded by both versions."""
    out = []
    for m in meanings:
        stmt = sql.SQL(
            """SELECT sum(o.{c}) AS old_total, sum(n.{c}) AS new_total
                 FROM {old} o JOIN {new} n USING (source_file, source_row)"""
        ).format(c=sql.Identifier(m), old=ident(old_table), new=ident(new_table))
        row = conn.execute(stmt).fetchone()
        if row and row["old_total"] != row["new_total"]:
            out.append({"column": m, "old_total": str(row["old_total"]), "new_total": str(row["new_total"])})
    return out

