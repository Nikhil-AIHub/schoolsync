"""HTTP endpoints. Thin: they validate input, take the tenant from `current_tenant`, and call a service.

Handlers are plain `def` functions, so FastAPI runs them in a thread pool and the blocking database
calls never stall the event loop.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse

from app.auth import current_tenant
from app.db import connection
from app.domain.models import Approval, BuildRequest, JoinRequest, Suggestion
from app.errors import not_found
from app.repo import versions as ver_repo
from app.services import activation, builds, joins, reading, suggestions

router = APIRouter(prefix="/v1/tenants/{tenant}")
Tenant = Depends(current_tenant)


# ---------------------------------------------------------------------------------- suggestions

@router.post("/suggestions", status_code=201)
def post_suggestion(body: Suggestion, tenant: str = Tenant) -> dict[str, Any]:
    return suggestions.submit(tenant, body)


@router.get("/suggestions/{suggestion_id}")
def get_suggestion(suggestion_id: str, tenant: str = Tenant) -> dict[str, Any]:
    return suggestions.get(tenant, suggestion_id)


@router.post("/suggestions/{suggestion_id}/approve")
def approve_suggestion(suggestion_id: str, body: Approval | None = None, tenant: str = Tenant) -> dict[str, Any]:
    return suggestions.approve(tenant, suggestion_id, body or Approval())


# ---------------------------------------------------------------------------------- versions

@router.get("/datasets/{dataset}/versions")
def list_versions(dataset: str, tenant: str = Tenant) -> dict[str, Any]:
    with connection() as conn:
        rows = ver_repo.list_all(conn, tenant, dataset)
    if not rows:
        raise not_found(f"Dataset '{dataset}' (no saved versions)")
    return {"dataset": dataset, "versions": [
        {"version": r["version"], "change_type": r["change_type"], "created_at": r["created_at"].isoformat()}
        for r in rows]}


@router.get("/datasets/{dataset}/versions/{version}")
def get_version(dataset: str, version: int, tenant: str = Tenant) -> dict[str, Any]:
    with connection() as conn:
        row = ver_repo.get(conn, tenant, dataset, version)
    if row is None:
        raise not_found(f"Version {version} of dataset '{dataset}'")
    return {"dataset": dataset, "version": row["version"], "change_type": row["change_type"],
            "columns": row["columns"], "created_at": row["created_at"].isoformat()}


# ---------------------------------------------------------------------------------- builds and reading

@router.post("/datasets/{dataset}/builds", status_code=202)
def post_build(dataset: str, body: BuildRequest, tenant: str = Tenant) -> dict[str, Any]:
    return {"job_id": builds.start_build(tenant, dataset, body.version)}


@router.get("/jobs/{job_id}")
def get_job(job_id: str, tenant: str = Tenant) -> dict[str, Any]:
    return builds.get_job(tenant, job_id)


@router.get("/datasets/{dataset}/rows")
def get_rows(dataset: str, version: int | None = None, limit: int = Query(100, ge=1, le=1000),
             cursor: str | None = None, tenant: str = Tenant) -> dict[str, Any]:
    return reading.rows(tenant, dataset, version, limit, cursor)


@router.get("/datasets/{dataset}/rejected")
def get_rejected(dataset: str, version: int, limit: int = Query(100, ge=1, le=1000),
                 cursor: str | None = None, tenant: str = Tenant) -> dict[str, Any]:
    return reading.rejected(tenant, dataset, version, limit, cursor)


# ---------------------------------------------------------------------------------- joins

@router.post("/joins/check")
def post_join_check(body: JoinRequest, tenant: str = Tenant) -> dict[str, Any]:
    return joins.check(tenant, body)


# ---------------------------------------------------------------------------------- bonus: activation

@router.post("/datasets/{dataset}/versions/{version}/activate")
def post_activate(dataset: str, version: int, tenant: str = Tenant) -> dict[str, Any]:
    return activation.activate(tenant, dataset, version)


@router.post("/datasets/{dataset}/versions/{version}/rollback")
def post_rollback(dataset: str, version: int, tenant: str = Tenant) -> dict[str, Any]:
    return activation.rollback(tenant, dataset, version)


health = APIRouter()


@health.get("/health", include_in_schema=False)
def get_health() -> JSONResponse:
    with connection() as conn:
        conn.execute("SELECT 1")
    return JSONResponse({"status": "ok"})
