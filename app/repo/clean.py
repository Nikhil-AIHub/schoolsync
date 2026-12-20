"""Clean tables: build jobs, creating and swapping typed tables, and reading them.

Names from school files never become SQL identifiers:
- table names are a hash of (tenant, dataset, version), e.g. clean.c_3f9a... and clean.r_3f9a...;
- column names are the column's `meaning`, which comes from a fixed list in the API.
Every identifier still goes through psycopg.sql.Identifier, and every value is a parameter.
"""
from __future__ import annotations

import hashlib
from typing import Any, Iterable

import psycopg
from psycopg import sql

SCHEMA = "clean"
PG_TYPES = {"text": "text", "integer": "bigint", "decimal": "numeric", "date": "date", "boolean": "boolean"}


def _digest(*parts: object) -> str:
    return hashlib.sha256("\x00".join(str(p) for p in parts).encode()).hexdigest()[:24]


def rows_table_name(tenant: str, dataset: str, version: int) -> str:
    return "c_" + _digest(tenant, dataset, version)


def rejected_table_name(tenant: str, dataset: str, version: int) -> str:
    return "r_" + _digest(tenant, dataset, version)


def view_name(tenant: str, dataset: str) -> str:
    return "a_" + _digest(tenant, dataset)


def ident(name: str) -> sql.Composable:
    return sql.Identifier(SCHEMA, name)


# ----------------------------------------------------------------------------------- jobs

def create_job(conn: psycopg.Connection, job_id: str, tenant: str, dataset: str, version: int) -> None:
    conn.execute(
        "INSERT INTO build_jobs (id, tenant_id, dataset, version, status) VALUES (%s, %s, %s, %s, 'queued')",
        (job_id, tenant, dataset, version),
    )


def get_job(conn: psycopg.Connection, tenant: str, job_id: str) -> dict[str, Any] | None:
    return conn.execute("SELECT * FROM build_jobs WHERE tenant_id = %s AND id = %s", (tenant, job_id)).fetchone()


def set_job_running(conn: psycopg.Connection, job_id: str) -> None:
    conn.execute("UPDATE build_jobs SET status = 'running', started_at = now() WHERE id = %s", (job_id,))


def set_job_progress(conn: psycopg.Connection, job_id: str, received: int) -> None:
    conn.execute("UPDATE build_jobs SET rows_received = %s WHERE id = %s", (received, job_id))


def set_job_succeeded(conn: psycopg.Connection, job_id: str, received: int, loaded: int, rejected: int) -> None:
    conn.execute(
        """UPDATE build_jobs SET status = 'succeeded', rows_received = %s, rows_loaded = %s,
                  rows_rejected = %s, error = NULL, finished_at = now() WHERE id = %s""",
        (received, loaded, rejected, job_id),
    )


def set_job_failed(conn: psycopg.Connection, job_id: str, error: str) -> None:
    conn.execute(
        "UPDATE build_jobs SET status = 'failed', error = %s, finished_at = now() WHERE id = %s", (error, job_id)
    )


def fail_unfinished_jobs(conn: psycopg.Connection) -> int:
    """At start-up: a job that was queued or running when the service stopped will never finish."""
    cur = conn.execute(
        """UPDATE build_jobs SET status = 'failed', error = 'the service restarted before the build finished; '
                  'start the build again', finished_at = now()
            WHERE status IN ('queued', 'running')"""
    )
    return cur.rowcount


# ----------------------------------------------------------------------------------- building

def lock_build(conn: psycopg.Connection, tenant: str, dataset: str, version: int) -> None:
    """Only one build of the same version at a time, until the end of the current transaction."""
    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"build:{tenant}:{dataset}:{version}",))


def create_rows_table(conn: psycopg.Connection, name: str, columns: list[dict[str, Any]]) -> None:
    cols = [sql.SQL("_seq bigint NOT NULL"), sql.SQL("source_file text NOT NULL"),
            sql.SQL("source_row integer NOT NULL")]
    cols += [sql.SQL("{} {}").format(sql.Identifier(c["meaning"]), sql.SQL(PG_TYPES[c["type"]])) for c in columns]
    conn.execute(sql.SQL("CREATE TABLE {} ({})").format(ident(name), sql.SQL(", ").join(cols)))


def create_rejected_table(conn: psycopg.Connection, name: str) -> None:
    conn.execute(sql.SQL(
        """CREATE TABLE {} (_seq bigint NOT NULL, source_file text NOT NULL, source_row integer NOT NULL,
                            column_name text, value text, reason text NOT NULL)"""
    ).format(ident(name)))


def copy_rows(conn: psycopg.Connection, name: str, columns: list[dict[str, Any]],
              rows: Iterable[tuple[Any, ...]]) -> None:
    """Bulk-load rows with COPY: one round trip for the whole table, not one INSERT per row."""
    names = [sql.Identifier(n) for n in ("_seq", "source_file", "source_row")]
    names += [sql.Identifier(c["meaning"]) for c in columns]
    stmt = sql.SQL("COPY {} ({}) FROM STDIN").format(ident(name), sql.SQL(", ").join(names))
    with conn.cursor() as cur, cur.copy(stmt) as copy:
        for row in rows:
            copy.write_row(row)


def copy_rejections(conn: psycopg.Connection, name: str, rows: Iterable[tuple[Any, ...]]) -> None:
    stmt = sql.SQL("COPY {} (_seq, source_file, source_row, column_name, value, reason) FROM STDIN").format(ident(name))
    with conn.cursor() as cur, cur.copy(stmt) as copy:
        for row in rows:
            copy.write_row(row)


def finish_tables(conn: psycopg.Connection, rows_name: str, rejected_name: str) -> None:
    for name in (rows_name, rejected_name):
        conn.execute(sql.SQL("ALTER TABLE {} ADD PRIMARY KEY (_seq)").format(ident(name)))
        conn.execute(sql.SQL("ANALYZE {}").format(ident(name)))


def swap_in(conn: psycopg.Connection, staging: str, final: str) -> None:
    """Replace `final` with `staging` inside the caller's transaction. Readers see either the old
    table or the new one, never a half-built one: the change becomes visible only at commit."""
    conn.execute(sql.SQL("DROP TABLE IF EXISTS {} CASCADE").format(ident(final)))
    conn.execute(sql.SQL("ALTER TABLE {} RENAME TO {}").format(ident(staging), sql.Identifier(final)))


def record_built(conn: psycopg.Connection, *, tenant: str, dataset: str, version: int, rows_table: str,
                 rejected_table: str, job_id: str, received: int, loaded: int, rejected: int) -> None:
    conn.execute(
        """INSERT INTO clean_tables (tenant_id, dataset, version, rows_table, rejected_table, job_id,
                                     rows_received, rows_loaded, rows_rejected)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
           ON CONFLICT (tenant_id, dataset, version) DO UPDATE
              SET rows_table = EXCLUDED.rows_table, rejected_table = EXCLUDED.rejected_table,
                  job_id = EXCLUDED.job_id, rows_received = EXCLUDED.rows_received,
                  rows_loaded = EXCLUDED.rows_loaded, rows_rejected = EXCLUDED.rows_rejected, built_at = now()""",
        (tenant, dataset, version, rows_table, rejected_table, job_id, received, loaded, rejected),
    )


# ----------------------------------------------------------------------------------- reading

def get_built(conn: psycopg.Connection, tenant: str, dataset: str, version: int) -> dict[str, Any] | None:
    return conn.execute(
        "SELECT * FROM clean_tables WHERE tenant_id = %s AND dataset = %s AND version = %s",
        (tenant, dataset, version),
    ).fetchone()


def highest_built(conn: psycopg.Connection, tenant: str, dataset: str) -> int | None:
    row = conn.execute(
        "SELECT max(version) AS v FROM clean_tables WHERE tenant_id = %s AND dataset = %s", (tenant, dataset)
    ).fetchone()
    return row["v"] if row else None


def read_rows(conn: psycopg.Connection, table: str, columns: list[dict[str, Any]], after_seq: int,
              limit: int) -> list[dict[str, Any]]:
    names = [sql.Identifier(n) for n in ("_seq", "source_file", "source_row")]
    names += [sql.Identifier(c["meaning"]) for c in columns]
    stmt = sql.SQL("SELECT {} FROM {} WHERE _seq > %s ORDER BY _seq LIMIT %s").format(
        sql.SQL(", ").join(names), ident(table))
    return conn.execute(stmt, (after_seq, limit)).fetchall()


def read_rejected(conn: psycopg.Connection, table: str, after_seq: int, limit: int) -> list[dict[str, Any]]:
    stmt = sql.SQL(
        """SELECT _seq, source_file, source_row, column_name AS "column", value, reason
             FROM {} WHERE _seq > %s ORDER BY _seq LIMIT %s"""
    ).format(ident(table))
    return conn.execute(stmt, (after_seq, limit)).fetchall()
