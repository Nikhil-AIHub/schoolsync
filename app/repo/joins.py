"""Measuring a join between two clean tables, in one SQL query over whole sets of rows."""
from __future__ import annotations

import psycopg
from psycopg import sql

from app.domain.joins import JoinStats
from app.repo.clean import ident


def measure(conn: psycopg.Connection, left_table: str, left_col: str, right_table: str, right_col: str) -> JoinStats:
    # Empty values are stored as NULL, and NULL never matches anything.
    stmt = sql.SQL(
        """
        WITH l AS (SELECT {lc} AS v FROM {lt}),
             r AS (SELECT {rc} AS v FROM {rt}),
             r_counts AS (SELECT v, count(*) AS n FROM r WHERE v IS NOT NULL GROUP BY v)
        SELECT
            (SELECT count(*) FROM l)                                       AS left_rows,
            (SELECT count(*) FROM r)                                       AS right_rows,
            NOT EXISTS (SELECT 1 FROM l WHERE v IS NOT NULL GROUP BY v HAVING count(*) > 1) AS left_unique,
            NOT EXISTS (SELECT 1 FROM r_counts WHERE n > 1)                AS right_unique,
            (SELECT count(*) FROM l WHERE v IS NOT NULL)                   AS left_with_value,
            (SELECT count(*) FROM l JOIN r_counts USING (v))               AS left_matched,
            (SELECT count(*) FROM l JOIN r_counts USING (v) WHERE n > 1)   AS left_multi_matched
        """
    ).format(lc=sql.Identifier(left_col), lt=ident(left_table), rc=sql.Identifier(right_col), rt=ident(right_table))
    row = conn.execute(stmt).fetchone()
    assert row is not None
    return JoinStats(**row)
