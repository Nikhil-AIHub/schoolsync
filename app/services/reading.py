"""Reading clean rows and rejected values, page by page, and choosing which version to read."""
from __future__ import annotations

import base64
import datetime as dt
from decimal import Decimal
from typing import Any

import psycopg

from app.db import connection
from app.errors import Problem, not_found
from app.repo import active as active_repo, clean, raw, versions as ver_repo


def encode_cursor(seq: int) -> str:
    return base64.urlsafe_b64encode(f"s:{seq}".encode()).decode().rstrip("=")


def decode_cursor(cursor: str | None) -> int:
    if not cursor:
        return 0
    try:
        text = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)).decode()
        if not text.startswith("s:"):
            raise ValueError
        return int(text[2:])
    except (ValueError, UnicodeDecodeError):
        raise Problem(422, "invalid_cursor", "Invalid cursor",
                      "The cursor is not valid. Use the next_cursor value from the previous page.") from None


def not_built(dataset: str, version: int) -> Problem:
    return Problem(409, "not_built", "Not built yet",
                   f"Version {version} of '{dataset}' has no completed build. "
                   f"Start one with POST /datasets/{dataset}/builds.")


def resolve(conn: psycopg.Connection, tenant: str, dataset: str, version: int | None) -> tuple[dict[str, Any], dict[str, Any]]:
    """Pick the version to read and return (version row, built row).

    With no version: the active version (bonus) if one is set, otherwise the highest built version.
    """
    if version is None:
        active = active_repo.get(conn, tenant, dataset)
        if active:
            version = active["version"]
        else:
            version = clean.highest_built(conn, tenant, dataset)
            if version is None:
                if ver_repo.latest(conn, tenant, dataset) is None and not raw.dataset_exists(conn, tenant, dataset):
                    raise not_found(f"Dataset '{dataset}'")
                raise Problem(409, "not_built", "Not built yet",
                              f"'{dataset}' has no completed build yet. Save a version and build it first.")
    saved = ver_repo.get(conn, tenant, dataset, version)
    if saved is None:
        raise not_found(f"Version {version} of dataset '{dataset}'")
    built = clean.get_built(conn, tenant, dataset, version)
    if built is None:
        raise not_built(dataset, version)
    return saved, built


def _json_value(v: Any) -> Any:
    if isinstance(v, Decimal):
        return int(v) if v == v.to_integral_value() and v.as_tuple().exponent >= 0 else float(v)
    if isinstance(v, dt.date):
        return v.isoformat()
    return v


def rows(tenant: str, dataset: str, version: int | None, limit: int, cursor: str | None) -> dict[str, Any]:
    after = decode_cursor(cursor)
    with connection() as conn, conn.transaction():
        saved, built = resolve(conn, tenant, dataset, version)
        page = clean.read_rows(conn, built["rows_table"], saved["columns"], after, limit + 1)
    more = len(page) > limit
    page = page[:limit]
    out = [{k: _json_value(v) for k, v in r.items() if k != "_seq"} for r in page]
    return {"dataset": dataset, "version": saved["version"], "rows": out,
            "next_cursor": encode_cursor(page[-1]["_seq"]) if more else None}


def rejected(tenant: str, dataset: str, version: int, limit: int, cursor: str | None) -> dict[str, Any]:
    after = decode_cursor(cursor)
    with connection() as conn, conn.transaction():
        saved, built = resolve(conn, tenant, dataset, version)
        page = clean.read_rejected(conn, built["rejected_table"], after, limit + 1)
    more = len(page) > limit
    page = page[:limit]
    items = [{k: v for k, v in r.items() if k != "_seq"} for r in page]
    return {"dataset": dataset, "version": saved["version"], "items": items,
            "next_cursor": encode_cursor(page[-1]["_seq"]) if more else None}
