"""Database tests: a real PostgreSQL at TEST_DATABASE_URL, migrated from empty, with the app in-process.

The test database is wiped and migrated once per session. Each test adds its own small raw dataset
with a unique name, so tests don't depend on each other or on the seed data.
"""
from __future__ import annotations

import os
import time
import uuid
from pathlib import Path

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from app.config import ROOT, Settings, get_settings

GV_KEY, SR_KEY = "gv_live_7f3a9c51e2", "sr_live_2b81d4a6f0"
GV, SR = "green_valley", "sunrise"


def _test_url() -> str:
    return os.environ.get("TEST_DATABASE_URL") or get_settings().test_database_url


def _reset(url: str) -> None:
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute("""
            DROP SCHEMA IF EXISTS clean CASCADE;
            DROP TABLE IF EXISTS active_versions, clean_tables, build_jobs, dataset_versions, suggestions,
                                 raw_records, alembic_version CASCADE;
            DROP FUNCTION IF EXISTS dataset_versions_are_immutable() CASCADE;
        """)


@pytest.fixture(scope="session")
def db_url() -> str:
    url = _test_url()
    _reset(url)
    os.environ["MIGRATE_DATABASE_URL"] = url
    try:
        command.upgrade(Config(str(Path(ROOT) / "alembic.ini")), "head")  # `make migrate` on an empty database
    finally:
        os.environ.pop("MIGRATE_DATABASE_URL", None)
    return url


@pytest.fixture(scope="session")
def app_client(db_url):
    from app.main import create_app

    app = create_app(Settings(database_url=db_url, log_level="WARNING"))
    with TestClient(app) as client:
        yield client


class Api:
    def __init__(self, client: TestClient, tenant: str, key: str) -> None:
        self.c, self.tenant, self.key = client, tenant, key

    def url(self, path: str) -> str:
        return f"/v1/tenants/{self.tenant}{path}"

    def get(self, path: str, **kw):
        return self.c.get(self.url(path), headers={"X-Api-Key": self.key}, **kw)

    def post(self, path: str, json=None, **kw):
        return self.c.post(self.url(path), json=json, headers={"X-Api-Key": self.key}, **kw)

    def suggest(self, dataset: str, columns: list[dict]) -> dict:
        r = self.post("/suggestions", {"dataset": dataset, "columns": columns})
        assert r.status_code == 201, r.text
        return r.json()

    def build(self, dataset: str, version: int) -> dict:
        r = self.post(f"/datasets/{dataset}/builds", {"version": version})
        assert r.status_code == 202, r.text
        job_id = r.json()["job_id"]
        for _ in range(400):
            job = self.get(f"/jobs/{job_id}").json()
            if job["status"] in ("succeeded", "failed"):
                return job
            time.sleep(0.05)
        raise AssertionError("build did not finish")

    def all(self, dataset: str, kind: str = "rows", **params) -> list[dict]:
        out, cursor, key = [], None, "rows" if kind == "rows" else "items"
        while True:
            p = dict(params, limit=2)
            if cursor:
                p["cursor"] = cursor
            r = self.get(f"/datasets/{dataset}/{kind}", params=p)
            assert r.status_code == 200, r.text
            out += r.json()[key]
            cursor = r.json()["next_cursor"]
            if not cursor:
                return out


@pytest.fixture
def gv(app_client) -> Api:
    return Api(app_client, GV, GV_KEY)


@pytest.fixture
def sr(app_client) -> Api:
    return Api(app_client, SR, SR_KEY)


@pytest.fixture
def add_rows(db_url):
    """Insert raw rows for a new dataset; returns its name."""
    def add(tenant: str, rows: list, name: str | None = None) -> str:
        name = name or f"t_{uuid.uuid4().hex[:10]}"
        data = []
        for i, r in enumerate(rows, 1):
            f, n, d = r if isinstance(r, tuple) else ("test.csv", i, r)
            data.append((tenant, name, f, n, Jsonb(d)))
        with psycopg.connect(db_url, autocommit=True) as conn, conn.cursor() as cur:
            cur.executemany("INSERT INTO raw_records (tenant_id, dataset, source_file, source_row, row_data) "
                            "VALUES (%s, %s, %s, %s, %s)", data)
        return name
    return add


def col(source, meaning, typ="text", empty=False, pid=False, **extra) -> dict:
    return {"source_name": source, "meaning": meaning, "type": typ, "can_be_empty": empty, "part_of_id": pid, **extra}
