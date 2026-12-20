"""Reading raw_records. Every query is scoped by tenant and passes values as parameters."""
from __future__ import annotations

import uuid
from typing import Iterator

import psycopg
from psycopg.rows import tuple_row

from app.domain.checks import RawRow

ORDER = "ORDER BY source_file, source_row, id"


def dataset_exists(conn: psycopg.Connection, tenant: str, dataset: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM raw_records WHERE tenant_id = %s AND dataset = %s LIMIT 1", (tenant, dataset)
    ).fetchone()
    return row is not None


def load_rows(conn: psycopg.Connection, tenant: str, dataset: str) -> list[RawRow]:
    return list(stream_rows(conn, tenant, dataset))


def stream_rows(conn: psycopg.Connection, tenant: str, dataset: str, batch: int = 5000) -> Iterator[RawRow]:
    """Rows in source_file, source_row order, fetched in batches with a server-side cursor,
    so a very large file never has to fit in memory at once."""
    with conn.transaction():
        with conn.cursor(name=f"raw_{uuid.uuid4().hex[:12]}", row_factory=tuple_row) as cur:
            cur.itersize = batch
            cur.execute(
                f"SELECT source_file, source_row, row_data FROM raw_records "
                f"WHERE tenant_id = %s AND dataset = %s {ORDER}",
                (tenant, dataset),
            )
            for source_file, source_row, data in cur:
                yield RawRow(source_file, source_row, data)
